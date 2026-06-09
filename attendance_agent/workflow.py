"""Daily workflow orchestrator — ties the whole pipeline together.

run_daily_workflow():
  1. ingest any new files in the inbox (or a single provided file)
  2. notify every employee with an actionable status
  3. evaluate consecutive-absence escalations
  4. generate the daily absence report + dashboard export
  5. send supervisor summaries
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from .analysis import actionable_records
from .config import get_settings
from .escalation import evaluate_escalations
from .ingest import IngestResult, ingest_file
from .messaging import notify_employee
from .models import Employee
from .reports import (
    daily_absence_report,
    export_dashboard_json,
    management_summary,
    send_supervisor_summaries,
    write_report_file,
)

settings = get_settings()


def notify_actionable(db: Session, work_date: date) -> list[dict]:
    """Send one WhatsApp notification per actionable record for the day."""
    employees = {e.employee_id: e for e in db.query(Employee).all()}
    sent = []
    for rec in actionable_records(db, work_date):
        emp = employees.get(rec.employee_id)
        if emp is None or not emp.active:
            continue
        log = notify_employee(db, emp, rec.status.value, work_date)
        sent.append(
            {
                "employee_id": emp.employee_id,
                "status": rec.status.value,
                "send_status": log.send_status.value,
            }
        )
    return sent


def run_daily_workflow(
    db: Session,
    *,
    work_date: date | None = None,
    file_path: str | Path | None = None,
) -> dict:
    work_date = work_date or date.today()
    settings.ensure_dirs()

    ingests: list[IngestResult] = []
    if file_path:
        ingests.append(ingest_file(db, file_path, default_date=work_date))
    else:
        inbox = Path(settings.inbox_dir)
        for f in sorted(inbox.glob("*")):
            if f.suffix.lower() in {".xlsx", ".xls", ".csv"}:
                ingests.append(ingest_file(db, f, default_date=work_date))

    notifications = notify_actionable(db, work_date)
    escalations = evaluate_escalations(db, work_date)

    report = daily_absence_report(db, work_date)
    report_path = write_report_file(report, work_date)
    dashboard_path = export_dashboard_json(db, work_date)
    supervisor_logs = send_supervisor_summaries(db, work_date)

    return {
        "work_date": work_date.isoformat(),
        "ingested": [r.as_dict() for r in ingests],
        "notifications_sent": len(notifications),
        "notifications": notifications,
        "escalations_raised": len(escalations),
        "supervisor_summaries_sent": len(supervisor_logs),
        "report_file": str(report_path),
        "dashboard_file": str(dashboard_path),
        "management_summary": management_summary(db, work_date),
    }
