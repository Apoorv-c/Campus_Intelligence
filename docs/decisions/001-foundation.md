# Decision note 001 — Foundation: login, roles, tenant isolation, audit

Date: 26 December 2026

## What we changed
Added the foundation tables and the first API endpoints:
- Tables: `organization`, `role` (13 rows), `app_user`, `auth_session`, `audit_event`.
- Login, logout and "who am I" endpoints with an eight-hour-safe cookie (10 hours).
- A deny-by-default permission matrix for the 13 roles in code (`api/app/permissions.py`).
- Row-level security on every tenant table, keyed on `app.organization_id`.
- An insert-only audit log. One error shape for all errors. Cursor paging and version check helpers.
- A seed command that creates Malwa Institute of Technology and Skills and 12 login users (one for each login role; the public applicant has no login).

## Why
- The PRD asks for Argon2id, lock after 5 failures in 15 minutes, a 10-hour cookie session, deny-by-default permissions, RLS by organization id, and an audit log that can only get new rows (Sections 4, 11.1, 12.1, 12.2, 15.1).
- The API connects as a separate database role `campus_app` (no superuser, no RLS bypass, no DELETE). Migrations and the seed use the owner role. So RLS and the insert-only rule are enforced by the database, not only by code.
- Login must find a user before the organization is known. Two small `SECURITY DEFINER` functions (`auth_find_user`, `auth_find_session`) do only that lookup. All other queries run with the tenant id set.
- Permissions stay in code for now. They are easy to read and to test, and they do not need a database table until roles become editable.

## What we considered instead
- A session table with the raw token. Rejected: a database leak would give working sessions. We store only the SHA-256 hash of the token.
- Filtering by organization in every SQL query. Rejected as the only guard: one missed `WHERE` would leak data. RLS guards at the database level; the tenant filter stays in queries too.
- One database user for everything. Rejected: the owner can bypass RLS and change the audit log.
- `updated_at` and `version` bumps by trigger. We bump `updated_at` by trigger, but `version` is bumped by the update statement itself. Login failure counters then do not make a record look "changed" to other users.

## How we tested it
- `python -m app.migrate` applied `0002_foundation.sql`; the seed created 12 users.
- `pytest tests/test_foundation.py`: 23 tests pass. They cover login, logout, me, case-insensitive email, wrong password (401), 5 failures lock the account (429 with `Retry-After`), login audit row, 13 roles, Section 4 restrictions, 403 on `/roles` for an admissions officer, RLS read and write isolation, no rows without an organization id, insert-only audit, no DELETE for the app role, error shape for 404 and 422, request id echo, cursor round trip, unknown filter, bad cursor, `If-Match` parse and 409 `STALE_VERSION`.
- Live check with curl against the running API: login sets `ci_session` (HttpOnly, SameSite=lax, Max-Age=36000); me returns user and permissions; `/roles` is 403 for admissions officer and 13 roles for system admin; logout is 204 and me is 401 after; unknown route returns the error shape.

## Which requirement it affects
- Section 4 (roles and limits), 11.1 (identity), 12.1 (permissions), 12.2 (multi-tenant safety), 15.1 (audit history), 11 (API rules: error shape, paging, version check).
- Checkpoint 1 in `CHECKPOINTS.md`.

## Known limits for now
- One email belongs to one organization (email is unique across the database). Multi-campus support comes later if needed.
- Password reset and user invitation arrive in Checkpoint 2.
- `version` must be bumped by each update statement; `update ... set version = version + 1` is the rule for later modules.
