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

## Folders

```
api/            FastAPI app
  app/main.py       app and routes
  app/config.py     settings from .env
  app/db.py         database connection
  app/migrate.py    SQL migration runner
db/migrations/  SQL migrations (0001_baseline: pgvector, citext, pgcrypto)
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
cd api && .venv/Scripts/python -m pytest        # API tests
```

## Status

- [x] Checkpoint 0 — Project setup
- [ ] Checkpoint 1 — Foundation: auth, roles, tenant, audit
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
