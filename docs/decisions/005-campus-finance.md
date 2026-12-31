# 005 — Campus Finance (Checkpoint 5)

PRD refs: Section 3.3 (the payment nobody recognizes), 6.4 (CI-M4), 9.3 (CI-S3),
12.4 (finance endpoints), 16.1 (mock bank statement generator), 15.1, 17 (T-02,
T-05, T-06, T-07, T-20, T-21).

## What we built

- `db/migrations/0006_finance.sql`:
  - fee heads and scholarship added to `fee_structure` (`fee_heads`, `scholarship`)
    and `fee_plan` (`fee_heads`, `scholarship_paise`); `waived_paise` added to
    `fee_plan_instalment` with a check `paid + waived <= amount`.
  - `bank_account` — the institute account. The seed adds "Fee Collection Account"
    (`DEMO-FEE-0001`).
  - `bank_statement` — one imported CSV file with opening, closing, credits, debits
    and the counts: lines, new, already known, auto matched, in queue.
  - `payment` — one bank line: value date, direction (`credit`/`debit`), amount in
    paise, bank reference, narration, status (`unmatched`, `partly_allocated`,
    `matched`, `not_fee`), match formula and score. **Unique (bank_account_id,
    bank_reference)** stops repeats.
  - `receipt` — number `RCT-YYYY-NNNN`, unique per organization, one per student per
    allocation request.
  - `payment_allocation` — links a payment to an instalment (`kind = instalment`) or
    keeps an extra amount as credit (`kind = credit`). Status `active` or `reversed`;
    the row is never deleted.
  - `reversal` — the correction entry with a reason; the old allocation and receipt
    stay visible.
  - `finance_approval` — refund and waiver requests: requester, approver, amount,
    reason, status. Database check: `decided_by <> requested_by` (two-person rule).
  - `finance_idempotency` — saved answer for an `Idempotency-Key` on allocation.
  - RLS and SELECT/INSERT/UPDATE grants (no DELETE) on every new table.
- API module `api/app/finance.py` (no prefix; exact PRD paths):
  - `POST /api/v1/bank-statements` — CSV import (Accounts Officer only).
  - `GET /api/v1/bank-statements`, `GET /api/v1/bank-accounts`.
  - `GET /api/v1/payments` (queue with status/search filters), `GET /api/v1/payments/{id}`.
  - `GET /api/v1/payments/{id}/candidates` — formula `match-1.2`, candidates with
    points and reasons; 409 `ALREADY_MATCHED` when there is nothing left to match.
  - `POST /api/v1/payments/{id}/allocations` — match, split or keep credit. Needs an
    `Idempotency-Key` header.
  - `POST /api/v1/payments/{id}/not-a-fee` — needs a reason.
  - `POST /api/v1/payment-allocations/{id}/reversal` — reversal entry with a reason.
  - `GET, POST /api/v1/approvals`, `POST /api/v1/approvals/{id}/decision`.
  - `GET /api/v1/receipts`, `GET /api/v1/receipts/{id}/pdf` (PDF built by
    `api/app/pdf_tools.py`, no extra library).
  - `GET /api/v1/finance/journal.csv` — journal file for accounting.
  - `GET /api/v1/finance/students?q=`, `GET /api/v1/finance/students/{id}/ledger`,
    `GET /api/v1/finance/overview`.
- Mock bank statement generator `api/app/mock_bank.py` (PRD 16.1):
  `python -m app.mock_bank --lines 40 --out sample_data` writes
  `sample_data/statement_YYYYMMDD.csv` and the truth file in its own folder
  `sample_data/truth/truth_YYYYMMDD.csv`. The truth file (correct owner per line) is
  never sent to the matching code. Options: `--with-reference-percent`,
  `--name-variation high|none`, `--repeat-from` + `--repeat-lines` (lines from an
  earlier statement), `--wrong-total` (breaks the closing balance by ₹1,200).
- Web screens: `/finance` (import form, three columns CI-S3, receipts), `/finance/ledger`
  (student ledger, refund and waiver requests), `/finance/approvals` (CI-S13).
  New nav links and dashboard cards for roles with `finance.read`.
- Seed: fee heads 48,000 + 9,000 + 3,000 + 2,000 = ₹62,000, merit scholarship 10% of
  tuition = ₹4,800, payable ₹57,200; one demo bank account.

## Rules and how they work

- **Fee plan and scholarship.** `fee_structure.fee_heads` lists the heads and
  `scholarship` says `{"head": "tuition", "percent": 10}`. On approval the plan keeps
  a copy of the heads and `scholarship_paise` (10% of the tuition head, half up), and
  the instalments still add up to the payable total: ₹57,200 = ₹28,600 + ₹14,300 +
  ₹14,300. A fee structure without heads has no scholarship (0).
- **Statement total check.** Opening + credits − debits must equal the closing balance
  the officer typed. If not, the API refuses the whole file with 422 `TOTAL_MISMATCH`,
  the difference and every number in `fields`; nothing is saved. A bad line gives 422
  `BAD_ROW` with each row number; nothing is saved.
- **Repeat import.** A known `(bank_account, bank_reference)` is skipped and counted
  in `already_known`, so the same CSV can be sent again safely (PRD T-06).
- **Match score `match-1.2` (pure function).**
  - Amount 40: equal to the open amount of the candidate instalment; 15 if equal to
    the total due on the fee plan; else 0.
  - Reference 30: the application number or student number appears in the narration
    (spaces and dashes ignored).
  - Name 20: similarity × 20, where similarity = 0.45 for the same surname + up to
    0.45 when the first names are close (difflib ratio at least 0.7), taking the best
    of the student and the guardian name. With payer "SANJAY K VERMA": Sanjay Kumar
    Verma 0.90 → 18; Suresh Verma 0.45 → 9; Mahesh Jain 0 → 0. The payer name is
    the part after the mode in a narration like `UPI-SANJAY K VERMA-COLLEGE FEE`.
  - Date 10: within 7 days of the due date.
  - Riya, Rahul and Kavita with a ₹28,600 line: 68, 59 and 50. **Auto match only at
    90 points or more and no other candidate within 15 points** (PRD AC2, AC3, T-05).
    An auto match is made during the import and writes an audit row with `auto: true`.
- **Allocation order and limits.** "Match" pays the student's open instalments
  earliest due first, up to the payment amount; any rest is kept as credit in the same
  student account. "Split" takes explicit instalment amounts and optional credit
  lines (for one payment covering two children). The sum can never pass the payment
  or the amount due: 422 `OVER_ALLOCATED` (AC4, T-21). A fully paid instalment gives
  409 `INSTALMENT_PAID`; a matched payment gives 409 `ALREADY_MATCHED`.
- **Receipts and events.** One receipt per student per allocation request. Paying
  instalment 1 in full writes `first_instalment_paid` to the outbox in the same
  transaction; paying it for an accepted applicant also makes the one student record
  (`STU-YY-NNNN`), converts the seat hold, sets the application to `enrolled` and
  writes `student_enrolled` (same rules as the admissions enrolment).
- **Nothing is deleted.** A reversal adds a `reversal` row with a reason, marks the
  allocation `reversed`, reopens the instalment (`paid_paise` goes down, status back
  to `due` or `partly_paid`), recomputes the payment status and writes the
  `payment_reversed` outbox event. Receipts and old allocations remain visible and
  the ledger shows both the payment and its reversal.
- **Credit balance.** Active `credit` allocations minus approved refunds. Shown on
  the ledger and in the overview.
- **Two-person rule.** Accounts Officer asks for a refund (from credit) or a waiver
  (on one instalment). Finance Head decides. The same person gets 403 `SELF_APPROVAL`
  and a `finance.approval.self_approval_blocked` audit row (AC5, T-07); the database
  check constraint is the second guard. Refund cannot pass the credit balance
  (`OVER_REFUND`), waiver cannot pass the amount due (`OVER_WAIVER`).
- **Ledger.** Entries: charge (each instalment), payment (credit), credit kept,
  reversal, waiver, refund, with a running balance = due − credit. Both the payment
  and its reversal stay visible after a correction.
- **Exports.** Receipt PDF (one page, Helvetica, built in `pdf_tools.py`), journal CSV
  (receipts positive, reversals, refunds and waivers negative), both logged in the
  audit trail.
- **Permissions.** Existing matrix only: Accounts Officer imports, matches, reverses,
  asks for refunds and waivers; Finance Head reads and approves; Registrar,
  Admissions, Administrator and System Administrator have no finance access (403).
  Finance Head cannot import. No new permission was needed.

## Why these choices

- **Scoring as a pure function** with the formula name stored on the payment and each
  allocation (PRD: "Scoring is a pure function, and its version is stored with each
  result"). Weight changes can come later as `match-1.3` without changing old rows.
- **Simple name similarity, no AI.** The PRD says AI is not required for matching;
  text similarity is a small deterministic rule.
- **Unique bank reference in the database**, not only in code, so two imports at the
  same time cannot both add the same line.
- **Idempotency key saved in a table** so a double click or a retry returns the first
  answer and never makes a second receipt.
- **Money in integer paise everywhere**; the screens type whole rupees and convert.
- **Local PDF writer and no new package** to keep setup short and offline.
- **Accepted applicants can be matched** (fee plan without a student yet): the first
  paid instalment in full makes the student record and both events, so the finance
  flow and the admissions flow both work for the demo.

## What else was considered

- OCR or a bank API: not in P0; CSV with a total check is what the PRD asks for.
- Apply credit to a later instalment automatically: not needed now; credit stays on
  the ledger and can be refunded through the two-person rule.
- Automatic reversal approval queue: reversals are a direct accounts action with a
  reason and a visible entry; refunds and waivers use the approval queue.
- Fee heads editable in the Masters screen: the seed sets them for the BCA fee
  structure; the Masters form still edits the instalments and total. A heads editor
  can follow in a later checkpoint.

## How it was tested

- `python -m app.migrate` applied `0006_finance.sql`; `python -m app.seed` added the
  fee heads, scholarship and demo bank account.
- `pytest`: **80 tests pass** (66 before + 14 new in `api/tests/test_finance.py`):
  match-1.2 unit cases (Riya 68, Rahul 59, Kavita 50, reference found 98, total due
  15, date window, auto rule 90 and margin 15); TOTAL_MISMATCH with ₹1,200 difference
  imports nothing; BAD_ROW row numbers; repeat import skips known references; T-05
  candidate scores and no auto match; reference-found auto match with reason and
  audit; 422 `OVER_ALLOCATED` (T-21) and part above amount due; Idempotency-Key
  required and repeated; receipt number, PDF and journal CSV; split across two
  students with credit balance and ledger; overpayment keeps credit; not a fee and
  reversal (rows kept, instalment reopened, second reversal refused); refund two-person
  rule 403 `SELF_APPROVAL` with audit row and database check constraint (T-07);
  finance head approves and credit goes down; waiver approval; permissions for every
  other role; accepted application paid from the bank makes student + both events;
  tenant isolation (404 across organizations), no DELETE; mock generator with truth
  file apart, repeats and wrong total.
- Live smoke run on the seeded database: signed in as Farida Sheikh; seeded bank
  account found; wrong closing balance refused with `Statement total differs by
  ₹1,200`; import of 3 lines (2 credits, 1 debit) gave 2 in queue and 1 not a fee;
  repeat import gave 3 already known and 0 new; Riya Verma scored 58
  (40 + 0 + 18 + 0, instalment 2); match gave `RCT-2026-0001`; a ₹15,000 line paid
  instalment 3 and kept ₹700 as credit; ledger showed due ₹0 and credit ₹700;
  receipt PDF `%PDF-1.4`; journal CSV rows; refund request by accounts officer with
  self approval 403 `SELF_APPROVAL`, then finance head approved and credit became
  ₹200; reversal via API reopened instalment 3 for the browser check.
- Browser check: `/finance` as Farida showed the summary cards, import form, three
  columns with Riya at 58 points and reasons, the fee plan with split inputs, and
  receipts with PDF links; `/finance/ledger` showed the summary, instalments with
  status and the running ledger (payment, credit, reversal, refund entries);
  `/finance/approvals` as Deepak showed the pending refund card and the Approve
  button, approved it and showed the empty state. No page-level sideways scroll at
  390 px or 450 px.
- `npx tsc --noEmit` and `npm run build` pass (16 pages, including `/finance`,
  `/finance/ledger`, `/finance/approvals`).

## Not done yet

- Fee heads and the scholarship rate are seeded for the BCA fee structure; the
  Masters form does not edit them yet.
- Applying the credit balance to a later instalment is not automated.
- The refund is recorded, not sent to a bank or payment gateway (P1 gateway
  sandbox).
- The ledger screen covers students; an accepted applicant without a student record
  has its plan on the matching screen only until the first instalment is paid.
- Rate limits on the import endpoint are not added yet.
