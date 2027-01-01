# 007 — TimeTable AI (Checkpoint 7)

PRD refs: 3.4, 6.2 (CI-M2), 9.4 (CI-S4 studio), 12.5, 15.1, tests T-08, T-09, T-11 and AC1 to AC4.

## What we built

- `db/migrations/0008_timetable.sql` and `0009_timetable_scope.sql`:
  - `course_requirement` — weekly hours, session length (1 or 2 h) and room kind per course and kind (theory, lab).
  - `time_slot` — Monday to Friday, periods 1 to 6. Unique (organization, day, period).
  - `timetable_version` — term, version number, status `draft`, `submitted`, `approved`, `published` or `archived`, parent version, stored conflicts and repair proposal, who submitted, approved and published. **Unique (term, version_no)** and a partial unique index that allows only one published version per term.
  - `meeting` — one row per meeting: section, course, teacher, room, start slot, duration 1 or 2 h, group label (NULL = whole section), kind, room kind, students, locked.
  - `meeting_slot` — one row per occupied hour. **Unique (version, slot, teacher)**, **(version, slot, room)**, **(version, slot, section, group)**. A trigger `meeting_slot_section_guard` refuses a whole-section meeting and an own-group meeting of the same section in the same slot (migration 0009 lets the unique rule report the same group, and the trigger report only the mixed case).
  - `timetable_job` — generate / repair job log with idempotency key unique per organization.
  - RLS and SELECT/INSERT/UPDATE grants on all tables; DELETE only on `meeting` and `meeting_slot` (a draft can be regenerated), never on versions or jobs.
- `api/app/timetable_engine.py` — pure functions, no database:
  - `check_hard_rules(meetings, snapshot)` — separate checker. Codes: `TEACHER_CLASH`, `ROOM_CLASH`, `SECTION_CLASH` (whole section vs own group or the same group), `ROOM_CAPACITY`, `ROOM_TYPE`, `TEACHER_NOT_QUALIFIED`, `TEACHER_UNAVAILABLE`, `TEACHER_LOAD`, `SLOT_SPAN`. Stable ids such as `ROOM_CAPACITY:<meeting_id>` or `TEACHER_CLASH:<teacher>:<slot>`.
  - `soft_penalty(meetings, snapshot, reference)` — 5 × changed meeting (against the published version) + 3 × teacher run over 3 hours in a day + 2 × student gap hour. Preferences are not modelled (0).
  - `capacity_check(planned, rooms)` — quick check before generate. Message for AC3: **"Laboratory hours needed: 34. Available: 30."** with field `rooms.lab`: "4 hours short".
  - `generate_schedule` — sort by difficulty (fewest fitting rooms, fewest qualified teachers, largest group), place in the lowest penalty cell, backtracking with a step cap of 50 000 and a 60 s time limit; locked meetings stay in place; when the limit is hit the best partial result and the unplaced meetings are returned.
  - `propose_repair` — repairs the selected conflicts (AC2): a whole-section group that is too large is split into two groups of 17 (labels `<section>1` and `<section>2`, so B1 and B2), the first keeps the original teacher and cell when they fit, the second goes to the qualified teacher with the most remaining hours in the first free cell. Other conflicts move to a valid cell. Locked meetings stop the repair. Changed meetings are compared by full fingerprint; above `max_changes` the repair is refused.
- `api/app/timetable.py` — routes under `/api/v1/timetables` plus `GET /api/v1/jobs/{id}`: terms, versions, view, generate, check, repairs (202 + `Idempotency-Key`), move (422 `HARD_RULE` with reason, 409 `MEETING_LOCKED`, `If-Match` → 409 `STALE_VERSION`), lock, options, submit (422 `HARD_CONFLICTS` or 200 "Version N submitted. 0 hard conflicts, M meetings changed"), approve (403 `SELF_APPROVAL`), publish (archives the old published version, outbox `timetable_published` with the affected sections and teachers only), compare, section ICS and PDF, teacher `/me` with ICS and PDF, section capacity check, and `process_enrollment_events` (`python -m app.timetable`).
- Web: `/timetable` studio CI-S4 and `/timetable/me` for the teacher; new nav links and dashboard cards.
- Seed: Lab 2, Section B capacity 34, 30 slots, course requirements, published version 3 and draft version 4 with one `ROOM_CAPACITY` conflict (34 students, 30 seats).

## Rules and how they work

- **Room fit.** A classroom requirement takes a classroom or seminar room; a lab takes a lab; a seminar takes a seminar. Seats must cover the students.
- **Section size.** Enrolled students, never below the section capacity (the planned intake). This keeps the PRD case (Section B has 34 students, largest lab 30 seats) without enrolling 34 test students first; a real enrollment past capacity raises the size.
- **Meetings from assignments.** Whole-section assignment (`group_label` equals the section name) gives the course requirement rows: theory in 1 h sessions, lab in 2 h blocks. An own-group assignment (for example A1) takes the lab requirement when the course has one, else theory; the group size is the section size divided by the number of group labels for that course and section. Open groups have no teacher and are not placed.
- **Generate.** If the draft has meetings, they are the plan (so a repaired split stays split); an empty draft derives the plan from the approved assignments. The capacity check runs on the plan before the solver (AC3). Locked meetings are fixed. The result replaces the unlocked meetings of the draft and saves a `timetable_job` row.
- **Repair.** Select conflicts by id; the API copies the draft into a new draft version (parent = source), applies the repair and returns 202 with `{status, new_version, hard_conflicts, changed_meetings, changes[{group, students, slot, room, teacher, load_after}]}` plus the full view. Replaying the same `Idempotency-Key` returns the stored result and makes no new version. Failure returns 422 `NOT_SOLVABLE` or `VALIDATION_ERROR` and stores the failed job.
- **Manual move.** Refused with 422 `HARD_RULE` when the move creates a new conflict for that meeting on a draft; the reason and fix are in `fields`. A two-hour meeting must start at period 1, 2, 4 or 5 (422 `SLOT_SPAN`). Published, submitted or approved versions cannot be edited (409 `INVALID_STATE`).
- **Lifecycle.** Only a draft is submitted; submit re-runs the checker and refuses with 422 `HARD_CONFLICTS` when conflicts exist. Only the registrar approves (`timetable.approve`) and publishes (`timetable.publish`). The submitter cannot approve their own version. Publishing archives the old published version, so one published version exists per term. Teachers read only status `published` (AC4), and `GET /timetables/me` answers "No published timetable yet." when none exists.
- **student_enrolled.** `process_enrollment_events()` reads pending `student_enrolled` outbox rows (the `student.section_id`), checks capacity for that section only, stores `SECTION_CAPACITY:<section>` on the published version, opens a draft copied from the published version when the term has none (or adds to the existing draft), and marks the event processed.
- **Permissions.** The role matrix is unchanged. The studio reads and acts with `timetable.read`, `timetable.edit`, `timetable.generate`, `timetable.submit`, `timetable.approve`, `timetable.publish`; the teacher page needs `timetable.read_own`. The registrar has approve and publish and no `timetable.read`, so read routes accept any of `timetable.read`, `timetable.approve` or `timetable.publish`.

## Why these choices

- **Meeting + meeting_slot.** The database checks clashes per occupied hour, so a 2 h block is checked in both hours by the unique rules themselves, not only by app code.
- **Repair returns a new draft** instead of changing the source: the previous version stays for compare, the audit trail is clear, and the coordinator can still fall back.
- **Idempotent repair** with a unique (organization, key) row: a retry from the browser makes one version, not two.
- **Pure engine** in one module: rules, penalty, solver and repair are tested without FastAPI or Postgres.
- **Lunch gap** between period 3 and 4 by the valid-start rule (periods 1, 2, 4, 5), so a 2 h lab never crosses lunch.

## Known limits

- Generate and repair run inside the request (synchronous) with a 60 s limit and a 50 000 step cap; there is no separate queue. The UI shows "Placing meetings: N of N" with a Stop button that ignores the reply.
- Enrollment capacity check is started by `python -m app.timetable` (or the tests); the API process does not run it on a timer yet.
- The soft rule does not model teacher preferences (weight 0).
- Moving a group meeting does not check the parallel group; only hard rules on its own section scope.

## How it was tested

- `python -m app.migrate` applied 0008 and 0009; `python -m app.seed` created 32 meetings in v3 (published) and v4 (draft) with loads Kulkarni 16 h, Arjun 14 h, Leela 4 h and one conflict: "Section B has 34 students. Lab 2 has 30 seats."
- `pytest tests/test_timetable.py`: **9 tests pass** — engine hard rules (all nine codes, AC1 message with 34 and 30), soft penalty and AC3 capacity check message; AC3 generate stops before the algorithm (422 `NOT_SOLVABLE`, "Laboratory hours needed: 34. Available: 30.", fields `rooms.lab`: "4 hours short", 0 meetings written); AC1/AC2 repair (202, 0 conflicts, B1/B2 of 17, 2 changed meetings, `Idempotency-Key` required and replayed, job endpoint, compare 2 added / 1 removed / 31 unchanged, teacher still sees v1, submit message, 403/409 role checks, publish archives, teacher sees v3 own meetings, ICS and PDF); self approval 403 and state 409; move, stale version, hard rule refusal with reason, span refusal, lock, generate keeps locked; hidden draft and "No published timetable yet."; `student_enrolled` flags only the section with 34 (not A) and opens one draft; database unique constraints, whole-section vs group trigger, one published per term, RLS, no DELETE for the app role, cross-tenant 404.
- `npx tsc --noEmit` and `npm run build` pass.
