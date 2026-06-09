"""Attendance analytics: actionable cases, statistics, and aggregations."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import AttendanceRecord, AttendanceStatus, Employee

ACTIONABLE = [
    AttendanceStatus.ABSENT,
    AttendanceStatus.LATE,
    AttendanceStatus.MISSING_CHECK_IN,
    AttendanceStatus.MISSING_CHECK_OUT,
]


def actionable_records(db: Session, work_date: date) -> list[AttendanceRecord]:
    """Records for a day that require an employee notification."""
    return list(
        db.scalars(
            select(AttendanceRecord).where(
                AttendanceRecord.work_date == work_date,
                AttendanceRecord.status.in_(ACTIONABLE),
            )
        )
    )


def daily_breakdown(db: Session, work_date: date) -> dict[str, int]:
    """Count of each status for a given day."""
    rows = db.execute(
        select(AttendanceRecord.status, func.count())
        .where(AttendanceRecord.work_date == work_date)
        .group_by(AttendanceRecord.status)
    ).all()
    breakdown = {s.value: 0 for s in AttendanceStatus}
    for status, count in rows:
        breakdown[status.value] = count
    return breakdown


def attendance_rate(db: Session, work_date: date) -> float:
    """Percentage of recorded employees present on a day."""
    breakdown = daily_breakdown(db, work_date)
    total = sum(breakdown.values())
    if total == 0:
        return 0.0
    present = breakdown.get(AttendanceStatus.PRESENT.value, 0)
    return round(present / total * 100, 1)


def absences_in_period(
    db: Session, start: date, end: date
) -> list[tuple[str, str, int]]:
    """(employee_id, name, absence_count) for absences within [start, end]."""
    rows = db.execute(
        select(
            AttendanceRecord.employee_id,
            Employee.name,
            func.count().label("cnt"),
        )
        .join(Employee, Employee.employee_id == AttendanceRecord.employee_id)
        .where(
            AttendanceRecord.status == AttendanceStatus.ABSENT,
            AttendanceRecord.work_date >= start,
            AttendanceRecord.work_date <= end,
        )
        .group_by(AttendanceRecord.employee_id, Employee.name)
        .order_by(func.count().desc())
    ).all()
    return [(r[0], r[1], r[2]) for r in rows]


def project_absenteeism(
    db: Session, start: date, end: date
) -> list[dict]:
    """Absenteeism rate per project within a period, highest first."""
    rows = db.execute(
        select(
            Employee.project_name,
            AttendanceRecord.status,
            func.count(),
        )
        .join(Employee, Employee.employee_id == AttendanceRecord.employee_id)
        .where(
            AttendanceRecord.work_date >= start,
            AttendanceRecord.work_date <= end,
        )
        .group_by(Employee.project_name, AttendanceRecord.status)
    ).all()

    totals: dict[str, int] = defaultdict(int)
    absent: dict[str, int] = defaultdict(int)
    for project, status, count in rows:
        project = project or "Unassigned"
        totals[project] += count
        if status == AttendanceStatus.ABSENT:
            absent[project] += count

    result = [
        {
            "project": project,
            "absent": absent[project],
            "total": totals[project],
            "rate": round(absent[project] / totals[project] * 100, 1)
            if totals[project]
            else 0.0,
        }
        for project in totals
    ]
    result.sort(key=lambda r: r["rate"], reverse=True)
    return result


def consecutive_absence_days(db: Session, employee_id: str, as_of: date) -> int:
    """Count of consecutive ABSENT days ending on `as_of` (inclusive)."""
    days = 0
    cursor = as_of
    while True:
        rec = db.scalar(
            select(AttendanceRecord).where(
                AttendanceRecord.employee_id == employee_id,
                AttendanceRecord.work_date == cursor,
            )
        )
        if rec is None or rec.status != AttendanceStatus.ABSENT:
            break
        days += 1
        cursor = cursor - timedelta(days=1)
    return days


def dashboard_stats(db: Session, work_date: date) -> dict:
    """Everything the dashboard needs for one day + the surrounding month."""
    month_start = work_date.replace(day=1)
    breakdown = daily_breakdown(db, work_date)
    total_employees = db.scalar(
        select(func.count()).select_from(Employee).where(Employee.active.is_(True))
    )
    messages_today = db.scalar(
        select(func.count()).where(
            func.date(AttendanceRecord.created_at) == work_date.isoformat()
        )
    )
    return {
        "date": work_date.isoformat(),
        "total_employees": total_employees or 0,
        "today": breakdown,
        "attendance_rate": attendance_rate(db, work_date),
        "top_absentees_month": [
            {"employee_id": e, "name": n, "absences": c}
            for e, n, c in absences_in_period(db, month_start, work_date)[:10]
        ],
        "project_absenteeism_month": project_absenteeism(db, month_start, work_date),
    }
