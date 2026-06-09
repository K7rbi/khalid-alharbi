"""Seed the database with demo employees and generate a sample Excel file.

Usage:
    python -m scripts.seed_demo
Creates ./sample_data/attendance_<today>.xlsx and seeds employees.
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from attendance_agent.database import SessionLocal, init_db  # noqa: E402
from attendance_agent.models import Employee  # noqa: E402

EMPLOYEES = [
    # employee_id, name, mobile, project, department, supervisor, sup_mobile, lang
    ("E001", "Ahmed Al-Saleh", "+966500000001", "Riyadh Metro", "Operations", "Khalid Otaibi", "+966500000100", "ar"),
    ("E002", "Sara Johnson", "+966500000002", "Riyadh Metro", "Operations", "Khalid Otaibi", "+966500000100", "en"),
    ("E003", "Mohammed Faisal", "+966500000003", "NEOM Site", "Engineering", "Lina Harbi", "+966500000200", "ar"),
    ("E004", "Emily Carter", "+966500000004", "NEOM Site", "Engineering", "Lina Harbi", "+966500000200", "en"),
    ("E005", "Yousef Nasser", "+966500000005", "Jeddah Tower", "Safety", "Khalid Otaibi", "+966500000100", "ar"),
    ("E006", "Fatima Zahra", "+966500000006", "Jeddah Tower", "Safety", "Lina Harbi", "+966500000200", "ar"),
    ("E007", "David Smith", "+966500000007", "Riyadh Metro", "Logistics", "Khalid Otaibi", "+966500000100", "en"),
    ("E008", "Noura Ali", "+966500000008", "NEOM Site", "Operations", "Lina Harbi", "+966500000200", "ar"),
]


def seed_employees() -> None:
    init_db()
    db = SessionLocal()
    try:
        for (eid, name, mobile, proj, dept, sup, sup_mob, lang) in EMPLOYEES:
            if db.query(Employee).filter_by(employee_id=eid).first():
                continue
            db.add(
                Employee(
                    employee_id=eid, name=name, mobile_number=mobile,
                    project_name=proj, department=dept, supervisor_name=sup,
                    supervisor_mobile=sup_mob, language=lang,
                )
            )
        db.commit()
        print(f"Seeded {len(EMPLOYEES)} employees.")
    finally:
        db.close()


def build_sample_excel(target: date | None = None) -> Path:
    target = target or date.today()
    rows = [
        {"Employee ID": "E001", "Employee Name": "Ahmed Al-Saleh", "Date": target, "Status": "Absent"},
        {"Employee ID": "E002", "Employee Name": "Sara Johnson", "Date": target, "Status": "Late", "Check In": "09:35"},
        {"Employee ID": "E003", "Employee Name": "Mohammed Faisal", "Date": target, "Status": "Present", "Check In": "08:00", "Check Out": "17:00"},
        {"Employee ID": "E004", "Employee Name": "Emily Carter", "Date": target, "Status": "Missing Check-out", "Check In": "08:05"},
        {"Employee ID": "E005", "Employee Name": "Yousef Nasser", "Date": target, "Status": "غائب"},
        {"Employee ID": "E006", "Employee Name": "Fatima Zahra", "Date": target, "Status": "Missing Check-in", "Check Out": "17:10"},
        {"Employee ID": "E007", "Employee Name": "David Smith", "Date": target, "Status": "Present", "Check In": "07:58", "Check Out": "17:02"},
        {"Employee ID": "E008", "Employee Name": "Noura Ali", "Date": target, "Status": "Absent"},
        # Duplicate row of E001 (same employee/day/status) to exercise dedup.
        {"Employee ID": "E001", "Employee Name": "Ahmed Al-Saleh", "Date": target, "Status": "Absent"},
    ]
    df = pd.DataFrame(rows)
    out_dir = Path(__file__).resolve().parent.parent / "sample_data"
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"attendance_{target.isoformat()}.xlsx"
    df.to_excel(path, index=False)
    print(f"Wrote sample file: {path}")
    return path


if __name__ == "__main__":
    seed_employees()
    build_sample_excel()
    # Also create a few days of prior absences for E001 to trigger escalation.
    for back in (1, 2):
        build_sample_excel(date.today() - timedelta(days=back))
