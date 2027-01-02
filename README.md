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
| GET, POST | `/api/v1/admissions/enquiries` | Admissions Officer | List enquiries, or add a walk-in, phone or camp enquiry (duplicate check) |
| POST | `/api/v1/admissions/enquiries/{id}/convert` | Admissions Officer | Turn an enquiry into an application and build its checklist |
| GET | `/api/v1/admissions/board` | roles with `admissions.read` | Board CI-S9: stage counts, open enquiries, free seats per intake |
| GET | `/api/v1/admissions/seats?intake_id=...` | roles with `admissions.read` | Capacity, enrolled, active holds and free seats |
| GET | `/api/v1/admissions/duplicates?mobile=...` | roles with `admissions.read` | Find duplicates by mobile, or by name + date of birth |
| GET, POST | `/api/v1/admissions/applications` | roles with `admissions.read` / `admissions.write` | List or create applications (409 `DUPLICATE_APPLICANT`) |
| GET | `/api/v1/admissions/applications/export.csv` | roles with `admissions.read` | Applications as CSV |
| GET, PATCH | `/api/v1/admissions/applications/{id}` | read / Admissions Officer | Application CI-S2 detail (documents, eligibility, offer, seat hold, fee plan) |
| POST | `/api/v1/admissions/applications/{id}/submit` | Admissions Officer | Submit a draft (minor guardian check) |
| POST | `/api/v1/admissions/applications/{id}/recommend` | Admissions Officer | Recommend; 422 `DOCUMENT_MISSING` until every document is verified |
| POST | `/api/v1/admissions/applications/{id}/approve` | Registrar | Offer + seat hold + fee plan in one transaction; 409 `NO_SEAT` when full |
| POST | `/api/v1/admissions/applications/{id}/waitlist` | Admissions Officer | Put on the waiting list |
| POST | `/api/v1/admissions/applications/{id}/accept` | Admissions Officer | Record acceptance; with the first instalment paid, the applicant becomes a student |
| POST | `/api/v1/admissions/applications/{id}/enrol` | Admissions Officer | Enrol after acceptance with the first instalment reference |
| POST | `/api/v1/admissions/applications/{id}/reject` | Admissions Officer | Reject with a reason; releases the seat hold |
| POST | `/api/v1/admissions/applications/{id}/merge` | Admissions Officer | Merge a duplicate into this application |
| POST, GET | `/api/v1/admissions/applications/{id}/documents/{doc}/file` | upload / `document.read` | Upload (JPG, PNG, WebP, PDF up to 5 MB) or open a private document |
| POST | `.../documents/{doc}/verify`, `.../return` | `document.verify` | Verify, or return with a reason |
| POST | `.../documents/{doc}/suggest` | roles with `ai.use` | AI suggestion beside the document (suggestion only) |
| GET, POST, PATCH | `/api/v1/admissions/rules` | read / Registrar | Eligibility rules with source and effective date |
| GET | `/api/v1/public/{org}/programmes` | anyone (no login) | Open programmes, seats and fee for the public form CI-S10 |
| POST | `/api/v1/public/{org}/enquiries` | anyone (no login) | Send one enquiry (409 `DUPLICATE_APPLICANT`) |
| GET | `/api/v1/bank-accounts` | roles with `finance.read` | Bank accounts of the organization |
| GET, POST | `/api/v1/bank-statements` | roles with `finance.read` / Accounts Officer | List imports, or import a statement CSV (total check, repeat refs skipped) |
| GET | `/api/v1/payments` | roles with `finance.read` | Bank lines (filter by status and text) |
| GET | `/api/v1/payments/{id}` | roles with `finance.read` | One bank line with allocations and reversal |
| GET | `/api/v1/payments/{id}/candidates` | roles with `finance.read` | Match-1.2 candidates with points and reasons |
| POST | `/api/v1/payments/{id}/allocations` | Accounts Officer | Match, split or keep credit (`Idempotency-Key` header; writes receipt, events, seat hold) |
| POST | `/api/v1/payments/{id}/not-a-fee` | Accounts Officer | Mark a bank line as not a fee (reason needed) |
| POST | `/api/v1/payment-allocations/{id}/reversal` | Accounts Officer | Reverse one allocation with a reason; keeps the row and the receipt |
| GET | `/api/v1/receipts`, `/api/v1/receipts/{id}/pdf` | roles with `finance.read` | Receipt list, one-page receipt PDF |
| GET | `/api/v1/finance/journal.csv` | roles with `finance.read` | Journal CSV for accounting |
| GET | `/api/v1/finance/overview` | roles with `finance.read` | Queue, matched, not-a-fee, fees received, credit and pending counts |
| GET | `/api/v1/finance/students` | roles with `finance.read` | Students for the ledger search |
| GET | `/api/v1/finance/students/{id}/ledger` | roles with `finance.read` | Fee plan, instalments, ledger entries and credit balance |
| GET, POST | `/api/v1/approvals` | roles with `finance.read` / Accounts Officer | List refund and waiver requests, or ask for one |
| POST | `/api/v1/approvals/{id}/decision` | Finance Head | Approve or reject; the same person gets 403 `SELF_APPROVAL` |
| GET, POST | `/api/v1/faculty/terms` | Head of Department | List terms, or add one (needs `faculty.read`) |
| GET | `/api/v1/faculty/terms/{id}/workload` | Head of Department | Workload board CI-S5 for your department: load bars, open groups with candidates, exceptions |
| GET | `/api/v1/faculty/terms/{id}/proposal` | Head of Department | Two allocation options for the open groups (rule and share first) |
| POST | `/api/v1/faculty/terms/{id}/assignments` | Head of Department | Add a course group to your department |
| POST | `/api/v1/faculty/assignments/{id}/assign` | Head of Department | Assign or replace a teacher; 422 `LOAD_LIMIT`, 422 `NOT_QUALIFIED` |
| POST | `/api/v1/faculty/terms/{id}/allocation/approve` | Head of Department | Approve the allocation and publish `allocation_approved` |
| GET | `/api/v1/faculty/assignments.csv?term_id=...` | Head of Department | Allocation list by department as CSV (logged with the purpose) |
| PATCH | `/api/v1/faculty/teachers/{id}` | Head of Department | Other duties hours and note, unavailable times (needs `If-Match`) |
| POST | `/api/v1/faculty/teachers/{id}/qualifications` | Head of Department | Approve a course for a teacher |
| POST | `/api/v1/faculty/teachers/{id}/qualifications/{course_id}/revoke` | Head of Department | Remove a qualification (kept in the table, marked revoked) |
| GET, POST | `/api/v1/faculty/load-exceptions` | Head of Department | List or request a load exception with a reason and an end date |
| POST | `/api/v1/faculty/load-exceptions/{id}/decision` | Head of Department | Approve or reject an exception; an expired date gets 422 `END_DATE_PASSED` |
| GET | `/api/v1/faculty/me?term_id=...` | Teacher | Own load, assignments, qualifications and exceptions only |
| GET | `/api/v1/timetables/terms` | roles with `timetable.read`, `approve` or `publish` | Terms for the timetable studio |
| GET, POST | `/api/v1/timetables/versions` | read / Coordinator | List versions of a term, or make a new draft (copies the latest or a chosen version) |
| GET | `/api/v1/timetables/versions/{id}` | read | Version CI-S4 view: meetings, conflicts, soft penalty, slots, rooms, sections, teachers |
| POST | `/api/v1/timetables/versions/{id}/generate` | Coordinator | Quick capacity check first (422 `NOT_SOLVABLE`), then the solver; keeps locked meetings |
| POST | `/api/v1/timetables/versions/{id}/check` | read | Run the hard rule checker and store the conflicts |
| POST | `/api/v1/timetables/versions/{id}/repairs` | Coordinator | Repair selected conflicts (`Idempotency-Key` header); 202 with job result and a new draft version; 422 `NOT_SOLVABLE` |
| POST | `/api/v1/timetables/meetings/{id}/move` | Coordinator | Manual move (`If-Match`); 422 `HARD_RULE` with the reason, 409 `MEETING_LOCKED` |
| POST | `/api/v1/timetables/meetings/{id}/lock` | Coordinator | Lock or unlock a meeting (`If-Match`) |
| GET | `/api/v1/timetables/meetings/{id}/options` | read | Free cells for a manual move |
| POST | `/api/v1/timetables/versions/{id}/submit` | Coordinator | Submit a draft with 0 hard conflicts; 422 `HARD_CONFLICTS` otherwise |
| POST | `/api/v1/timetables/versions/{id}/approve` | Registrar | Approve a submitted version; 403 `SELF_APPROVAL` for the submitter |
| POST | `/api/v1/timetables/versions/{id}/publish` | Registrar | Publish an approved version; the old published version is archived |
| GET | `/api/v1/timetables/versions/{id}/compare?other=...` | read | Added, removed and changed meetings between two versions |
| GET | `/api/v1/timetables/versions/{id}/sections/{section_id}/timetable.ics`, `.pdf` | read | Calendar file and one-page PDF for one section |
| GET | `/api/v1/timetables/me` | Teacher | Own published timetable only; "No published timetable yet." when none |
| GET | `/api/v1/timetables/me/timetable.ics`, `.pdf` | Teacher | Own published timetable as ICS or PDF |
| POST | `/api/v1/timetables/sections/{id}/capacity-check` | Coordinator | Section size against the largest room: numbers and shortfall |
| GET | `/api/v1/jobs/{id}` | roles with timetable read/approve/publish, reports, admissions, finance or faculty read | Job polling: status, result or error of a job (generate or repair) |
| GET | `/api/v1/overview` | roles with `reports.read` | CI-S1: pipeline counts by stage, Stuck list with age and owner, pending approvals with a direct approve action for simple items, outbox counts |
| GET | `/api/v1/reports/admissions-funnel`, `.csv` | roles with `reports.read` | Admissions funnel (enquiry → submitted → recommended → offered → accepted → enrolled), by programme, CSV export (logged) |
| GET | `/api/v1/reports/collection`, `.csv` | roles with `reports.read` | Fee collection: demand, collected, waived, outstanding, by programme, by instalment, by month, CSV export (logged) |
| GET | `/api/v1/parentconnect/topics` | staff with `admissions.read` | Notice topics (legal duty on urgent safety) |
| GET, POST | `/api/v1/parentconnect/guardians` | staff read / Admissions Officer | Guardians with links and consent, open contact tasks; add a guardian (409 duplicate mobile) |
| POST | `/api/v1/parentconnect/guardians/{id}/block` | Admissions Officer | Wrong number: stop all messages, cancel waiting deliveries and open a task |
| POST | `/api/v1/parentconnect/tasks/{id}/done` | Admissions Officer | Close a guardian contact task |
| GET | `/api/v1/parentconnect/students` | staff with `admissions.read` | Enrolled students for links and audiences |
| POST | `/api/v1/parentconnect/links` | Admissions Officer | Link a guardian to a student (409 when the pair exists) |
| POST | `/api/v1/parentconnect/links/{id}/verify`, `/revoke` | Admissions Officer | Verify or revoke a guardian link |
| GET | `/api/v1/parentconnect/guardians/{id}/consents` | staff with `admissions.read` | Current consent per topic and the full history rows |
| POST | `/api/v1/parentconnect/links/{id}/consents` | Admissions Officer | Record consent yes or no (append-only row) |
| GET, POST | `/api/v1/parentconnect/templates` | staff read / Admissions Officer | Versioned templates; 422 when the text has amounts or long numbers |
| POST | `/api/v1/parentconnect/templates/{id}/approve` | Registrar | Approve a template version and retire the old approved one |
| POST | `/api/v1/parentconnect/notices` | Admissions Officer | Save a draft notice from an approved template (422 `TEMPLATE_NOT_APPROVED`) |
| POST | `/api/v1/parentconnect/notices/{id}/preview` | staff with `admissions.read` | AC1 counts: to send, not sent, reasons, samples, approval need |
| POST | `/api/v1/parentconnect/notices/{id}/send` | Admissions Officer | Queue deliveries; >100 or urgent go to `awaiting_approval` |
| POST | `/api/v1/parentconnect/notices/{id}/approve` | Registrar | Approve and queue; 403 `SELF_APPROVAL` for the person who prepared it |
| GET | `/api/v1/parentconnect/notices`, `/notices/{id}` | staff with `admissions.read` | Notice list and delivery report with masked contacts |
| GET | `/api/v1/parentconnect/notices.csv` | staff with `admissions.read` | Delivery report CSV (masked contacts, export logged) |
| GET, POST | `/api/v1/parentconnect/conversations` | staff read / Admissions Officer | Guardian replies by office with due time; reply to or close a conversation |
| GET | `/api/v1/parentconnect/portal` | guardian (`portal.read_own`) | CI-S6 portal: child, fees, Pay instalment steps, receipts, timetable, messages, consent |
| POST | `/api/v1/parentconnect/portal/consent`, `/language` | guardian | Change what I receive (new history row) or language |
| POST | `/api/v1/parentconnect/portal/reply` | guardian | Reply up to 1,000 characters; goes to the right office with a due time |
| GET | `/api/v1/parentconnect/portal/conversations`, `/{id}` | guardian | Own replies and answers (another guardian's id is 404) |
| GET | `/api/v1/parentconnect/portal/receipts/{id}/pdf` | guardian | Open a fee receipt PDF for a linked student only |

Errors always have the shape `{"error": {"code", "message", "fields", "request_id"}}`. The same request id is in the `X-Request-Id` header. A refused permission call (403) writes an `access.denied` row to the audit log.

## Screens (web)

| Path | Screen |
| --- | --- |
| `/` | Setup status: API and database check |
| `/login` | Sign in |
| `/accept-invite?token=...` | Set a password from an invite link |
| `/dashboard` | Home with the screens your role can open |
| `/overview` | Registrar overview CI-S1: pipeline counts, Stuck list with age and owner, pending approvals with an Approve button for simple items, outbox counts |
| `/reports` | Reports: admissions funnel and fee collection, with CSV export |
| `/admissions` | Admissions Desk board CI-S9: stage counts, free seats, applications, enquiries, new application, CSV export |
| `/admissions/application?id=...` | Application CI-S2: details, eligibility, checklist, documents, AI suggestion, offer, fee plan, student |
| `/admissions/rules` | Eligibility rules: list, add or change (Registrar) |
| `/enquiry` | Public enquiry form CI-S10 (no login) |
| `/ai` | AI helpers: Document Reader, Notice Writer, Reply Sorter |
| `/admin/users` | Users: invite, role, end date, active flag |
| `/admin/masters` | Programmes, intakes, sections, rooms, teachers, courses, fee structures (form or CSV) |
| `/admin/audit` | Audit history: who did what and when |
| `/finance` | Campus Finance: import statement, three-column matching CI-S3, receipts, journal CSV |
| `/finance/ledger` | Student ledger: fee plan, instalments, entries, refund and waiver requests |
| `/finance/approvals` | Finance approvals CI-S13: refund and waiver decisions (Finance Head) |
| `/faculty` | Workload board CI-S5: load bars with limit line, open groups, two proposals, exceptions, CSV export (Head of Department) |
| `/faculty/me` | My workload: own load bar, teaching, qualifications, unavailable times, exceptions (Teacher) |
| `/timetable` | TimeTable AI studio CI-S4: grid with days across, view by section, teacher or room, only conflicts, red edge on conflicts, conflict list with repair, generate, lock, possible moves, compare versions, submit, approve, publish, section ICS and PDF |
| `/timetable/me` | My timetable: own meetings from the published version, with ICS and PDF download (Teacher) |
| `/parentconnect` | ParentConnect staff: guardians and links, consent history, templates, notice preview with counts and reasons, send, approvals, deliveries, replies, CSV (Admissions Officer, Registrar) |
| `/portal` | Guardian portal CI-S6: phone first, large text, one column. Child, fees with Pay instalment steps, Open receipt, messages, timetable, change what I receive, reply up to 1,000 characters (Guardian) |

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
  app/admissions.py  Admissions Desk: enquiry, application, checklist, documents, rules, offer, seats, fee plan
  app/finance.py     Campus Finance: statement import, match-1.2, allocation, reversal, receipts, ledger, approvals
  app/faculty.py     Faculty Intelligence: terms, workload board, proposals, assignments, exceptions, qualifications
  app/timetable_engine.py  pure TimeTable rules: hard checker, soft penalty, capacity check, solver, repair
  app/timetable.py   TimeTable AI: versions, generate, repair, move, lock, compare, submit, approve, publish, ICS/PDF, events
  app/parentconnect_engine.py  pure ParentConnect rules: recipient reasons, quiet hours, weekly limit, least-info text check, masks
  app/mail.py        email adapter: local mail catcher table `email_catcher`; `MAIL_PROVIDER=down` simulates an outage
  app/parentconnect.py  ParentConnect: guardians, links, consent, templates, notices, worker, conversations, guardian portal
  app/mock_bank.py   mock bank statement and truth file generator (PRD 16.1)
  app/pdf_tools.py   small one-page PDF writer for receipts
  app/public.py      public enquiry form routes (no login)
  app/overview.py    registrar overview CI-S1 and reports (admissions funnel, fee collection, CSV export)
  app/outbox.py      outbox worker: student_enrolled capacity check, retries, failed events (also inside the API process)
  app/jobs.py        job polling endpoint GET /api/v1/jobs/{job_id}
  app/workers.py     offer expiry worker (every 5 minutes, also inside the API process)
  app/storage.py     private local document storage (api/storage, not in git)
  tests/             pytest tests
db/migrations/  SQL migrations (0001 baseline, 0002 foundation, 0003 masters, 0004 ai, 0005 admissions, 0006 finance, 0007 faculty, 0008 timetable, 0009 timetable scope, 0010 parentconnect)
web/            Next.js app
  src/lib/api.ts         fetch helper with one error type
  src/lib/admissions.ts  admissions types, labels and document upload helper
  src/lib/finance.ts     finance types, rupee format and matching helpers
  src/lib/faculty.ts     faculty types, load helpers and error text
  src/lib/timetable.ts   timetable types, status labels and error text
  src/lib/parentconnect.ts  parentconnect types, labels, date and rupee helpers
  src/lib/overview.ts    overview and report types, age and error helpers
  src/lib/masters.ts     form and table layout for the seven master kinds
  src/lib/roles.ts       role names and rupee format
  src/app/login          sign in
  src/app/accept-invite  set password from an invite
  src/app/enquiry        public enquiry form CI-S10
  src/app/(app)/admin    users, masters and audit history screens
  src/app/(app)/admissions  board CI-S9, application CI-S2, eligibility rules
  src/app/(app)/finance     matching CI-S3, student ledger, approvals CI-S13
  src/app/(app)/faculty     workload board CI-S5, my workload (teacher)
  src/app/(app)/timetable   timetable studio CI-S4, my timetable (teacher)
  src/app/(app)/parentconnect  ParentConnect staff screen
  src/app/(app)/portal     guardian portal CI-S6
  src/app/(app)/overview   registrar overview CI-S1
  src/app/(app)/reports    admissions funnel and fee collection reports
docs/decisions/ Decision notes (PRD Section 19)
docs/testing.md  P0 test map (T-01 to T-21), unit, security and end-to-end tests
docs/known-limitations.md  What this P0 demo build does not do yet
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
cd api && .venv/Scripts/python -m app.workers --once   # release expired seat holds now (the API also runs this every 5 minutes)
cd api && .venv/Scripts/python -m app.mock_bank --out sample_data   # demo bank statement CSV (+ truth file in sample_data/truth)
cd api && .venv/Scripts/python -m app.timetable    # handle pending student_enrolled events (capacity check per section)
cd api && .venv/Scripts/python -m app.parentconnect --once   # send due ParentConnect emails now (worker loop: omit --once)
cd api && .venv/Scripts/python -m app.outbox --once   # process pending outbox events now (worker loop: omit --once; the API also runs this every 30 s)
```

## Admissions settings (`.env`)

| Setting | Default | What it does |
| --- | --- | --- |
| `OFFER_REPLY_DAYS` | `7` | Days the applicant has to accept an offer before the seat hold expires |
| `OFFER_EXPIRY_INTERVAL_SECONDS` | `300` | How often the offer expiry worker runs |
| `WORKER_ENABLED` | `true` | Start the expiry worker inside the API process |
| `DOCUMENT_STORAGE_DIR` | `api/storage` | Private folder for uploaded documents (not in git) |
| `DOCUMENT_MAX_BYTES` | `5242880` | Largest document file (5 MB) |

Web: the public form uses `NEXT_PUBLIC_ORG_SLUG` (default `mit-indore`) to find the college.

## Faculty demo data (after `python -m app.seed`)

The seed adds the term **January 2027** (4 January to 15 May 2027) for the Computer Applications department:

- Dr. Neha Kulkarni (T001): 16 teaching hours, limit 18, qualified for BCA-101, BCA-102 and BCA-104. Unavailable Friday 14:00 to 18:00 (training).
- Arjun Rao (T004): 14 teaching hours, limit 18, qualified for BCA-101, BCA-102 and BCA-104.
- Leela D'Souza (T005): 4 teaching hours plus 6 other duties (Examination cell), limit 18, qualified for BCA-103 only.
- Open groups: BCA-104 Databases, Section B, groups B1 and B2, 2 hours each.

The HOD (Dr. Meera Iyer) is linked to the Computer Applications department. The teacher user (neha.kulkarni@mit.edu.in) is linked to T001. Add BCA-105 Cloud Basics as an open group to see the "Nobody is qualified for Cloud Basics" gap.

## Timetable demo data (after `python -m app.seed`)

The seed adds rooms **Lab 2** (30 seats, lab) and sets BCA Section B to **34 students**. For the January 2027 term it adds 30 time slots (Monday to Friday, six periods, lunch gap after period 3), course requirements (BCA-104 Databases: 2 h theory + 2 h lab in one block), a published version **3** and a draft version **4** (copy of 3). Both have exactly one conflict: **ROOM_CAPACITY** — "Section B has 34 students. Lab 2 has 30 seats."

Try it as Manoj Patel (TimeTable Coordinator):

1. Open `/timetable`, choose v4 (draft). The grid shows the red edge on the BCA-104 lab block for Section B.
2. Press **Generate** — the API stops before the algorithm with "Laboratory hours needed: 34. Available: 30." (422 `NOT_SOLVABLE`).
3. Select the conflict and press **Repair selected** — a new draft v5 is made with groups B1 and B2 of 17 students each, 0 hard conflicts and 2 changed meetings (Dr. Kulkarni keeps B1, Arjun Rao takes B2).
4. Press **Submit** — "Version 5 submitted. 0 hard conflicts, 2 meetings changed".
5. Sign in as Dr. Alok Trivedi (Registrar) and **Approve**, then **Publish**. Teachers now see v5 on `/timetable/me` with ICS and PDF.

## ParentConnect demo data (after `python -m app.seed`)

The seed adds six topics, six approved English templates (least-information text: no amounts), guardian **Sanjay Kumar Verma** (`sanjay.verma@mit.edu.in`) linked and verified to **Riya Verma** (`riya.verma@mit.edu.in`, BCA Section A) with a fee plan (₹57,200) and consent for fees and timetable.

Try it as Ritu Saxena (Admissions Officer) on `/parentconnect`:

1. Pick a topic and approved template, choose a student or section, then **Save draft and preview**. The preview shows to send, not sent, reasons (for example link not verified, consent missing) and the message text.
2. Press **Send notice**. Normal messages queued in quiet hours (20:00 to 08:00) go out at 08:00 next morning.
3. Sign in as Sanjay Kumar Verma and open `/portal` on a phone: fees with **Pay instalment** steps, **Open receipt**, messages, timetable, **What I receive** toggles, reply box up to 1,000 characters.
4. An urgent notice, or a notice to more than 100 guardians, waits for Dr. Alok Trivedi (Registrar) to approve on the same screen.

| Setting | Default | What it does |
| --- | --- | --- |
| `MAIL_PROVIDER` | `catcher` | `catcher` writes emails to the `email_catcher` table; `down` simulates an outage so deliveries show `email_delayed` and retry |

## Overview, reports and worker settings (`.env`)

| Setting | Default | What it does |
| --- | --- | --- |
| `STUCK_AFTER_DAYS` | `2` | An item in the CI-S1 Stuck list when it waits longer than this many days |
| `OUTBOX_INTERVAL_SECONDS` | `30` | How often the outbox worker runs inside the API process |
| `OUTBOX_MAX_ATTEMPTS` | `5` | Tries before an outbox event is marked `failed` (with `last_error`) |
| `WORKER_ENABLED` | `true` | Runs the offer expiry worker and the outbox worker inside the API process |

## Case study seed (after `python -m app.seed`)

The seed builds the whole Riya Verma story end to end with one command, and is safe to run again:

- Enquiry **ENQ-2026-0001** → application **APP-2026-0187** → four documents verified → recommended → offer and seat hold → fee plan ₹57,200 = 28,600 + 14,300 + 14,300 → accepted → first instalment paid (payment `CASE-STUDY-001`, receipt `RCT-<year>-0001`, allocation) → student **STU-2026-0001** in BCA Section A.
- Guardian Sanjay Kumar Verma linked and verified to Riya, consent rows for fees and timetable, ParentConnect topics and approved English templates.
- Timetable: published version 3 and draft version 4 for January 2027.

Try it as Dr. Alok Trivedi (Registrar):

1. Open `/overview`. Stage counts show enrolled students. Anything waiting longer than `STUCK_AFTER_DAYS` appears in the Stuck list with its age and owner role.
2. Pending approvals: an application that needs approval, a submitted timetable version or a notice waiting for approval gets an **Approve** button. The button calls the normal endpoint, so the audit log and the two-person rules still apply.
3. Open `/reports`: the admissions funnel and the fee collection report. Both have an **Export CSV** link; every export is written to the audit log.

## Finance settings (`.env`)

| Setting | Default | What it does |
| --- | --- | --- |
| `MATCH_FORMULA` | `match-1.2` | Formula name saved on each match and allocation |
| `AUTO_MATCH_FROM` | `90` | Points needed for an automatic match during import |
| `AUTO_MATCH_MARGIN` | `15` | The best candidate must lead the second one by this many points |
| `MATCH_DATE_WINDOW_DAYS` | `7` | Days around the due date that earn the 10 date points |
| `STATEMENT_MAX_BYTES` | `2097152` | Largest statement CSV (2 MB) |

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

## Tests

```bash
cd api && .venv/Scripts/python -m pytest -q
```

The suite needs the Docker database and no network. It covers every P0 test in PRD Section 17 (T-01 to T-13, T-16, T-18, T-20, T-21), unit rules (seats, fee plans, match points, overlap, timetable checks, load), concurrent offers, events and reversals, a role-x-office security test, and Riya Verma from enquiry to published timetable. See `docs/testing.md` for the test map. Known gaps are in `docs/known-limitations.md`.

## Status

- [x] Checkpoint 0 — Project setup
- [x] Checkpoint 1 — Foundation: auth, roles, tenant, audit
- [x] Checkpoint 2 — Admin and masters
- [x] Checkpoint 3 — AI gateway and helpers
- [x] Checkpoint 4 — Admissions Desk
- [x] Checkpoint 5 — Campus Finance
- [x] Checkpoint 6 — Faculty Intelligence
- [x] Checkpoint 7 — TimeTable AI
- [x] Checkpoint 8 — ParentConnect
- [x] Checkpoint 9 — Overview, reports, workers
- [x] Checkpoint 10 — Testing and hardening

See `CHECKPOINTS.md` for the full plan.
