"""Daily scheduler that runs the attendance workflow automatically."""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import get_settings
from .database import SessionLocal
from .workflow import run_daily_workflow

logger = logging.getLogger("attendance.scheduler")
settings = get_settings()
_scheduler: BackgroundScheduler | None = None


def _job() -> None:
    logger.info("Running scheduled daily attendance workflow")
    db = SessionLocal()
    try:
        result = run_daily_workflow(db)
        logger.info(
            "Daily workflow complete: %s notifications, %s escalations",
            result["notifications_sent"],
            result["escalations_raised"],
        )
    except Exception:  # noqa: BLE001
        logger.exception("Daily workflow failed")
    finally:
        db.close()


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler and _scheduler.running:
        return _scheduler
    _scheduler = BackgroundScheduler(timezone="UTC")
    _scheduler.add_job(
        _job,
        CronTrigger(hour=settings.daily_run_hour, minute=settings.daily_run_minute),
        id="daily_attendance_workflow",
        replace_existing=True,
    )
    _scheduler.start()
    logger.info(
        "Scheduler started: daily run at %02d:%02d UTC",
        settings.daily_run_hour,
        settings.daily_run_minute,
    )
    return _scheduler


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        _scheduler = None
