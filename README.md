# Workforce Attendance Agent 🤖📲

An AI-powered attendance monitoring agent that ingests daily Excel attendance
files, reconciles them against an employee database, **notifies employees over
WhatsApp**, escalates repeat absences, generates reports & dashboards, and
answers supervisor questions in **natural language (Arabic & English)** — with
zero manual intervention.

---

## What it does

| Capability | How |
|---|---|
| 📥 Read daily Excel file | `ingest.py` — tolerant of Arabic/English headers & status values |
| 🔎 Detect Absent / Late / Missing check-in / Missing check-out | `analysis.py` |
| 🧬 Match employees to mobile numbers | SQL employee database (`models.py`) |
| 📲 Send personalized WhatsApp messages | `messaging.py` — WhatsApp Business Cloud API (MOCK mode without creds) |
| 🌐 Arabic & English communication | Bilingual templates + per-employee language |
| 📝 Daily absence report | `reports.py` → JSON under `reports/` |
| 📊 Attendance dashboard | `/dashboard` (Chart.js) + `/dashboard/stats` JSON |
| 🗂️ Message history log | `MessageLog` table + `/messages` |
| ♻️ Duplicate record detection | per-row hashing + unique (employee, day) constraint |
| ⏫ Auto-escalation on consecutive absences | `escalation.py` (configurable threshold) |
| 👔 Supervisor & management summaries | `reports.py` |
| 💬 Natural-language Q&A | `nlq.py` — rule engine + optional Claude |
| 🔐 Role-based access control | `security.py` (ADMIN / HR / SUPERVISOR / VIEWER) |
| 🔌 REST API for HR/ERP integration | `main.py` (FastAPI, OpenAPI docs at `/docs`) |
| ⏰ Automatic daily run | `scheduler.py` (APScheduler cron) |

## Architecture

```
Excel inbox ─► ingest ─► SQL DB ─┬─► analysis ─► WhatsApp notify ─► message log
                                 ├─► escalation ─► supervisor/mgmt alerts
                                 ├─► reports (daily JSON + dashboard.json)
                                 └─► NLQ  ◄── supervisor questions (AR/EN)
        FastAPI (REST + RBAC) exposes every step; scheduler runs it daily.
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # adjust as needed (works out of the box in MOCK mode)

# Seed demo employees + generate sample Excel files
python -m scripts.seed_demo

# Run the API + dashboard + daily scheduler
uvicorn attendance_agent.main:app --reload
```

Open:
- API docs / OpenAPI: http://localhost:8000/docs
- Dashboard: http://localhost:8000/dashboard
- Health: http://localhost:8000/health

Default admin login (created on first boot): **`admin` / `admin123`** — change it.

### Run the daily workflow manually

```bash
# via API (after logging in to get a token)
curl -X POST localhost:8000/workflow/run -H "Authorization: Bearer <token>" \
     -H "Content-Type: application/json" -d '{"work_date":"2026-06-09"}'
```

Or drop files into the `inbox/` directory and let the scheduler pick them up.

## Configuration

All settings live in `.env` (see `.env.example`). Notable ones:

- `DATABASE_URL` — SQLite by default; point at SQL Server / PostgreSQL in prod.
- `WHATSAPP_TOKEN` + `WHATSAPP_PHONE_NUMBER_ID` — set to go **live**; empty = MOCK
  mode (messages rendered & logged but not dispatched).
- `ANTHROPIC_API_KEY` — enables Claude-backed natural-language understanding;
  without it the rule-based engine handles the standard questions.
- `ESCALATION_THRESHOLD_DAYS` — consecutive absent days before escalation.
- `DAILY_RUN_HOUR` / `DAILY_RUN_MINUTE` — when the automated daily run fires.

## Natural-language questions (Arabic & English)

```
POST /ask  {"question": "Who was absent today?"}
POST /ask  {"question": "Show all employees with more than 3 absences this month"}
POST /ask  {"question": "Which project has the highest absenteeism rate?"}
POST /ask  {"question": "How many messages were sent today?"}
POST /ask  {"question": "من غاب اليوم؟"}
```

Answers are always grounded in real database query results.

## Security & roles

| Role | Access |
|---|---|
| `ADMIN` | everything, incl. user management |
| `HR` | all employees, upload, run workflow, reports, messaging |
| `SUPERVISOR` | their own team only (visibility filtered) |
| `VIEWER` | read-only dashboards & reports |

JWT bearer tokens via `POST /auth/token`.

## Excel format

The reader accepts these columns (English **or** Arabic headers), case-insensitive:

`Employee ID`, `Employee Name`, `Date`, `Status`, `Check In`, `Check Out`,
`Project`, `Department`, `Supervisor`.

Status values understood: Present/حاضر, Absent/غائب, Late/متأخر,
Missing Check-in/بدون دخول, Missing Check-out/بدون خروج, Leave/إجازة.

## Tests

```bash
pytest
```

Covers ingestion + dedup, Arabic status parsing, the full workflow, escalation,
and natural-language Q&A.
