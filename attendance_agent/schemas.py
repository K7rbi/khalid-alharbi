"""Pydantic request/response schemas for the API."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str


class EmployeeIn(BaseModel):
    employee_id: str
    name: str
    mobile_number: str
    project_name: str | None = None
    department: str | None = None
    supervisor_name: str | None = None
    supervisor_mobile: str | None = None
    language: str = "en"
    active: bool = True


class EmployeeOut(EmployeeIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class AttendanceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    employee_id: str
    work_date: date
    status: str
    check_in: str | None
    check_out: str | None
    source_file: str | None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    employee_id: str
    mobile_number: str
    language: str
    work_date: date
    trigger_status: str
    body: str
    send_status: str
    is_escalation: bool
    recipient_role: str
    created_at: datetime


class QuestionIn(BaseModel):
    question: str
    as_of: date | None = None


class QuestionOut(BaseModel):
    intent: str
    answer: str
    data: object | None = None


class RunWorkflowIn(BaseModel):
    work_date: date | None = None


class UserIn(BaseModel):
    username: str
    password: str = Field(min_length=6)
    role: str = "VIEWER"
    supervisor_name: str | None = None
