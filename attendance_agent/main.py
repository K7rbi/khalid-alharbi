"""FastAPI application — REST API + dashboard for the Attendance Agent.

Endpoints are grouped by concern:
  /auth        authentication (token)
  /employees   employee database CRUD (HR/ADMIN)
  /attendance  upload Excel, view records
  /workflow    trigger the daily pipeline
  /reports     daily absence report, management summary
  /messages    WhatsApp message history
  /ask         natural-language Q&A
  /dashboard   HTML dashboard + JSON stats
These endpoints are designed to be consumed by future HR/ERP integrations.
"""
from __future__ import annotations

import shutil
import tempfile
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import Request

from . import analysis, nlq, reports, schemas, security
from .config import get_settings
from .database import get_db, init_db
from .ingest import ingest_file
from .models import (
    AttendanceRecord,
    Employee,
    MessageLog,
    Role,
    User,
)
from .scheduler import shutdown_scheduler, start_scheduler
from .security import require_roles
from .workflow import run_daily_workflow

settings = get_settings()
BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_default_admin()
    start_scheduler()
    yield
    shutdown_scheduler()


app = FastAPI(
    title="Workforce Attendance Agent",
    version="1.0.0",
    description="AI-powered WhatsApp attendance monitoring agent.",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def seed_default_admin() -> None:
    """Create an initial admin user (admin/admin123) if no users exist."""
    from .database import SessionLocal

    db = SessionLocal()
    try:
        if db.scalar(select(User).limit(1)) is None:
            db.add(
                User(
                    username="admin",
                    password_hash=security.hash_password("admin123"),
                    role=Role.ADMIN,
                )
            )
            db.commit()
    finally:
        db.close()


# --- Auth -------------------------------------------------------------------
@app.post("/auth/token", response_model=schemas.Token, tags=["auth"])
def login(
    form: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    user = security.authenticate(db, form.username, form.password)
    if not user:
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    token = security.create_access_token(user.username, user.role.value)
    return schemas.Token(access_token=token, role=user.role.value)


@app.post("/auth/users", response_model=schemas.EmployeeOut, tags=["auth"],
          status_code=201)
def create_user(
    payload: schemas.UserIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.ADMIN)),
):
    if db.scalar(select(User).where(User.username == payload.username)):
        raise HTTPException(status_code=409, detail="Username already exists")
    user = User(
        username=payload.username,
        password_hash=security.hash_password(payload.password),
        role=Role(payload.role),
        supervisor_name=payload.supervisor_name,
    )
    db.add(user)
    db.commit()
    return JSONResponse({"username": user.username, "role": user.role.value},
                        status_code=201)


# --- Employees --------------------------------------------------------------
@app.get("/employees", response_model=list[schemas.EmployeeOut], tags=["employees"])
def list_employees(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.HR, Role.SUPERVISOR, Role.VIEWER)),
):
    stmt = select(Employee)
    vis = security.visibility_filter(user)
    if vis is not None:
        stmt = stmt.where(vis)
    return list(db.scalars(stmt))


@app.post("/employees", response_model=schemas.EmployeeOut, tags=["employees"],
          status_code=201)
def create_employee(
    payload: schemas.EmployeeIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR)),
):
    if db.scalar(select(Employee).where(Employee.employee_id == payload.employee_id)):
        raise HTTPException(status_code=409, detail="employee_id already exists")
    emp = Employee(**payload.model_dump())
    db.add(emp)
    db.commit()
    db.refresh(emp)
    return emp


@app.put("/employees/{employee_id}", response_model=schemas.EmployeeOut,
         tags=["employees"])
def update_employee(
    employee_id: str,
    payload: schemas.EmployeeIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR)),
):
    emp = db.scalar(select(Employee).where(Employee.employee_id == employee_id))
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    for k, v in payload.model_dump().items():
        setattr(emp, k, v)
    db.commit()
    db.refresh(emp)
    return emp


# --- Attendance -------------------------------------------------------------
@app.post("/attendance/upload", tags=["attendance"])
def upload_attendance(
    file: UploadFile = File(...),
    work_date: date | None = Form(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR)),
):
    """Upload a daily Excel/CSV file; ingest with duplicate detection."""
    suffix = Path(file.filename or "upload.xlsx").suffix
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp_path = tmp.name
    try:
        result = ingest_file(db, tmp_path, default_date=work_date)
        # preserve the original filename in the result
        result.filename = file.filename or result.filename
        return result.as_dict()
    finally:
        Path(tmp_path).unlink(missing_ok=True)


@app.get("/attendance", response_model=list[schemas.AttendanceOut],
         tags=["attendance"])
def list_attendance(
    work_date: date | None = Query(None),
    employee_id: str | None = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR, Role.SUPERVISOR, Role.VIEWER)),
):
    stmt = select(AttendanceRecord)
    if work_date:
        stmt = stmt.where(AttendanceRecord.work_date == work_date)
    if employee_id:
        stmt = stmt.where(AttendanceRecord.employee_id == employee_id)
    return list(db.scalars(stmt.order_by(AttendanceRecord.work_date.desc()).limit(1000)))


# --- Workflow ---------------------------------------------------------------
@app.post("/workflow/run", tags=["workflow"])
def trigger_workflow(
    payload: schemas.RunWorkflowIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR)),
):
    """Run the full daily pipeline (notify, escalate, report) on demand."""
    return run_daily_workflow(db, work_date=payload.work_date)


# --- Reports ----------------------------------------------------------------
@app.get("/reports/daily", tags=["reports"])
def daily_report(
    work_date: date = Query(default_factory=date.today),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR, Role.SUPERVISOR, Role.VIEWER)),
):
    return reports.daily_absence_report(db, work_date)


@app.get("/reports/management", tags=["reports"])
def management_report(
    work_date: date = Query(default_factory=date.today),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR, Role.VIEWER)),
):
    return reports.management_summary(db, work_date)


# --- Messages ---------------------------------------------------------------
@app.get("/messages", response_model=list[schemas.MessageOut], tags=["messages"])
def message_history(
    work_date: date | None = Query(None),
    employee_id: str | None = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR, Role.SUPERVISOR, Role.VIEWER)),
):
    stmt = select(MessageLog)
    if work_date:
        stmt = stmt.where(MessageLog.work_date == work_date)
    if employee_id:
        stmt = stmt.where(MessageLog.employee_id == employee_id)
    return list(db.scalars(stmt.order_by(MessageLog.created_at.desc()).limit(1000)))


# --- Natural-language Q&A ---------------------------------------------------
@app.post("/ask", response_model=schemas.QuestionOut, tags=["ai"])
def ask(
    payload: schemas.QuestionIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR, Role.SUPERVISOR, Role.VIEWER)),
):
    return nlq.answer(db, payload.question, today=payload.as_of)


# --- Dashboard --------------------------------------------------------------
@app.get("/dashboard/stats", tags=["dashboard"])
def dashboard_stats(
    work_date: date = Query(default_factory=date.today),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.HR, Role.SUPERVISOR, Role.VIEWER)),
):
    return analysis.dashboard_stats(db, work_date)


@app.get("/dashboard", response_class=HTMLResponse, tags=["dashboard"])
def dashboard(request: Request, db: Session = Depends(get_db)):
    """Public HTML dashboard (reads stats via /dashboard/stats with a token)."""
    stats = analysis.dashboard_stats(db, date.today())
    return templates.TemplateResponse(
        "dashboard.html", {"request": request, "stats": stats}
    )


@app.get("/health", tags=["system"])
def health():
    return {
        "status": "ok",
        "whatsapp_mode": "live" if settings.whatsapp_enabled else "mock",
        "claude_nlq": settings.claude_enabled,
    }
