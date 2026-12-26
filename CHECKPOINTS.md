# Campus Intelligence — Build Checkpoints

Source: AI Mill Campus Intelligence PRD v1.0 (December 2026), file `AI_Mill_Campus_Intelligence_PRD - Final.pdf`.

## How we work

- We build one checkpoint at a time, in the order below.
- I stop at the end of each checkpoint. You check the result, then we move on.
- I ask for your approval before every git commit. No commit without your "yes".
- When the PRD gives a choice (stack, UI, extras), I write a short decision note: what, why, what else was considered, how it was tested, which requirement it affects (PRD Section 19).
- We do not remove these PRD rules: one student record, human approval for admissions / refunds / timetables, consent before guardian messages, policy answers with a source.

## Fixed choices from the PRD

- Platform: responsive web application, browser only. Must work at 390, 768 and 1440 px widths.
- Architecture: modular monolith, one container for the API, one PostgreSQL database, one private bucket for files, background workers from the same code, jobs table in PostgreSQL, outbox events saved in the same transaction as the change (Sections 8, 14).
- Money: integer paise in the database, whole rupees on screen, `currency: "INR"`.
- Tenants: `organization_id` from the session, plus PostgreSQL row-level security.
- Internal IDs are UUIDs. Readable numbers (APP-2026-0187, STU-27-0034, RCT-2026-1129) are display fields.
- Seed data uses the PRD case study only (Malwa Institute, Riya Verma). No real data.

## Chosen stack (confirmed by user)

| Part | Choice | Why |
| --- | --- | --- |
| Backend | Python + FastAPI | User choice. Clear, typed, good for rules and workers |
| Database access | SQLAlchemy + Alembic (hand-written SQL migrations) | RLS, triggers and constraints stay visible |
| Frontend | Next.js (TypeScript, App Router) | User choice. One project for screens and routing |
| Database | PostgreSQL 16 + pgvector in Docker | PRD needs RLS, exclusion constraints, full text search, pgvector |
| Tests | pytest (API) and Vitest / Playwright (web, later) | Mock phone, mail catcher and AI provider for a demo |

No managed Postgres provider is needed now. Docker runs Postgres locally. We can move to a hosted Postgres in an Indian region later for the demo URL (Section 14.1).

## P0 — Core Starter Build (target: student demonstration, Section 18.1)

| # | Checkpoint | PRD ref | Days | Done when |
| --- | --- | --- | --- | --- |
| 0 | Project setup | 1.4, 14 | 1 | Repo layout (api/, web/, db/, docs/), README with setup in under 30 min, Docker Postgres 16 with pgvector, Alembic baseline, API health check, web home page calls API, dev servers start |
| 1 | Foundation: auth, roles, tenant, audit | 4, 11.1, 12.1, 12.2, 15.1 | 3 | Login/logout/me, Argon2id, lock after 5 failures, cookie session (10 h), all 13 roles from Section 4, deny-by-default permissions, RLS, `audit_event` insert-only, every business table has the standard columns (id, organization_id, version, created/updated at/by), 409 on stale version, error shape, cursor paging |
| 2 | Admin and masters | 5.1, 6.5, 9.8, 12.6 | 2 | Screens for users (invite, role, end date, cannot change own role), programmes, intakes, sections, rooms, teachers, courses, fee structures; form or CSV entry; admin cannot open documents or payments; audit history screen CI-S8 |
| 3 | AI gateway, Document Reader, Notice Writer, Reply Sorter | 13 | 2 | Prompt files with name and version, JSON schema outputs, timeouts and retries, daily cost limit, `ai_call` log, document reader suggests fields only, fallback to manual typing (503 path), hidden text in a file is data only |
| 4 | Admissions Desk CI-M1 | 3, 6.1, 9.2, 9.9/CI-S9, 9.10/CI-S10, 12.3 | 4 | Enquiry to enrolled path, duplicate check (mobile, name + DOB, merge), programme checklist, 4 document statuses, verify / return with reason, AI suggestion beside the image, eligibility rules as approved settings with source and date, recommend, registrar approves, offer + seat hold in one transaction with lock (AC1: 409 NO_SEAT), expiry worker every 5 min holds (reply time), 422 DOCUMENT_MISSING on recommend (AC2), free seats = capacity − enrolled − holds, waiting list suggestion, minor guardian rule (AC4), fee plan created on approval (₹57,200 = 28,600 + 14,300 + 14,300), acceptance + first instalment → enrolled, `student_enrolled` outbox event, public form CI-S10, board CI-S9, application CI-S2, CSV export |
| 5 | Campus Finance CI-M4 | 3.3, 6.4, 9.3/CI-S3, 12.4 | 5 | Fee structure → fee plan → instalment; scholarship 10% of tuition; bank statement CSV import with opening + credits − debits = closing (refuse whole file, show difference); mock bank statement generator (Section 16.1) with truth file kept apart; unique (bank_account, bank_reference) stops repeats; pure scoring function match-1.2 (amount 40, reference 30, name 20, date 10; auto only ≥ 90 and no other candidate within 15); candidates with reasons; three-column matching screen; allocate / split / not a fee; 422 OVER_ALLOCATED (AC4); allocation order earliest due first; receipts RCT-YYYY-NNNN; reversal entries (nothing deleted); credit balance; refund two-person rule with 403 for self-approval (AC5) and finance approvals screen CI-S13; student ledger; receipts PDF and journal CSV export; `first_instalment_paid` and `student_enrolled` events |
| 6 | Faculty Intelligence CI-M7 | 6.7, 9.5/CI-S5 | 2 | Qualifications, weekly limit, other duties, unavailability, assignments, exceptions; total load and remaining hours; 422 LOAD_LIMIT (AC1), 422 NOT_QUALIFIED (AC2); exception end date check (AC3); proposal rule (largest remaining, tie to same section) and both options shown; workload board with load bars and limit line; assignment list export; no teacher ranking, no student feedback; `allocation_approved` event |
| 7 | TimeTable AI CI-M2 | 3.4, 6.2, 9.4/CI-S4, 12.5 | 4 | Timetable versions and meetings; DB unique constraints on (version, slot, teacher), (version, slot, room), (version, slot, section, group) plus whole-section vs own-group check; hard rule checker as a separate function; quick capacity check before generate (AC3: 34 needed, 30 available, stop before algorithm); algorithm: sort by difficulty, place with lowest penalty, backtracking with step cap, 60 s worker limit; soft penalty rule; conflict list and grid with red edge; manual move refused with reason; repair selected conflicts, split group proposal (AC2: 0 conflicts, B1/B2 of 17, ≤ 2 changed meetings); lock meetings; compare versions; submit → registrar approves → publish; unpublished version stays hidden from teachers (AC4); `student_enrolled` triggers capacity check for that section only; ICS and PDF per section |
| 8 | ParentConnect CI-M3 | 6.3, 9.6/CI-S6, 12.6 | 3 | Guardian link (unique student + guardian, verified), consent history rows per topic, topics list, channels email + portal, templates versioned and approved; notice preview counts with reasons (AC1); consent re-checked just before each send (AC2: skipped_consent); cross-student access returns 404 (AC3); quiet hours 20:00–08:00, send at 08:00 next day (AC4); max 3 normal messages a week, combine into summary; least-information message text; > 100 recipients needs approval; urgent needs second person; 18th birthday pauses guardian access; guardian portal (phone first, large text, one column, change what I receive, reply up to 1,000 chars, Pay instalment, Open receipt); delivery status; email adapter with local mail catcher; English notices in P0, Hindi in P1 |
| 9 | Registrar overview, reports, workers | 7, 9.1/CI-S1, 10, 12.6 | 2 | CI-S1 pipeline counts by stage, "Stuck" list with age and owner, pending approvals, approve simple items; reports admissions funnel and collection; one-command seed of the full case study (Riya Verma end to end); outbox worker; job polling endpoint `GET /api/v1/jobs/{job_id}`; loading, empty and error states for every screen in Section 9 |
| 10 | Testing and hardening | 15, 17, 18.1 | 4 | All P0 tests pass: T-01 to T-13, T-16, T-18, T-20, T-21; unit tests for seats, fee plans, match points, overlap, timetable checks, load; integration tests for concurrent offers, events, reversals; end-to-end test from enquiry to timetable; role-x-office security test; 390/768/1440 widths checked; audit history checked; README setup under 30 min; known limitations written down |

P0 total: about 32 working days (roughly 6 to 7 weeks for one person, full time).

## P1 — Commercial Expansion (after P0 is accepted)

| # | Checkpoint | PRD ref | Days |
| --- | --- | --- | --- |
| 11 | Campus Admin CI-M5: room bookings with 15 min cleaning block, exclusion constraint, 409 with two alternatives, service requests with priority rules, critical words, emergency number, reopen within 3 days, screen CI-S11 | 6.5, 9.11 | 3 |
| 12 | Campus Knowledge CI-M6: policy documents and versions, no overlapping approved versions, passages, role filter before search, keyword + meaning search, RAG answer with numbered sources and version/date, number check, safety questions fixed contacts, search-only fallback, screen CI-S7, T-14/T-17 | 6.6, 9.7, 12.6 | 3 |
| 13 | Placement Intelligence CI-M8: employers, openings, skills with weights, consent check each time, match 65% example, must-have shown as "not yet ready", no protected fields, shortlist with reason (422 REASON_REQUIRED), pipeline, screen CI-S12, T-19 | 6.8, 9.12 | 3 |
| 14 | Remaining P1: refunds and waivers with approval, payment gateway sandbox, Hindi notices, bulk import of masters, department dashboards, T-15, T-22 | 5.2 | 3 |

P1 total: about 12 working days (roughly 2.5 weeks).
P0 + P1 total: about 44 working days (about 9 weeks for one person).

## P2 — Advanced Innovation (optional, only if time and mentor agree)

Timetable solver with preferences, late-fee forecast, several campuses in one organization, document checks against official sources, alumni mentor network (Section 5.3).

## 5-day delivery schedule (user limit)

A solo developer needs about 32 working days for P0. To finish in 5 days we keep the PRD core flow and the P0 acceptance tests, and we move the P1 modules and extra polish to "Stretch" (only if time is left).

| Day | Checkpoints | What we deliver |
| --- | --- | --- |
| Day 1 | 0, 1, 2 | Setup and database (done), login and 13 roles, tenant isolation, audit log, error format, version check, admin screens, masters: programmes, sections, rooms, teachers, courses, fee structures, users |
| Day 2 | 4 (and AI part of 3) | Admissions Desk: enquiry, application, checklist, document upload and verify, eligibility rules, recommend, registrar offer with seat hold and lock, fee plan, board and application screens, public form, AI document reader with schema check and manual fallback, `student_enrolled` event |
| Day 3 | 5, 6 | Campus Finance: fee plan, bank CSV import with total check, mock statement generator, match score with reasons, unmatched queue, allocate/split, receipts, reversal, refund two-person rule, finance approvals, ledger. Faculty: workload bars, assign, limit and qualification checks, exceptions |
| Day 4 | 7, 8 | TimeTable AI: versions, hard rule checker, capacity pre-check, generate with backtracking, conflicts, repair with split groups, compare, submit, approve, publish, ICS export. ParentConnect: guardian links, consent, preview counts, send with quiet hours and caps, guardian portal, reply, 18th birthday pause |
| Day 5 | 9, 10 | Registrar overview and stuck list, reports, outbox worker, one-command seed of the Riya Verma case study, P0 tests T-01 to T-13, T-16, T-18, T-20, T-21, README setup check, known limitations, demo script |

### Stretch (only if time is left)
- Campus Knowledge CI-M6 (policy answers with sources), Campus Admin CI-M5 (room bookings, service requests), Placement CI-M8.
- Hindi notices, payment gateway sandbox, notice writer AI, reply sorter AI, PDF exports, department dashboards.

### What we keep from the PRD even in 5 days
- One student record, human approval of offers, refunds and timetable, consent before guardian messages.
- Riya Verma fee plan ₹57,200 = 28,600 + 14,300 + 14,300, match score 68, 0 hard conflicts after repair, 2 groups of 17.

## Checkpoints from Section 18.1 we must show at the end

- App runs at a URL, works at 390, 768 and 1440 px.
- Each role sees only what Section 4 allows.
- Records survive a server restart.
- Enquiry → application → document check → offer → enrollment → fee instalment → section → timetable runs end to end.
- Riya Verma fee plan: ₹57,200 = 28,600 + 14,300 + 14,300. Timetable: 0 hard conflicts.
- AI outputs validated by schema, invalid output handled on screen.
- Loading, empty and error states on every screen in Section 9.
- Audit history shows who did what and when.
- All P0 tests in Section 17 pass.
- A classmate can set the project up from the README in under 30 minutes.
- Seed data loads with one command.
- Known limitations are written down.
