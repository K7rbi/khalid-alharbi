"""SQLAlchemy ORM models — the persistent attendance & communication store."""
from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class AttendanceStatus(str, enum.Enum):
    PRESENT = "PRESENT"
    ABSENT = "ABSENT"
    LATE = "LATE"
    MISSING_CHECK_IN = "MISSING_CHECK_IN"
    MISSING_CHECK_OUT = "MISSING_CHECK_OUT"
    LEAVE = "LEAVE"

    @property
    def is_actionable(self) -> bool:
        """Statuses that trigger an employee notification."""
        return self in {
            AttendanceStatus.ABSENT,
            AttendanceStatus.LATE,
            AttendanceStatus.MISSING_CHECK_IN,
            AttendanceStatus.MISSING_CHECK_OUT,
        }


class Role(str, enum.Enum):
    ADMIN = "ADMIN"          # full access
    HR = "HR"                # all employees, reports, messaging
    SUPERVISOR = "SUPERVISOR"  # only own team
    VIEWER = "VIEWER"        # read-only dashboards


class SendStatus(str, enum.Enum):
    SENT = "SENT"
    FAILED = "FAILED"
    MOCK = "MOCK"  # logged but not dispatched (no WhatsApp creds)


class Employee(Base):
    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    mobile_number: Mapped[str] = mapped_column(String(30))
    project_name: Mapped[str | None] = mapped_column(String(200), index=True)
    department: Mapped[str | None] = mapped_column(String(200), index=True)
    supervisor_name: Mapped[str | None] = mapped_column(String(200), index=True)
    supervisor_mobile: Mapped[str | None] = mapped_column(String(30))
    language: Mapped[str] = mapped_column(String(2), default="en")  # 'en' | 'ar'
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    records: Mapped[list["AttendanceRecord"]] = relationship(
        back_populates="employee", cascade="all, delete-orphan"
    )


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"
    __table_args__ = (
        # One canonical record per employee per day; duplicate ingests are detected.
        UniqueConstraint("employee_id", "work_date", name="uq_employee_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[str] = mapped_column(
        ForeignKey("employees.employee_id"), index=True
    )
    work_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[AttendanceStatus] = mapped_column(Enum(AttendanceStatus))
    check_in: Mapped[str | None] = mapped_column(String(20))
    check_out: Mapped[str | None] = mapped_column(String(20))
    source_file: Mapped[str | None] = mapped_column(String(300))
    row_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    employee: Mapped["Employee"] = relationship(back_populates="records")


class MessageLog(Base):
    __tablename__ = "message_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[str] = mapped_column(String(50), index=True)
    mobile_number: Mapped[str] = mapped_column(String(30))
    language: Mapped[str] = mapped_column(String(2))
    work_date: Mapped[date] = mapped_column(Date, index=True)
    trigger_status: Mapped[str] = mapped_column(String(30))
    body: Mapped[str] = mapped_column(Text)
    send_status: Mapped[SendStatus] = mapped_column(Enum(SendStatus))
    provider_message_id: Mapped[str | None] = mapped_column(String(120))
    error: Mapped[str | None] = mapped_column(Text)
    is_escalation: Mapped[bool] = mapped_column(Boolean, default=False)
    recipient_role: Mapped[str] = mapped_column(String(20), default="EMPLOYEE")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), index=True
    )


class Escalation(Base):
    __tablename__ = "escalations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[str] = mapped_column(String(50), index=True)
    consecutive_days: Mapped[int] = mapped_column(Integer)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    level: Mapped[int] = mapped_column(Integer, default=1)
    supervisor_notified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(300))
    work_date: Mapped[date | None] = mapped_column(Date)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    inserted: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    unmatched: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class User(Base):
    """Console / API user for role-based access control."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.VIEWER)
    # For SUPERVISOR users: restricts visibility to their own team.
    supervisor_name: Mapped[str | None] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
