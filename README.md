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

## API endpoints

| Method | Path | Who | What |
| --- | --- | --- | --- |
| GET | `/api/v1/health` | anyone | API and database status |
| POST | `/api/v1/auth/login` | anyone | Email and password login; sets the `ci_session` cookie for 10 hours |
| POST | `/api/v1/auth/logout` | signed-in user | Ends the session and clears the cookie |
| GET | `/api/v1/auth/me` | signed-in user | Current user, organization and permission list |
| POST | `/api/v1/auth/accept-invite` | invited user | Set the first password from an invite token (works once) |
| GET | `/api/v1/roles` | System Administrator | The 13 roles and their permissions |
| GET, POST | `/api/v1/users` | System Administrator | List users (filter by role, status, search) or invite a user |
| GET, PATCH | `/api/v1/users/{id}` | System Administrator | One user, or change name, role, dates, active flag (needs `If-Match`) |
| GET | `/api/v1/masters/{kind}` | roles with `masters.read` | List a master kind: programmes, intakes, sections, rooms, teachers, courses, fee-structures |
| POST | `/api/v1/masters/{kind}` | System Administrator | Add one record |
| GET, PATCH | `/api/v1/masters/{kind}/{id}` | read / write | One record; change needs `If-Match` |
| POST | `/api/v1/masters/{kind}/import` | System Administrator | Add many records from CSV; one bad row stops the whole file |
| GET | `/api/v1/audit` | System Administrator | Audit history, newest first (screen CI-S8) |
| GET | `/api/v1/ai/prompts`, `/api/v1/ai/usage` | roles with `ai.use` | Prompt names and versions; today's AI cost and limit |
| POST | `/api/v1/ai/document-reader` | roles with `ai.use` | Suggest application fields from document text (suggestion only) |
| POST | `/api/v1/ai/notice-writer` | roles with `ai.use` | Draft a notice from facts (draft only) |
| POST | `/api/v1/ai/reply-sorter` | roles with `ai.use` | Sort a student or guardian message (suggestion only) |

Errors always have the shape `{"error": {"code", "message", "fields", "request_id"}}`. The same request id is in the `X-Request-Id` header.

## Screens (web)

| Path | Screen |
| --- | --- |
| `/` | Setup status: API and database check |
| `/login` | Sign in |
| `/accept-invite?token=...` | Set a password from an invite link |
| `/dashboard` | Home with the screens your role can open |
| `/ai` | AI helpers: Document Reader, Notice Writer, Reply Sorter |
| `/admin/users` | Users: invite, role, end date, active flag |
| `/admin/masters` | Programmes, intakes, sections, rooms, teachers, courses, fee structures (form or CSV) |
| `/admin/audit` | Audit history: who did what and when |

The web server passes `/api/...` to the API on port 8000, so the session cookie works from the browser.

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
  app/users.py       user admin: list, invite, change role and end date
  app/masters.py     programmes, intakes, sections, rooms, teachers, courses, fee structures, CSV import
  app/audit.py       audit history endpoint (CI-S8)
  app/ai/            AI gateway: prompts loader, providers, gateway, routes
  app/prompts/       prompt files with version and JSON schema
  tests/             pytest tests
db/migrations/  SQL migrations (0001 baseline, 0002 foundation, 0003 masters, 0004 ai)
web/            Next.js app
  src/lib/api.ts         fetch helper with one error type
  src/lib/masters.ts     form and table layout for the seven master kinds
  src/lib/roles.ts       role names and rupee format
  src/app/login          sign in
  src/app/accept-invite  set password from an invite
  src/app/(app)/admin    users, masters and audit history screens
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
cd api && .venv/Scripts/python -m app.seed      # create demo organization, role users and masters (safe to run again)
cd api && .venv/Scripts/python -m pytest        # API tests
```

## AI settings (`.env`)

The AI gateway uses a built-in mock provider by default. It needs no key, no network and no money.
The demo and the tests run with it.

| Setting | Default | What it does |
| --- | --- | --- |
| `AI_PROVIDER` | `mock` | `mock`, or `openai_compatible` for a chat-completions endpoint |
| `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL` | empty | Key, base URL and model for `openai_compatible` (for example BytePlus ModelArk) |
| `AI_TIMEOUT_SECONDS` | `20` | Time limit for one provider call |
| `AI_RETRIES` | `1` | Retries after a bad reply or a timeout |
| `AI_DAILY_LIMIT_PAISE` | `5000` | Daily AI cost limit for one organization (₹50) |
| `AI_INPUT_PRICE_MICROS_PER_1K`, `AI_OUTPUT_PRICE_MICROS_PER_1K` | `0` | Token prices in micro-rupees to work out cost; set them for a paid provider |

If the provider fails or the answer fails the schema check, the API returns 503 and the screen tells the officer
to type the values by hand.

## Status

- [x] Checkpoint 0 — Project setup
- [x] Checkpoint 1 — Foundation: auth, roles, tenant, audit
- [x] Checkpoint 2 — Admin and masters
- [x] Checkpoint 3 — AI gateway and helpers
- [ ] Checkpoint 4 — Admissions Desk
- [ ] Checkpoint 5 — Campus Finance
- [ ] Checkpoint 6 — Faculty Intelligence
- [ ] Checkpoint 7 — TimeTable AI
- [ ] Checkpoint 8 — ParentConnect
- [ ] Checkpoint 9 — Overview, reports, workers
- [ ] Checkpoint 10 — Testing and hardening

See `CHECKPOINTS.md` for the full plan.
