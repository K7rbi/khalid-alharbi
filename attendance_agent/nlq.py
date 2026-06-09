"""Natural-language Q&A for supervisors.

Two layers:
  1. A deterministic rule-based engine that answers the common questions
     directly from the database (works offline, no API key required).
  2. An optional Claude-backed layer that turns free-form questions into a
     structured "intent" the rule engine can execute, when ANTHROPIC_API_KEY
     is configured. This keeps answers grounded in real query results rather
     than letting the model invent numbers.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .analysis import absences_in_period, daily_breakdown, project_absenteeism
from .config import get_settings
from .models import AttendanceRecord, AttendanceStatus, Employee, MessageLog

settings = get_settings()

INTENTS = {
    "absent_today",
    "absences_over_threshold",
    "highest_absenteeism_project",
    "messages_sent_today",
    "attendance_summary",
}


def _month_bounds(today: date) -> tuple[date, date]:
    return today.replace(day=1), today


def answer(db: Session, question: str, *, today: date | None = None) -> dict:
    """Answer a natural-language question. Returns {answer, data, intent}."""
    today = today or date.today()
    intent, params = classify(question)
    return execute(db, intent, params, today)


# --- Layer 1: deterministic execution ---------------------------------------
def execute(db: Session, intent: str, params: dict, today: date) -> dict:
    if intent == "absent_today":
        rows = db.execute(
            select(Employee.employee_id, Employee.name, Employee.project_name)
            .join(AttendanceRecord, AttendanceRecord.employee_id == Employee.employee_id)
            .where(
                AttendanceRecord.work_date == today,
                AttendanceRecord.status == AttendanceStatus.ABSENT,
            )
        ).all()
        data = [{"employee_id": r[0], "name": r[1], "project": r[2]} for r in rows]
        names = ", ".join(r["name"] for r in data) or "no one"
        return {
            "intent": intent,
            "answer": f"{len(data)} employee(s) were absent today ({today.isoformat()}): {names}.",
            "data": data,
        }

    if intent == "absences_over_threshold":
        threshold = int(params.get("threshold", 3))
        start, end = _month_bounds(today)
        rows = [
            {"employee_id": e, "name": n, "absences": c}
            for e, n, c in absences_in_period(db, start, end)
            if c > threshold
        ]
        return {
            "intent": intent,
            "answer": f"{len(rows)} employee(s) have more than {threshold} absences this month.",
            "data": rows,
        }

    if intent == "highest_absenteeism_project":
        start, end = _month_bounds(today)
        projects = project_absenteeism(db, start, end)
        top = projects[0] if projects else None
        ans = (
            f"'{top['project']}' has the highest absenteeism rate at {top['rate']}% "
            f"({top['absent']} absences out of {top['total']} records)."
            if top
            else "No attendance data available for this month."
        )
        return {"intent": intent, "answer": ans, "data": projects}

    if intent == "messages_sent_today":
        count = db.scalar(
            select(func.count()).where(MessageLog.work_date == today)
        )
        return {
            "intent": intent,
            "answer": f"{count or 0} WhatsApp message(s) were sent today.",
            "data": {"count": count or 0},
        }

    if intent == "attendance_summary":
        breakdown = daily_breakdown(db, today)
        return {
            "intent": intent,
            "answer": f"Attendance summary for {today.isoformat()}: " + ", ".join(
                f"{k}={v}" for k, v in breakdown.items() if v
            ),
            "data": breakdown,
        }

    return {
        "intent": "unknown",
        "answer": (
            "I can answer questions like: who was absent today, employees with "
            "more than N absences this month, which project has the highest "
            "absenteeism, how many messages were sent today."
        ),
        "data": None,
    }


# --- Layer 2: classification (Claude if available, else regex) --------------
def classify(question: str) -> tuple[str, dict]:
    if settings.claude_enabled:
        try:
            return _classify_with_claude(question)
        except Exception:  # noqa: BLE001 - never let the model break the API
            pass
    return _classify_rule_based(question)


def _classify_rule_based(question: str) -> tuple[str, dict]:
    q = question.lower().strip()

    # Arabic keyword hints + English.
    if any(k in q for k in ("absent today", "غائب اليوم", "غياب اليوم", "who was absent")):
        return "absent_today", {}
    if any(k in q for k in ("messages", "رسائل", "sent today")):
        return "messages_sent_today", {}
    if any(k in q for k in ("project", "مشروع", "absenteeism rate", "highest absent")):
        return "highest_absenteeism_project", {}

    m = re.search(r"more than (\d+) absen", q)
    if m or "absences this month" in q or "غياب" in q and "شهر" in q:
        threshold = int(m.group(1)) if m else 3
        return "absences_over_threshold", {"threshold": threshold}

    if any(k in q for k in ("summary", "overview", "ملخص", "today")):
        return "attendance_summary", {}

    return "unknown", {}


def _classify_with_claude(question: str) -> tuple[str, dict]:
    import anthropic

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    system = (
        "You convert workforce-attendance questions into a JSON intent. "
        f"Valid intents: {sorted(INTENTS)}. "
        "Respond ONLY with JSON: {\"intent\": <intent>, \"params\": {..}}. "
        "For 'absences_over_threshold' include params.threshold (int). "
        "Questions may be in Arabic or English."
    )
    resp = client.messages.create(
        model=settings.anthropic_model,
        max_tokens=200,
        system=system,
        messages=[{"role": "user", "content": question}],
    )
    text = "".join(block.text for block in resp.content if block.type == "text")
    payload = json.loads(text)
    intent = payload.get("intent", "unknown")
    if intent not in INTENTS:
        intent = "unknown"
    return intent, payload.get("params", {}) or {}
