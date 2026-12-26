# 002 — Admin and masters (Checkpoint 2)

PRD refs: Section 5.1 (admin), 6.5 (rooms), 9.8 (masters and users screens), 12.6, 9.0 (screen CI-S8 audit history).

## What we built

- Tables in `db/migrations/0003_masters.sql`: `programme`, `intake`, `section`, `room`, `teacher`, `course`, `fee_structure`.
  Each has the standard columns (id, organization_id, version, created/updated at/by), row-level security, and an `updated_at` trigger.
- Invite columns on `app_user`: `invite_token_hash`, `invite_expires_at`, `invite_accepted_at`.
  A SECURITY DEFINER function `auth_find_invite(token_hash)` finds the user before the organization is known.
- `api/app/users.py`: list, invite, change a user. An admin cannot change their own role or deactivate themselves (422 with the field reason).
  A role change or deactivation ends that user's open sessions at once.
- `api/app/masters.py`: one shape for seven master lists:
  - `GET /api/v1/masters/{kind}` (cursor paging, search, filters)
  - `POST /api/v1/masters/{kind}`
  - `GET /api/v1/masters/{kind}/{id}`
  - `PATCH /api/v1/masters/{kind}/{id}` (needs `If-Match`, else 409 `STALE_VERSION`)
  - `POST /api/v1/masters/{kind}/import` (CSV, all rows or nothing)
- `api/app/audit.py`: `GET /api/v1/audit`, newest first, filters on record type, action and actor (screen CI-S8).
- Web screens (Next.js): sign in, accept invite, home, Users, Masters, Audit history.
- Seed: two programmes, intakes, sections A and B, four rooms, three teachers, five courses and the BCA fee structure
  (₹57,200 = ₹28,600 + ₹14,300 + ₹14,300 in paise: 5720000 = 2860000 + 1430000 + 1430000).

## Why these choices

- **Fee structure instalments are a JSONB list on the fee structure.** The application role has no DELETE grant, so a
  child table could not be swapped on edit. A list keeps the sum check in one place: `total_paise` is always computed
  from the list. Fee plans in Checkpoint 5 copy the list into their own rows.
- **One validator, not seven copies.** `Field` rules in `masters.py` check type, length, choices, dates, foreign keys and
  the fee rules. The same validator handles forms and CSV rows, so a CSV row gets the same checks as a typed form.
- **CSV import is all or nothing.** All rows are checked before any insert. On any problem the API returns 422
  `IMPORT_FAILED` with `row N: column` keys and imports nothing. CSV uses readable keys (`programme_code`, `intake_name`)
  instead of UUIDs. Fee structures are grouped by `programme_code` + `name`, one row per instalment.
- **Invite without mail in P0.** There is no mail sender in P0. The API makes a one-time token, stores only its hash,
  and returns the link once to the administrator. The user sets a password (10+ characters) on `/accept-invite`.
  The token ends after 7 days and works once.
- **Self-protection in the API, not only in the UI.** The UI disables the role list when editing yourself, and the API
  refuses the change too (422 `VALIDATION_ERROR` with `role` field).
- **Same-origin rewrite in Next.js.** Browser calls go to `/api/...` on the web server, which passes them to the API.
  The session cookie then works for `localhost:3000` and `127.0.0.1:3000` alike.
- **Masters read vs write.** Every role that plans work reads masters (`masters.read`: admissions, registrar, timetable,
  campus admin, HOD via faculty, finance roles). Only the System Administrator writes masters (`masters.write`).
  The admin still has no `document.read` and no `finance.read`.

## What else was considered

- Separate REST modules for each master list. Rejected: seven near-identical files with the same four bugs.
- Hard delete for masters. Rejected: PRD audit/ledger rules point to deactivate (`is_active`) instead. No DELETE grant.
- Email invite sender (SMTP or service). Deferred to a later checkpoint; a hidden token would not be testable in the demo.
- Table-level audit triggers in SQL. Kept the existing pattern: API writes an audit row in the same transaction with
  actor, role, request id and IP.

## How it was tested

- `python -m app.migrate` applied `0003_masters.sql`.
- `python -m app.seed` created 21 master rows; run again adds nothing.
- `pytest`: 38 tests pass (23 foundation + 15 new). New tests in `api/tests/test_admin_masters.py` cover:
  invite → accept → sign in, single-use and expired invite, duplicate email, applicant role refused, self role change
  refused, self deactivate refused, role change revokes the old session, stale version 409, user list filters and paging,
  all seven master lists (create, read, update, 404, duplicate 409, validation 422, no DELETE route 405),
  fee structure sum (5720000), mismatched intake, CSV all-or-nothing, CSV for related masters and fee structure,
  rights (officer reads but cannot write), tenant isolation (org B sees nothing, 404 on org A ids),
  audit history content, filters, paging and permission, admin has no document or payment permission.
- Web: `npx tsc --noEmit` and `npm run build` pass. In the browser: sign in as `admin@mit.edu.in`, dashboard,
  Masters shows the seeded programmes, Fee structures shows ₹28,600 + ₹14,300 + ₹14,300, Users lists the 12 demo users,
  Audit history lists the sign-in. Console shows no failed requests.

## Not done yet

- No mail is sent for invites. The administrator shares the link.
- Teacher screen is the master record only; qualifications, limits and unavailability come in Checkpoint 6.
- Screens are simple forms and tables; 390/768/1440 checks are part of Checkpoint 10.
