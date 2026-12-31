# 004 — Admissions Desk (Checkpoint 4)

PRD refs: Section 3 (Admissions Desk), 6.1, 9.2 (CI-S2 application), 9.9 (CI-S9 board),
9.10 (CI-S10 public form), 12.3, 15.1.

## What we built

- `db/migrations/0005_admissions.sql`:
  - `eligibility_rule` — approved rules per programme: code, label, type (`min_age_years`,
    `min_percentage`, `required_documents`, `guardian_under_age`), value, **source**, **effective_date**,
    `approved_by`, `approved_at`, active flag.
  - `enquiry` — number `ENQ-YYYY-NNNN`, name, mobile, email, date of birth, programme, intake, source
    (`public_form`, `walk_in`, `phone`, `camp`), status (`open`, `converted`, `closed`).
  - `application` — number `APP-YYYY-NNNN`, applicant details, guardian, marks, status
    (`draft`, `submitted`, `recommended`, `waiting_list`, `offered`, `accepted`, `enrolled`, `rejected`,
    `withdrawn`, `offer_expired`, `merged`), last eligibility result, timestamps for each step.
  - `application_document` — one checklist row per required document with four states:
    `missing`, `uploaded`, `verified`, `returned` (with reason). File name, type, size, private storage key,
    AI suggestion JSON, prompt version and confidence.
  - `offer` — one per application: status (`active`, `accepted`, `expired`, `withdrawn`), offered at,
    reply time `expires_at`.
  - `seat_hold` — status (`active`, `expired`, `released`, `converted`), `expires_at`. A partial unique index
    allows only **one active hold per application**.
  - `student` — the one student record per application (`application_id` unique), number `STU-YY-NNNN`.
  - `fee_plan` + `fee_plan_instalment` — made from the fee structure on approval; amount in paise,
    due date per instalment, paid amount, payment reference, status.
  - `outbox_event` — events saved in the same transaction as the change.
  - RLS and grants on every table (SELECT, INSERT, UPDATE for `campus_app`; no DELETE).
  - `public_org_by_slug()` SECURITY DEFINER function so the public form can find the college without a login.
- API module `api/app/admissions.py` (prefix `/admissions`) and `api/app/public.py` (prefix `/public`).
- Worker `api/app/workers.py` runs inside the API process every 5 minutes (`offer_expiry_loop`,
  `OFFER_EXPIRY_INTERVAL_SECONDS=300`), and can run alone with `python -m app.workers --once`.
- Private file storage `api/app/storage.py`: files go in `api/storage/` (not in git). A file is served only
  to a signed-in role with `document.read`.
- Web screens: `/admissions` (CI-S9 board + applications + enquiries + new application + CSV export),
  `/admissions/application?id=...` (CI-S2 application), `/admissions/rules` (eligibility rules),
  `/enquiry` (CI-S10 public form, no login).

## Rules and how they work

- **Checklist per programme.** The active `required_documents` rule gives the document kinds; without a rule
  the default is photo, class 10 marksheet, class 12 marksheet and identity proof. Documents start as
  `missing`.
- **Documents.** Upload accepts JPG, PNG, WebP or PDF up to `DOCUMENT_MAX_BYTES` (default 5 MB). A new upload
  puts the row back to `uploaded` and clears the old check. Verify needs `document.verify`; return needs a
  reason (3 to 300 characters). The AI helper (`POST .../documents/{id}/suggest`) saves its suggestion on the
  document but never changes the document status. There is no OCR in P0, so the officer pastes the text shown
  on the document; if the AI fails, the API returns 503 and the screen says to type the values by hand.
- **Extra documents may be missing.** `GET .../duplicates` and create/convert check for an existing record by
  mobile or by name + date of birth. A match returns 409 `DUPLICATE_APPLICANT` with the matching number;
  the officer can confirm and create anyway, or `POST .../merge` moves the documents and closes the duplicate
  as `merged`.
- **Recommending** needs `application.recommend` (Admissions Officer). Every checklist document must be
  `verified`; otherwise 422 `DOCUMENT_MISSING` with each document and its state (PRD AC2). Then the approved
  eligibility rules run against the data (age on the intake start date, marks, guardian for minors).
  A failed rule returns 422 `NOT_ELIGIBLE` with the rule code. The result, with the source and effective date
  of each rule, is shown on the screen and stored on the application.
- **Approving** needs `application.approve` (Registrar). One transaction:
  1. lock the application row, then lock the intake row (`FOR UPDATE`) so two approvals cannot take the same
     last seat;
  2. check guardian (PRD AC4), documents and rules again;
  3. free seats = capacity − enrolled − active holds whose reply time is still open. If free is 0, roll back
     and return 409 `NO_SEAT` with `free_seats: "0"` and `waiting_list: "Suggested"` (PRD AC1);
  4. insert the offer (reply time = `OFFER_REPLY_DAYS`, default 7), the seat hold, the fee plan and its
     instalments from the intake/programme fee structure (BCA: ₹57,200 = ₹28,600 + ₹14,300 + ₹14,300);
  5. set the application to `offered`, write the audit row and the `offer_created` outbox event.
- **Waiting list.** Officer can move a submitted or recommended application to `waiting_list`.
- **Expiry worker.** Every 5 minutes it finds active holds past `expires_at`, sets the hold to `expired`, the
  offer to `expired`, the application to `offer_expired` when it is still offered, writes an audit row and an
  `offer_expired` outbox event. The seat is free again at once.
- **Acceptance and enrolment.** Accepting records `accepted_at` on the offer. With the first instalment paid
  (payment reference needed) the same call marks instalment 1 paid, makes the student record and fee plan
  link, converts the hold, sets the application to `enrolled`, and writes `student_enrolled` to the outbox in
  the same transaction. Without payment, the applicant stays `accepted` and can be enrolled later with
  `POST .../enrol`.
- **Reject** needs a reason, releases the active hold, withdraws the active offer and sets `rejected`.
- **Permissions added:** `admissions.rules` for Registrar (change rules). Everything else uses the existing
  matrix: Admissions Officer reads and writes, recommends, uploads and verifies; Registrar reads, approves and
  changes rules; System Administrator and finance roles have no admission access.

## Why these choices

- **Row lock on the intake, not on a counter table.** The capacity lives on the intake row. Locking it inside
  the approval transaction is simple and correct under two real threads; a test proves one wins and one gets
  409 `NO_SEAT`.
- **One active hold per application** is a database unique index, not just code.
- **The worker runs in the API process** for P0 (one container, PRD Section 14) and sleeps before its first
  run so tests and start-up are not delayed. A separate process is one command if the API is ever scaled out.
- **Local private folder instead of an object bucket.** No cloud service is needed for P0; the storage module
  is small and can be swapped for a private bucket later without changing routes.
- **Rules with source and date, not hard-coded numbers.** The Registrar adds or changes a rule through the
  API or the rules screen; every change records who approved it and when.
- **Static Next.js routes for the screens.** `/admissions/application?id=...` is a static page with a query
  parameter because Next 16 with Cache Components refuses to prerender a client layout on a dynamic path
  segment at build time.

## What else was considered

- OCR for the document image: not available offline; the officer pastes the document text for the AI helper,
  and the manual path is always open.
- Section-level seat holds: PRD allocates sections later (sections appear after enrolment); seats are held at
  intake level here.
- Deleting documents or applications: no DELETE grant for the application role; rows change state instead.

## How it was tested

- `python -m app.migrate` applied `0005_admissions.sql`; `python -m app.seed` added the eligibility rules.
- `pytest`: **66 tests pass** (52 before + 14 new in `api/tests/test_admissions.py`):
  public form programmes and free seats; public enquiry with mobile duplicate and name + DOB duplicate;
  enquiry → convert → application with four checklist rows; minor guardian rule (AC4) on create, submit and
  after a fix with `If-Match`; stale version 409; duplicate search and merge with file move; document upload
  (type and size checks), verify, return with reason, permission blocks (Registrar cannot verify, System
  Administrator cannot read a file); AI suggestion saved beside the document without changing status; bad AI
  output gives 503 with the manual message and saves nothing; recommend blocked with 422 `DOCUMENT_MISSING`
  (AC2) and 422 `NOT_ELIGIBLE`; officer cannot approve (403); registrar approval makes offer, hold, fee plan
  57,200 = 28,600 + 14,300 + 14,300 and the `offer_created` event; accept with first instalment makes
  `STU-26-0001` and one `student_enrolled` event, seats 60 → 59; accept without payment then enrol; reject
  releases hold and withdraws offer; capacity 1 with two applicants gives 409 `NO_SEAT` (AC1) and the waiting
  list works after the expiry worker releases the hold; two real threads approve at once and exactly one gets
  the seat; rules CRUD permissions, duplicate code 409, source required, stale version 409; board, CSV export
  and 403 for admin; tenant isolation and no DELETE.
- Live smoke run against the seeded database: signed in as Ritu Saxena, public programmes showed BCA with
  60 free seats and ₹57,200; application APP-2026-0001 for Riya Verma; all four documents uploaded and
  verified; AI suggestion returned Riya Verma, 78.6%, marksheet; recommend passed with source
  "Academic Council minutes, 12 June 2026"; officer approve got 403; registrar approve gave an offer ending
  in 7 days, fee plan 5,720,000 paise and 59 free seats; accept with first instalment gave `STU-26-0001`
  and 59 free seats; CSV export had the row.
- Browser: signed in as Ritu, opened `/admissions` (board with stages, free seats table, Riya Verma row),
  opened the application screen (details, eligibility with source and date, four verified documents, AI
  suggestion panel, fee plan ₹28,600 + ₹14,300 + ₹14,300, student record STU-26-0001), opened
  `/admissions/rules` (8 rules with source and date), opened `/enquiry` without login (programmes BBA and
  BCA, seats and fee shown). Checked 450 px width: no page-level sideways scroll after the row wrap fix.
- `npx tsc --noEmit` and `npm run build` pass (13 pages).

## Not done yet

- Finance matching of the first instalment against a bank statement arrives in Checkpoint 5; for now the
  acceptance screen records the payment reference typed by the officer.
- The application screen has no merge button (the API and tests cover merge with two records).
- Notices to the applicant or guardian are not sent; there is no mail sender in P0.
- The public form has no rate limit or captcha yet.
