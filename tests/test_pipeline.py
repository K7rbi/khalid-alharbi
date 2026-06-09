"""End-to-end tests for the attendance pipeline (run with: pytest)."""
from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from pathlib import Path

# Use an isolated in-memory-ish SQLite file per test session.
os.environ["DATABASE_URL"] = "sqlite:///./test_attendance.db"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from attendance_agent import analysis, nlq  # noqa: E402
from attendance_agent.database import Base, SessionLocal, engine, init_db  # noqa: E402
from attendance_agent.escalation import evaluate_escalations  # noqa: E402
from attendance_agent.ingest import ingest_file  # noqa: E402
from attendance_agent.models import Employee  # noqa: E402
from attendance_agent.workflow import run_daily_workflow  # noqa: E402


@pytest.fixture()
def db(tmp_path):
    # fresh schema for every test (same connection pool, so reset in place)
    init_db()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    session.add_all([
        Employee(employee_id="E001", name="Ahmed", mobile_number="+966500000001",
                 project_name="Metro", department="Ops", supervisor_name="Sup1",
                 supervisor_mobile="+966500000100", language="ar"),
        Employee(employee_id="E002", name="Sara", mobile_number="+966500000002",
                 project_name="Metro", department="Ops", supervisor_name="Sup1",
                 supervisor_mobile="+966500000100", language="en"),
    ])
    session.commit()
    yield session
    session.close()


def _make_file(tmp_path, rows) -> Path:
    df = pd.DataFrame(rows)
    path = tmp_path / "att.xlsx"
    df.to_excel(path, index=False)
    return path


def test_ingest_and_dedup(db, tmp_path):
    today = date.today()
    path = _make_file(tmp_path, [
        {"Employee ID": "E001", "Date": today, "Status": "Absent"},
        {"Employee ID": "E001", "Date": today, "Status": "Absent"},  # dup
        {"Employee ID": "E002", "Date": today, "Status": "Late"},
        {"Employee ID": "E999", "Date": today, "Status": "Absent"},  # unmatched
    ])
    result = ingest_file(db, path, default_date=today)
    assert result.inserted == 2
    assert result.duplicates == 1
    assert result.unmatched == 1
    assert "E999" in result.unmatched_ids


def test_arabic_status_and_actionable(db, tmp_path):
    today = date.today()
    path = _make_file(tmp_path, [{"Employee ID": "E001", "Date": today, "Status": "غائب"}])
    ingest_file(db, path, default_date=today)
    actionable = analysis.actionable_records(db, today)
    assert len(actionable) == 1
    assert actionable[0].status.value == "ABSENT"


def test_workflow_sends_mock_messages(db, tmp_path):
    today = date.today()
    path = _make_file(tmp_path, [
        {"Employee ID": "E001", "Date": today, "Status": "Absent"},
        {"Employee ID": "E002", "Date": today, "Status": "Late"},
    ])
    result = run_daily_workflow(db, work_date=today, file_path=path)
    assert result["notifications_sent"] == 2


def test_escalation_after_consecutive_absences(db, tmp_path):
    today = date.today()
    for back in range(3):
        d = today - timedelta(days=back)
        path = _make_file(tmp_path, [{"Employee ID": "E001", "Date": d, "Status": "Absent"}])
        ingest_file(db, path, default_date=d)
    escalations = evaluate_escalations(db, today)
    assert len(escalations) == 1
    assert escalations[0].consecutive_days == 3


def test_nlq_absent_today(db, tmp_path):
    today = date.today()
    path = _make_file(tmp_path, [{"Employee ID": "E001", "Date": today, "Status": "Absent"}])
    ingest_file(db, path, default_date=today)
    res = nlq.answer(db, "Who was absent today?", today=today)
    assert res["intent"] == "absent_today"
    assert len(res["data"]) == 1


def test_nlq_messages_sent(db, tmp_path):
    today = date.today()
    path = _make_file(tmp_path, [{"Employee ID": "E001", "Date": today, "Status": "Absent"}])
    run_daily_workflow(db, work_date=today, file_path=path)
    res = nlq.answer(db, "How many messages were sent today?", today=today)
    assert res["intent"] == "messages_sent_today"
    assert res["data"]["count"] >= 1
