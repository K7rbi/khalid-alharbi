"""Excel ingestion: read daily attendance files, normalise, detect duplicates.

The reader is tolerant of bilingual (Arabic/English) column headers and status
values so HR can keep using their existing spreadsheets.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AttendanceRecord, AttendanceStatus, Employee, ImportBatch

# --- Header aliases -> canonical field --------------------------------------
COLUMN_ALIASES: dict[str, set[str]] = {
    "employee_id": {"employee id", "employeeid", "emp id", "id", "رقم الموظف", "الرقم الوظيفي"},
    "name": {"employee name", "name", "اسم الموظف", "الاسم"},
    "mobile_number": {"mobile", "mobile number", "phone", "رقم الجوال", "الجوال"},
    "project_name": {"project", "project name", "المشروع", "اسم المشروع"},
    "department": {"department", "dept", "القسم", "الإدارة"},
    "supervisor_name": {"supervisor", "supervisor name", "المشرف", "اسم المشرف"},
    "status": {"status", "attendance", "attendance status", "الحالة", "حالة الحضور"},
    "work_date": {"date", "work date", "day", "التاريخ", "اليوم"},
    "check_in": {"check in", "check-in", "checkin", "in", "وقت الدخول", "الدخول"},
    "check_out": {"check out", "check-out", "checkout", "out", "وقت الخروج", "الخروج"},
}

# --- Status value aliases -> canonical status -------------------------------
STATUS_ALIASES: dict[str, AttendanceStatus] = {
    "present": AttendanceStatus.PRESENT,
    "p": AttendanceStatus.PRESENT,
    "حاضر": AttendanceStatus.PRESENT,
    "absent": AttendanceStatus.ABSENT,
    "a": AttendanceStatus.ABSENT,
    "غائب": AttendanceStatus.ABSENT,
    "غياب": AttendanceStatus.ABSENT,
    "late": AttendanceStatus.LATE,
    "tardy": AttendanceStatus.LATE,
    "متأخر": AttendanceStatus.LATE,
    "تأخير": AttendanceStatus.LATE,
    "missing check-in": AttendanceStatus.MISSING_CHECK_IN,
    "missing checkin": AttendanceStatus.MISSING_CHECK_IN,
    "no check-in": AttendanceStatus.MISSING_CHECK_IN,
    "بدون دخول": AttendanceStatus.MISSING_CHECK_IN,
    "لا يوجد دخول": AttendanceStatus.MISSING_CHECK_IN,
    "missing check-out": AttendanceStatus.MISSING_CHECK_OUT,
    "missing checkout": AttendanceStatus.MISSING_CHECK_OUT,
    "no check-out": AttendanceStatus.MISSING_CHECK_OUT,
    "بدون خروج": AttendanceStatus.MISSING_CHECK_OUT,
    "لا يوجد خروج": AttendanceStatus.MISSING_CHECK_OUT,
    "leave": AttendanceStatus.LEAVE,
    "on leave": AttendanceStatus.LEAVE,
    "إجازة": AttendanceStatus.LEAVE,
}


@dataclass
class IngestResult:
    filename: str
    work_date: date | None
    total_rows: int = 0
    inserted: int = 0
    duplicates: int = 0
    unmatched: int = 0
    unmatched_ids: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "filename": self.filename,
            "work_date": self.work_date.isoformat() if self.work_date else None,
            "total_rows": self.total_rows,
            "inserted": self.inserted,
            "duplicates": self.duplicates,
            "unmatched": self.unmatched,
            "unmatched_ids": self.unmatched_ids,
            "errors": self.errors,
        }


def _normalise_header(col: str) -> str:
    key = str(col).strip().lower()
    for canonical, aliases in COLUMN_ALIASES.items():
        if key == canonical or key in aliases:
            return canonical
    return key


def _normalise_status(value: object) -> AttendanceStatus | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    key = str(value).strip().lower()
    return STATUS_ALIASES.get(key)


def _parse_date(value: object) -> date | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return pd.to_datetime(value, dayfirst=True).date()
    except (ValueError, TypeError):
        return None


def _row_hash(employee_id: str, work_date: date, status: str) -> str:
    raw = f"{employee_id}|{work_date.isoformat()}|{status}".encode()
    return hashlib.sha256(raw).hexdigest()


def read_attendance_frame(path: str | Path) -> pd.DataFrame:
    """Load an Excel/CSV file and return a frame with canonical column names."""
    path = Path(path)
    if path.suffix.lower() in {".csv", ".txt"}:
        df = pd.read_csv(path)
    else:
        df = pd.read_excel(path)
    df = df.rename(columns={c: _normalise_header(c) for c in df.columns})
    return df


def ingest_file(
    db: Session,
    path: str | Path,
    *,
    default_date: date | None = None,
) -> IngestResult:
    """Ingest one attendance file into the database.

    - Matches each row to an Employee by employee_id.
    - Detects duplicates: identical (employee, date, status) rows already stored,
      or repeated rows within the same file.
    - Upserts the canonical daily record (a changed status updates in place).
    """
    path = Path(path)
    df = read_attendance_frame(path)
    result = IngestResult(filename=path.name, work_date=default_date)
    result.total_rows = len(df)

    if "employee_id" not in df.columns or "status" not in df.columns:
        result.errors.append(
            "File missing required columns: employee_id and/or status."
        )
        return result

    seen_hashes: set[str] = set()

    for idx, row in df.iterrows():
        emp_id = str(row.get("employee_id", "")).strip()
        if not emp_id or emp_id.lower() == "nan":
            result.errors.append(f"Row {idx + 2}: blank employee_id, skipped.")
            continue

        status = _normalise_status(row.get("status"))
        if status is None:
            result.errors.append(
                f"Row {idx + 2}: unrecognised status '{row.get('status')}', skipped."
            )
            continue

        work_date = _parse_date(row.get("work_date")) or default_date
        if work_date is None:
            work_date = date.today()
        result.work_date = result.work_date or work_date

        row_hash = _row_hash(emp_id, work_date, status.value)

        # Duplicate within the same file.
        if row_hash in seen_hashes:
            result.duplicates += 1
            continue
        seen_hashes.add(row_hash)

        employee = db.scalar(
            select(Employee).where(Employee.employee_id == emp_id)
        )
        if employee is None:
            result.unmatched += 1
            result.unmatched_ids.append(emp_id)
            # Still skip storing orphan attendance — no contactable employee.
            continue

        existing = db.scalar(
            select(AttendanceRecord).where(
                AttendanceRecord.employee_id == emp_id,
                AttendanceRecord.work_date == work_date,
            )
        )
        check_in = _clean(row.get("check_in"))
        check_out = _clean(row.get("check_out"))

        if existing is not None:
            if existing.row_hash == row_hash:
                # Exact duplicate already stored.
                result.duplicates += 1
                continue
            # Same day, different status -> correction/upsert.
            existing.status = status
            existing.check_in = check_in
            existing.check_out = check_out
            existing.source_file = path.name
            existing.row_hash = row_hash
            result.inserted += 1
            continue

        db.add(
            AttendanceRecord(
                employee_id=emp_id,
                work_date=work_date,
                status=status,
                check_in=check_in,
                check_out=check_out,
                source_file=path.name,
                row_hash=row_hash,
            )
        )
        result.inserted += 1

    batch = ImportBatch(
        filename=path.name,
        work_date=result.work_date,
        total_rows=result.total_rows,
        inserted=result.inserted,
        duplicates=result.duplicates,
        unmatched=result.unmatched,
    )
    db.add(batch)
    db.commit()
    return result


def _clean(value: object) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    s = str(value).strip()
    return s or None
