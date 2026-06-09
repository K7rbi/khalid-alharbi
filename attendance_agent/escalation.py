"""Escalation logic for repeated consecutive absences."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .analysis import consecutive_absence_days
from .config import get_settings
from .messaging import notify_employee
from .models import Employee, Escalation

settings = get_settings()


def evaluate_escalations(db: Session, work_date: date) -> list[Escalation]:
    """Raise escalations for employees absent >= threshold consecutive days.

    De-duplicated: a new escalation is only created when the streak length has
    grown since the last recorded escalation for that employee.
    """
    threshold = settings.escalation_threshold_days
    created: list[Escalation] = []

    employees = list(db.scalars(select(Employee).where(Employee.active.is_(True))))
    for emp in employees:
        days = consecutive_absence_days(db, emp.employee_id, work_date)
        if days < threshold:
            continue

        last = db.scalar(
            select(Escalation)
            .where(Escalation.employee_id == emp.employee_id)
            .order_by(Escalation.created_at.desc())
        )
        if last and last.end_date == work_date and last.consecutive_days >= days:
            continue  # already escalated for this streak length today

        start = work_date - timedelta(days=days - 1)
        esc = Escalation(
            employee_id=emp.employee_id,
            consecutive_days=days,
            start_date=start,
            end_date=work_date,
            level=_level_for(days, threshold),
            supervisor_notified=True,
        )
        db.add(esc)
        db.commit()

        # Notify the employee that the matter has been escalated.
        notify_employee(
            db,
            emp,
            status="ABSENT",
            work_date=work_date,
            is_escalation=True,
            escalation_days=days,
            escalation_start=start,
        )
        created.append(esc)

    return created


def _level_for(days: int, threshold: int) -> int:
    """Escalation severity grows with the streak length."""
    if days >= threshold * 2:
        return 3
    if days >= threshold + 1:
        return 2
    return 1
