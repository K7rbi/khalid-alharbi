"""Report generation: daily absence report, supervisor & management summaries."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .analysis import actionable_records, dashboard_stats, daily_breakdown
from .config import get_settings
from .messaging import send_supervisor_summary
from .models import AttendanceRecord, AttendanceStatus, Employee, MessageLog

settings = get_settings()


def daily_absence_report(db: Session, work_date: date) -> dict:
    """Structured daily report of all actionable attendance cases."""
    records = actionable_records(db, work_date)
    employees = {
        e.employee_id: e
        for e in db.scalars(select(Employee))
    }
    items = []
    for rec in records:
        emp = employees.get(rec.employee_id)
        items.append(
            {
                "employee_id": rec.employee_id,
                "name": emp.name if emp else "(unknown)",
                "project": emp.project_name if emp else None,
                "department": emp.department if emp else None,
                "supervisor": emp.supervisor_name if emp else None,
                "status": rec.status.value,
                "check_in": rec.check_in,
                "check_out": rec.check_out,
            }
        )

    report = {
        "date": work_date.isoformat(),
        "generated_at": date.today().isoformat(),
        "summary": daily_breakdown(db, work_date),
        "cases": items,
        "total_cases": len(items),
    }
    return report


def write_report_file(report: dict, work_date: date) -> Path:
    """Persist the daily report as JSON under REPORTS_DIR."""
    settings.ensure_dirs()
    path = Path(settings.reports_dir) / f"absence_report_{work_date.isoformat()}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def export_dashboard_json(db: Session, work_date: date) -> Path:
    """Export dashboard stats as JSON (consumed by the GitHub Pages dashboard)."""
    settings.ensure_dirs()
    stats = dashboard_stats(db, work_date)
    path = Path(settings.reports_dir) / "dashboard.json"
    path.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _format_supervisor_body(name: str, work_date: date, cases: list[dict]) -> str:
    lines = [f"Attendance summary for your team — {work_date.isoformat()}", ""]
    by_status: dict[str, list[str]] = defaultdict(list)
    for c in cases:
        by_status[c["status"]].append(f"  - {c['name']} ({c['employee_id']})")
    for status, members in by_status.items():
        lines.append(f"{status} ({len(members)}):")
        lines.extend(members)
        lines.append("")
    lines.append(f"Total cases: {len(cases)}")
    return "\n".join(lines)


def send_supervisor_summaries(db: Session, work_date: date) -> list[MessageLog]:
    """Send each supervisor a summary of their team's actionable cases."""
    report = daily_absence_report(db, work_date)
    by_supervisor: dict[str, list[dict]] = defaultdict(list)
    for case in report["cases"]:
        if case["supervisor"]:
            by_supervisor[case["supervisor"]].append(case)

    logs: list[MessageLog] = []
    for supervisor, cases in by_supervisor.items():
        # Find supervisor contact details / preferred language from any team member.
        member = db.scalar(
            select(Employee).where(Employee.supervisor_name == supervisor)
        )
        mobile = member.supervisor_mobile if member else None
        language = member.language if member else settings.default_language
        body = _format_supervisor_body(supervisor, work_date, cases)
        logs.append(
            send_supervisor_summary(db, supervisor, mobile, language, body, work_date)
        )
    return logs


def management_summary(db: Session, work_date: date) -> dict:
    """High-level summary for management."""
    stats = dashboard_stats(db, work_date)
    messages_sent = db.scalar(
        select(func.count()).where(MessageLog.work_date == work_date)
    )
    return {
        "date": work_date.isoformat(),
        "attendance_rate": stats["attendance_rate"],
        "total_employees": stats["total_employees"],
        "breakdown": stats["today"],
        "messages_sent": messages_sent or 0,
        "highest_absenteeism_project": (
            stats["project_absenteeism_month"][0]
            if stats["project_absenteeism_month"]
            else None
        ),
    }
