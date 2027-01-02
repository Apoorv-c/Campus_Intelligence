# 010 — Testing and hardening (Checkpoint 10)

PRD refs: 15.1 (audit and security), 17 (testing strategy and P0 tests), 18.1
(ready for student demonstration).

## What changed

- Added `api/tests/test_p0_acceptance.py`: one test for each P0 acceptance test
  in PRD Section 17 — T-01 to T-13, T-16, T-18, T-20, T-21.
- Added `api/tests/test_units.py`: direct unit tests for the seat count
  formula, fee plan instalments, match points, overlap rules, timetable checks
  and teacher load.
- Added `api/tests/test_security_matrix.py`: a role-x-office test that signs in
  as all 12 demo roles (the public applicant has no login) and calls 30 office
  endpoints. The expected answer comes from the permission matrix, so a route
  guard that drifts from PRD Section 4 fails the test. Every refused call must
  also write one audit row.
- Added `api/tests/test_end_to_end.py`: Riya Verma from enquiry to published
  timetable in one organization, including the second instalment through a bank
  statement and receipt, and a check of the audit history.
- Hardening change: a refused permission now writes an `access.denied` audit
  row (actor, role, method, path, needed permission, request id). This covers
  the PRD control "views are logged" and test T-13 (Accounts Officer opens a
  mark sheet: 403 and audit event). The helper is `audit_denied` in
  `api/app/db.py`; it is called from `require_permission`, `require_any` (timetable
  and ParentConnect), `require_job_read` and the document upload role check.
  An audit write failure is logged and does not hide the 403 answer.
- Added `docs/testing.md` (test map and how to run), `docs/known-limitations.md`,
  and short notes in the README.

## Why

Checkpoint 10 asks for all P0 tests to pass, unit tests for seats, fee plans,
match points, overlap, timetable checks and load, integration tests for
concurrent offers, events and reversals, an end-to-end test, a role-x-office
security test, width checks, audit history, README setup under 30 minutes, and
written known limitations.

## What was considered instead

- **Only a mapping table to the existing module tests.** The module tests
  already covered most P0 IDs. A mapping table alone is hard to show and easy
  to drift. Named tests per ID make the PRD list visible in pytest output. The
  existing module tests stay as they are.
- **Playwright or Vitest browser suite.** Deferred. It needs a browser install
  and a dev server in every test run. The checkpoint asks for one end-to-end
  flow test; the API test runs the whole flow against the real database, and the
  width check is done by hand in the preview browser.
- **Denial logging in HTTP middleware.** Rejected. The permission dependency
  knows the role and the needed permission; middleware would also have to log
  401s and route 404s, which adds noise to the audit log.
- **A separate worker process only.** Rejected. The workers still start inside
  the API process for the demo, and each has a `--once` CLI for a separate
  process later.

## How it was tested

- New tests: `pytest tests/test_units.py tests/test_p0_acceptance.py tests/test_security_matrix.py tests/test_end_to_end.py` — 25 passed.
- Full API suite (`pytest -q`) — all tests passed.
- Refused calls: the security matrix test checks that the number of
  `access.denied` audit rows equals the number of 403 answers.
- Width check in the desktop browser preview: dashboard, overview, reports,
  admissions, finance, timetable and ParentConnect at 390, 768 and 1440 px;
  login and guardian portal at 390 px. No horizontal scroll on any checked
  screen (see `docs/testing.md`).

## Requirements affected

PRD 15.1, 17 and 18.1; P0 tests T-01 to T-13, T-16, T-18, T-20 and T-21;
acceptance criteria AC1 to AC5 where the tests touch them.
