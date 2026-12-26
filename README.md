# Campus Intelligence

AI Mill — Institutional Intelligence. One student record that admissions, timetable, fees, faculty and placement can all trust.

Built from the PRD: `AI_Mill_Campus_Intelligence_PRD - Final.pdf` (v1.0, December 2026).

## Stack

| Part | Tool |
| --- | --- |
| API | Python + FastAPI (`api/`) |
| Web | Next.js (TypeScript, App Router) (`web/`) |
| Database | PostgreSQL 16 + pgvector in Docker (`db/migrations/`) |
| Migrations | Hand-written SQL, applied by `python -m app.migrate` |

## Setup (about 10 minutes)

Needs: Docker Desktop (running), Python 3.12+, Node 20+.

### 1. Environment file and database

```bash
cp .env.example .env
docker compose up -d
docker compose ps
```

Wait until `campus_intelligence_db` shows `healthy`.

### 2. API (port 8000)

Windows (Git Bash):

```bash
cd api
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m app.migrate
.venv/Scripts/python -m app.seed
.venv/Scripts/python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Linux / macOS: use `.venv/bin/python` in place of `.venv/Scripts/python`.

Check: open http://127.0.0.1:8000/api/v1/health — `"status": "ok"` and the extensions `citext`, `pgcrypto`, `vector`.

API docs: http://127.0.0.1:8000/docs

### 3. Web (port 3000)

In a second terminal, from the project root:

```bash
cd web
npm install
npm run dev
```

Check: open http://localhost:3000 — the page shows API and database status.

## Demo login (after `python -m app.seed`)

All demo users use the password `Campus@123`. The organization is Malwa Institute of Technology and Skills.

| Role | Email |
| --- | --- |
| Admissions Officer | ritu.saxena@mit.edu.in |
| Registrar | alok.trivedi@mit.edu.in |
| Accounts Officer | farida.sheikh@mit.edu.in |
| Finance Head | deepak.joshi@mit.edu.in |
| TimeTable Coordinator | manoj.patel@mit.edu.in |
| Head of Department | meera.iyer@mit.edu.in |
| Teacher | neha.kulkarni@mit.edu.in |
| Campus Administrator | sunita.bhide@mit.edu.in |
| Placement Officer | vikram.chauhan@mit.edu.in |
| Student | riya.verma@mit.edu.in |
| Guardian | sanjay.verma@mit.edu.in |
| System Administrator | admin@mit.edu.in |

## API endpoints (Foundation)

| Method | Path | Who | What |
| --- | --- | --- | --- |
| GET | `/api/v1/health` | anyone | API and database status |
| POST | `/api/v1/auth/login` | anyone | Email and password login; sets the `ci_session` cookie for 10 hours |
| POST | `/api/v1/auth/logout` | signed-in user | Ends the session and clears the cookie |
| GET | `/api/v1/auth/me` | signed-in user | Current user, organization and permission list |
| GET | `/api/v1/roles` | System Administrator | The 13 roles and their permissions |

Errors always have the shape `{"error": {"code", "message", "fields", "request_id"}}`. The same request id is in the `X-Request-Id` header.

## Folders

```
api/            FastAPI app
  app/main.py        app and routes
  app/config.py      settings from .env
  app/db.py          database connections (owner and app role) and audit helper
  app/migrate.py     SQL migration runner
  app/seed.py        demo organization and 12 role users
  app/auth.py        login, logout, me, permission dependency
  app/permissions.py deny-by-default role matrix (PRD Section 4)
  app/security.py    Argon2id passwords, session tokens
  app/errors.py      one error shape for the API
  app/paging.py      cursor paging and filter check
  app/versioning.py  If-Match and 409 STALE_VERSION
  app/middleware.py  X-Request-Id
  tests/             pytest tests
db/migrations/  SQL migrations (0001 baseline, 0002 foundation)
web/            Next.js app
docs/decisions/ Decision notes (PRD Section 19)
CHECKPOINTS.md  Build plan and day estimate
```

## Useful commands

```bash
docker compose up -d                 # start database
docker compose stop                  # stop database
docker compose down                  # stop and remove container (data stays in the volume)
docker compose down -v               # also delete data
cd api && .venv/Scripts/python -m app.migrate   # apply new migrations
cd api && .venv/Scripts/python -m app.seed      # create demo organization and role users (safe to run again)
cd api && .venv/Scripts/python -m pytest        # API tests
```

## Status

- [x] Checkpoint 0 — Project setup
- [x] Checkpoint 1 — Foundation: auth, roles, tenant, audit
- [ ] Checkpoint 2 — Admin and masters
- [ ] Checkpoint 3 — AI gateway and helpers
- [ ] Checkpoint 4 — Admissions Desk
- [ ] Checkpoint 5 — Campus Finance
- [ ] Checkpoint 6 — Faculty Intelligence
- [ ] Checkpoint 7 — TimeTable AI
- [ ] Checkpoint 8 — ParentConnect
- [ ] Checkpoint 9 — Overview, reports, workers
- [ ] Checkpoint 10 — Testing and hardening

See `CHECKPOINTS.md` for the full plan.
