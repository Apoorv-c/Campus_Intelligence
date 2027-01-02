# 009 — Registrar overview, reports and workers (Checkpoint 9)

PRD refs: 7 (overview), 9.1 / CI-S1, 10 (reports), 12.6, 8 / 14 (outbox, jobs).

## What we built

- **CI-S1 overview** — `GET /api/v1/overview` (`api/app/overview.py`) and screen `/overview`.
  - Pipeline counts by stage (the six application stages, open enquiries, all statuses).
  - **Stuck list**: anything waiting longer than `STUCK_AFTER_DAYS` (default 2), oldest first, with age and the role that owns the next step. Sources:
    - applications in draft, submitted, recommended, waiting list, offered or accepted;
    - open enquiries;
    - pending refund and waiver requests (Finance Head);
    - timetable versions: submitted (Registrar), approved but not published (Registrar), draft with conflicts (TimeTable Coordinator);
    - notices waiting for approval (Registrar);
    - open guardian contact tasks and guardian replies (office owner);
    - bank lines in the matching queue (Accounts Officer);
    - pending load exceptions (Head of Department).
  - **Pending approvals**: the same items that need a decision, with a direct approve action when the signed-in role may approve. The action is a POST to the normal endpoint (`/admissions/applications/{id}/approve`, `/timetables/versions/{id}/approve`, `/parentconnect/notices/{id}/approve`, `/approvals/{id}/decision`, `/faculty/load-exceptions/{id}/decision`). The overview never approves by itself: all rules, two-person checks (`403 SELF_APPROVAL`) and audit rows stay in the normal endpoints. An item prepared by the signed-in user shows "Another person must approve it" and no button.
- **Reports** — `GET /api/v1/reports/admissions-funnel` and `GET /api/v1/reports/collection`, plus `.csv` exports and screen `/reports`:
  - funnel reached counts: enquiries → submitted → recommended → offered → accepted → enrolled, conversion from the previous step and from enquiries, breakdown by programme, counts by current status; optional `programme_id`, `intake_id`, `from`, `to` filters;
  - collection: demand, collected (active instalment allocations), waived, outstanding, credit, refunded, collection percent; by programme, by instalment, by month;
  - each CSV export writes one `reports.exported` audit row.
- **One-command seed of the full case study** — `python -m app.seed` now builds Riya Verma end to end: enquiry ENQ-2026-0001 → application APP-2026-0187 → four verified documents → recommended → offer and seat hold → fee plan ₹57,200 = 28,600 + 14,300 + 14,300 → accepted → first instalment paid (payment, allocation, receipt) → student STU-2026-0001 in Section A → guardian link, consent → ParentConnect topics and approved English templates. Every step checks first, so a second run adds nothing.
- **Outbox worker** — `api/app/outbox.py`, `python -m app.outbox --once` (or loop), also running inside the API process every `OUTBOX_INTERVAL_SECONDS`. Pending events are read in order with `FOR UPDATE SKIP LOCKED`. `student_enrolled` runs the section capacity check (same function as before, `handle_student_enrolled` in `timetable.py`). Other event types are marked processed with no further side effect in P0. A handler error rolls the handler work back (savepoint), adds one attempt and sets the next `available_at` (30 s, 60 s, 120 s …). After `OUTBOX_MAX_ATTEMPTS` the event is `failed` with `last_error`. The existing `python -m app.timetable` entry point still works.
- **Job polling** — `GET /api/v1/jobs/{job_id}` moved from `timetable.py` to `api/app/jobs.py`. It returns the job status (`queued`, `running`, `completed`, `failed`), request, result or error. Roles with timetable read/approve/publish, reports, admissions, finance or faculty read may poll; another tenant's job is 404.
- **Loading, empty and error states** — checked every Section 9 screen. The new `/overview` and `/reports` screens have all three. The ParentConnect staff screen got a loading line and empty states for the guardian and template lists.

## Why

- The registrar needs one place to see where the pipeline is blocked and who owns the next step, and to approve simple items without hunting through screens.
- Approving through the existing endpoints keeps one rule set and one audit trail. A separate "quick approve" path would bypass the two-person and status rules.
- The outbox worker turns the existing event table into a real queue with retries, so a failing handler cannot stop other events.
- A single seed command that builds the whole case study makes the demo and setup simple (PRD 18.1: "Seed data loads with one command").

## What else was considered

- **A generic `job` table** for reports and other work: not needed yet. The only long-running work in P0 is the TimeTable generate/repair job (`timetable_job`), so the polling endpoint reads that table. A second job table can be added when a real async job appears.
- **Reports as async jobs**: the funnel and collection queries are one or two SQL rounds, so they run synchronously. CSV downloads are immediate; only the export audit row is added.
- **A separate "approve" action per kind in overview**: replaced by the existing endpoint paths, so the overview cannot drift from the rules.
- **Stuck list based on status only**: we use age (oldest first) with a configurable threshold, so a fresh item is not called stuck.

## How it was tested

- `api/tests/test_overview.py` (5 tests):
  - overview counts, Stuck list age/order/owner for every source, pending approvals, direct approve action for a notice and a timetable version, no action for a refund (wrong role) and for a notice prepared by the same user;
  - tenant isolation and role guard (`teacher` 403, no session 401);
  - funnel counts and percentages, filters and error cases, collection summary and breakdowns, both CSV exports and their audit rows, role guard;
  - outbox worker: processed event, future event skipped, failing handler retried, then `failed` after the last attempt;
  - job polling: fields, roles, other tenant 404, bad id 404, teacher 403.
- Existing suite still passes, including `test_timetable.py` (which calls `process_enrollment_events` and polls `/api/v1/jobs/{id}`).
- Seed run twice: first run added the case study rows, second run added 0 rows.
- `web`: `npx tsc --noEmit` and `npm run build` pass (26 routes, including `/overview` and `/reports`).

## Known limits

- The overview screen was not checked in a browser in this checkpoint.
- Reports cover the whole organization; only the funnel has date, programme and intake filters.
- Hindi notices, the payment gateway and the P1 modules are still P1 (Checkpoint 14).
