"""WhatsApp messaging: bilingual templates + Business Cloud API sender.

When no WhatsApp credentials are configured the sender runs in MOCK mode:
messages are still rendered and written to the history log, but not dispatched.
This keeps the full pipeline testable end-to-end without external services.
"""
from __future__ import annotations

from datetime import date

import httpx
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Employee, MessageLog, SendStatus

settings = get_settings()

# --- Templates --------------------------------------------------------------
# Each template takes {name} and {date}. Keyed by (status, language).
_EN_TEMPLATES = {
    "ABSENT": (
        "Dear {name},\n\n"
        "Our records indicate that you were absent on {date}.\n\n"
        "If this is incorrect or you have a valid justification, please contact "
        "your supervisor or the HR department.\n\nThank you."
    ),
    "LATE": (
        "Dear {name},\n\n"
        "Our records indicate that you arrived late on {date}.\n\n"
        "If this is incorrect, please contact your supervisor or the HR "
        "department.\n\nThank you."
    ),
    "MISSING_CHECK_IN": (
        "Dear {name},\n\n"
        "Our records show a missing check-in for {date}.\n\n"
        "Please register your check-in or contact HR if this is an error.\n\n"
        "Thank you."
    ),
    "MISSING_CHECK_OUT": (
        "Dear {name},\n\n"
        "Our records show a missing check-out for {date}.\n\n"
        "Please register your check-out or contact HR if this is an error.\n\n"
        "Thank you."
    ),
}

_AR_TEMPLATES = {
    "ABSENT": (
        "عزيزي/عزيزتي {name}،\n\n"
        "تشير سجلاتنا إلى أنك كنت غائباً بتاريخ {date}.\n\n"
        "إذا كان هذا غير صحيح أو لديك مبرر مقبول، يرجى التواصل مع مشرفك أو "
        "قسم الموارد البشرية.\n\nشكراً لك."
    ),
    "LATE": (
        "عزيزي/عزيزتي {name}،\n\n"
        "تشير سجلاتنا إلى أنك تأخرت في الحضور بتاريخ {date}.\n\n"
        "إذا كان هذا غير صحيح، يرجى التواصل مع مشرفك أو قسم الموارد البشرية.\n\n"
        "شكراً لك."
    ),
    "MISSING_CHECK_IN": (
        "عزيزي/عزيزتي {name}،\n\n"
        "تشير سجلاتنا إلى عدم تسجيل دخولك بتاريخ {date}.\n\n"
        "يرجى تسجيل الدخول أو التواصل مع الموارد البشرية إذا كان ذلك خطأً.\n\n"
        "شكراً لك."
    ),
    "MISSING_CHECK_OUT": (
        "عزيزي/عزيزتي {name}،\n\n"
        "تشير سجلاتنا إلى عدم تسجيل خروجك بتاريخ {date}.\n\n"
        "يرجى تسجيل الخروج أو التواصل مع الموارد البشرية إذا كان ذلك خطأً.\n\n"
        "شكراً لك."
    ),
}

_ESCALATION_EN = (
    "Dear {name},\n\n"
    "Our records indicate you have been absent for {days} consecutive days "
    "(since {date}). This matter has been escalated to your supervisor and HR.\n\n"
    "Please contact HR immediately.\n\nThank you."
)
_ESCALATION_AR = (
    "عزيزي/عزيزتي {name}،\n\n"
    "تشير سجلاتنا إلى غيابك لمدة {days} أيام متتالية (منذ {date}). "
    "تم تصعيد هذا الأمر إلى مشرفك وقسم الموارد البشرية.\n\n"
    "يرجى التواصل مع الموارد البشرية فوراً.\n\nشكراً لك."
)


def _lang(employee_language: str | None) -> str:
    lang = (employee_language or settings.default_language).lower()
    return "ar" if lang.startswith("ar") else "en"


def render_message(status: str, employee: Employee, work_date: date) -> str:
    """Render the personalised employee notification in their language."""
    lang = _lang(employee.language)
    templates = _AR_TEMPLATES if lang == "ar" else _EN_TEMPLATES
    template = templates.get(status, templates["ABSENT"])
    return template.format(name=employee.name, date=work_date.isoformat())


def render_escalation(employee: Employee, days: int, start: date) -> str:
    lang = _lang(employee.language)
    template = _ESCALATION_AR if lang == "ar" else _ESCALATION_EN
    return template.format(name=employee.name, days=days, date=start.isoformat())


# --- Sender -----------------------------------------------------------------
class WhatsAppSender:
    """Thin wrapper around the WhatsApp Business Cloud API with a MOCK fallback."""

    def __init__(self) -> None:
        self.enabled = settings.whatsapp_enabled
        self.base_url = (
            f"https://graph.facebook.com/{settings.whatsapp_api_version}/"
            f"{settings.whatsapp_phone_number_id}/messages"
        )

    def send(self, to: str, body: str) -> tuple[SendStatus, str | None, str | None]:
        """Return (send_status, provider_message_id, error)."""
        if not self.enabled:
            return SendStatus.MOCK, None, None

        payload = {
            "messaging_product": "whatsapp",
            "to": _normalise_msisdn(to),
            "type": "text",
            "text": {"body": body},
        }
        headers = {"Authorization": f"Bearer {settings.whatsapp_token}"}
        try:
            resp = httpx.post(self.base_url, json=payload, headers=headers, timeout=20)
            resp.raise_for_status()
            data = resp.json()
            msg_id = data.get("messages", [{}])[0].get("id")
            return SendStatus.SENT, msg_id, None
        except httpx.HTTPError as exc:  # network / API error
            return SendStatus.FAILED, None, str(exc)


def _normalise_msisdn(number: str) -> str:
    """Strip spaces/dashes; keep leading +. WhatsApp wants E.164 digits."""
    cleaned = "".join(ch for ch in number if ch.isdigit() or ch == "+")
    return cleaned.lstrip("+")


_sender = WhatsAppSender()


def notify_employee(
    db: Session,
    employee: Employee,
    status: str,
    work_date: date,
    *,
    is_escalation: bool = False,
    escalation_days: int = 0,
    escalation_start: date | None = None,
) -> MessageLog:
    """Render, send and log a message to an employee. Always writes a log row."""
    if is_escalation:
        body = render_escalation(
            employee, escalation_days, escalation_start or work_date
        )
        trigger = "ESCALATION"
    else:
        body = render_message(status, employee, work_date)
        trigger = status

    send_status, msg_id, error = _sender.send(employee.mobile_number, body)
    log = MessageLog(
        employee_id=employee.employee_id,
        mobile_number=employee.mobile_number,
        language=_lang(employee.language),
        work_date=work_date,
        trigger_status=trigger,
        body=body,
        send_status=send_status,
        provider_message_id=msg_id,
        error=error,
        is_escalation=is_escalation,
        recipient_role="EMPLOYEE",
    )
    db.add(log)
    db.commit()
    return log


def send_supervisor_summary(
    db: Session,
    supervisor_name: str,
    supervisor_mobile: str | None,
    language: str,
    body: str,
    work_date: date,
) -> MessageLog:
    send_status, msg_id, error = (
        _sender.send(supervisor_mobile, body)
        if supervisor_mobile
        else (SendStatus.MOCK, None, "no supervisor mobile")
    )
    log = MessageLog(
        employee_id=supervisor_name,
        mobile_number=supervisor_mobile or "",
        language=_lang(language),
        work_date=work_date,
        trigger_status="SUMMARY",
        body=body,
        send_status=send_status,
        provider_message_id=msg_id,
        error=error,
        is_escalation=False,
        recipient_role="SUPERVISOR",
    )
    db.add(log)
    db.commit()
    return log
