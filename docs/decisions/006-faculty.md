# 006 — Faculty Intelligence (Checkpoint 6)

PRD refs: Section 3.4 (the timetable breaks), 6.7 (CI-M7), 9.5 (CI-S5 workload
board), 10.1 (Faculty navigation), 12.5 (limits and workload), 15.1, 17 (T-03
basics, T-11 limits).

## What we built

- `db/migrations/0007_faculty.sql`:
  - `teacher` gains `other_duties_hours` (0 to 20), `other_duties_note` and
    `unavailable` (jsonb array of `{day, from, to, reason_category}`).
  - `academic_term` — name, `starts_on`, `ends_on` (must be after the start),
    unique per organization.
  - `teacher_qualification` — one row per teacher and course, with who approved it
    and when. A removal sets `revoked_at` and `revoked_by`; the row stays.
  - `teaching_assignment` — one row per term, course and group label. Hours 1 to 20.
    `teacher_id` NULL means the group is open. Status `open`, `assigned` or
    `approved`. **Unique (term_id, course_id, group_label)** stops two main teachers
    for one group. A check keeps `open` and `teacher_id IS NULL` together.
  - `load_exception` — teacher, term, extra hours (1 to 20), reason, end date, status
    `pending`, `approved` or `rejected`, requester and decider.
  - RLS and SELECT/INSERT/UPDATE grants (no DELETE) on every new table.
- API module `api/app/faculty.py` under `/api/v1/faculty`:
  - `GET, POST /terms`.
  - `GET /terms/{id}/workload` — the CI-S5 board: load per teacher, open groups with
    qualified candidates, exceptions, courses and sections for the add form.
  - `GET /terms/{id}/proposal` — two options with the same structure.
  - `POST /terms/{id}/assignments` — add one open group to the HOD's department.
  - `POST /assignments/{id}/assign` — assign or replace a teacher in one transaction.
  - `POST /terms/{id}/allocation/approve` — check every group, mark them approved and
    write the `allocation_approved` outbox event.
  - `GET /assignments.csv?term_id=...&purpose=...` — allocation list by department.
  - `PATCH /teachers/{id}` — other duties and unavailable times (`If-Match`).
  - `POST /teachers/{id}/qualifications`, `POST /teachers/{id}/qualifications/{course_id}/revoke`.
  - `GET, POST /load-exceptions`, `POST /load-exceptions/{id}/decision`.
  - `GET /me` — the teacher's own page.
- Web screens: `/faculty` (workload board CI-S5: load bars with teaching and duties
  segments, red limit line, teacher cards with edit, exception, qualification panels,
  open groups with candidate rows, two proposals side by side, exceptions, add group,
  CSV export) and `/faculty/me` (teacher: own load bar, teaching, qualifications,
  unavailable times, exceptions). New nav links and dashboard cards.
- Seed: term January 2027, teachers Arjun Rao (T004, 14 h) and Leela D'Souza
  (T005, 4 h + 6 h duties), courses BCA-104 Databases (4 h) and BCA-105 Cloud Basics
  (3 h), qualifications, assignments (Kulkarni 16 h, Arjun 14 h, Leela 4 h), open
  groups BCA-104 B1 and B2 (2 h each), Kulkarni unavailable Friday 14:00 to 18:00
  (training). Meera Iyer now records Computer Applications as her department.

## Rules and how they work

- **Department scope.** The HOD sees the department of the teacher record linked to
  their user. A linked teacher with no department or no linked record gets 403
  `NO_DEPARTMENT`. A group added by the HOD goes into that department. Another
  department's or another organization's records return 404.
- **Total load and remaining hours.** Total load = teaching hours in the term +
  other duties. Allowed hours = weekly limit + extra hours from the latest approved
  exception whose end date is today or later. Remaining = allowed − total. Each
  teacher row shows teaching, duties, total, remaining and limit.
- **Weekly limit (AC1).** Assigning a group that would pass the allowed hours returns
  422 `LOAD_LIMIT` with `teacher`, `current_hours`, `requested_hours`,
  `new_total_hours`, `limit_hours`, `weekly_limit_hours` and `exception_extra_hours`
  in `fields`. The message is "X would have N hours. The limit is M." With Dr.
  Kulkarni at 16 h, limit 18, and a 4 h group: **20 and 18**. If a pending exception
  exists, the message adds " A load exception is waiting for approval."
- **Qualification (AC2).** A teacher without an approved (unrevoked) qualification
  for the course gets 422 `NOT_QUALIFIED` with `teacher` and `course` in `fields`.
  Leela D'Souza is qualified for BCA-103 only, so assigning her to BCA-104 Databases
  returns `NOT_QUALIFIED`.
- **Exception end date (AC3).** An exception must end today or later
  (`VALIDATION_ERROR` otherwise). The HOD approves or rejects a pending request; an
  approval on a passed end date returns 422 `END_DATE_PASSED`; a second decision gets
  409 `ALREADY_DECIDED`. On the board, hours come only from an approved exception
  with `ends_on >= today`. When the date passes, the assignment is listed again as
  above the limit: `above_limit` is true, `over_by_hours` shows the gap, and approving
  the allocation returns 422 `LOAD_LIMIT` with fields like "Dr. Neha Kulkarni (T001)":
  "20 hours, limit 18".
- **Proposal rule (pure function `propose_allocations`).** For each open group sorted
  by course and label, pick the qualified teacher with the largest remaining hours.
  If equal: the teacher who already teaches this course and section first, then
  someone who teaches this section, then name. The case study gives both B1 and B2
  to Arjun Rao (14 → 16 → 18). The page shows a second option, "Share first": the
  qualified teacher with the smallest remaining hours that still fits, which gives
  B1 to Dr. Kulkarni (18) and B2 to Arjun Rao (16). The HOD can assign one line from
  either option. The suggestion is only shown; the server checks each assign call
  again.
- **Nobody qualified.** An open group with no qualified teacher is shown with
  "Nobody is qualified for Cloud Basics." and three options: invite a guest teacher,
  plan training for a teacher, move the course to another term. A proposal line for
  that group carries the same message and options.
- **Approve allocation.** Every group must have a teacher (422 `OPEN_GROUPS` with
  "no teacher" per group) and every teacher must be within the allowed hours
  (422 `LOAD_LIMIT`). A second approval gets 409 `ALREADY_APPROVED`. On success the
  department's assignments become `approved`, the term is marked approved and the
  outbox gets `allocation_approved` (entity `academic_term`, payload: term,
  department, assignments). After approval the term refuses assign, add group and
  approve with 409 `ALLOCATION_APPROVED`.
- **Unavailability.** At most 12 slots. Each entry has exactly day (Monday to
  Sunday), from, to (HH:MM, end after start) and reason category (`official_duty`,
  `examination_duty`, `training`, `medical`, `family`, `other`). Extra keys such as
  a note are refused with "category only. Do not add details." so medical details
  never enter the system.
- **Qualifications.** The HOD adds a course for a teacher (201; adding an existing
  active one gets 409; a revoked one is reactivated). Revoke is a soft remove
  (409 `ALREADY_REVOKED` if already revoked).
- **Teacher page.** `GET /faculty/me` returns the linked teacher's own data only:
  no other teachers, no department ranking. With no term yet it returns the teacher
  and an empty term list. A user with no linked teacher record gets 404; a role
  without `workload.read_own` gets 403.
- **Export.** `GET /assignments.csv?term_id=...` gives the department allocation list
  (course, section, group, hours, teacher, status, load after, limit) and writes an
  audit row with the purpose (`purpose` defaults to "Allocation list export").
- **Permissions.** Existing matrix unchanged: HOD has `faculty.read` and
  `faculty.assign`; Teacher has `workload.read_own` and `timetable.read_own` only.
  The workload board and every write need the HOD role.
- **No ranking, no feedback.** The board shows hours only. There is no score, no
  ranking of teachers and no student feedback anywhere in the schema, API or screens.

## Why these choices

- **Load per term**, not per teacher lifetime: assignments belong to a term, so the
  same teacher can have 16 h in January and 8 h in May without one term hiding the
  other. Other duties are not tied to a term and apply to every term.
- **Allowed hours derived from the active exception** rather than stored: when the
  end date passes, the limit goes back on its own with no scheduled job, and the
  assignment is listed as above the limit again (AC3).
- **Unique (term, course, group) in the database** as the PRD says, so two requests
  cannot both take the same group. A different teacher for the same group is a
  replace action on the same row, with the audit row recording the old teacher.
- **Proposal as a pure function** on plain lists, so the rule is tested without the
  database and the page can show two options from the same inputs.
- **Qualifications keep revoked rows** so the audit trail shows who approved and who
  removed a course; only unrevoked rows count for `NOT_QUALIFIED`.
- **Reason category only** for unavailability, with an exact-keys check, to keep
  medical details out of the system (PRD 6.7 G).
- **Approve allocation is a simple transaction** with the outbox event in the same
  block; the timetable module (Checkpoint 7) can read the approved rows later.

## What else was considered

- A ranking or score of teachers: rejected. The PRD says this page shows load, not
  performance.
- Blocking an assignment as soon as it passes the limit: rejected. The PRD says "Any
  value above the limit is blocked, **or needs an exception** with a reason and an
  end date." The API refuses a plain assignment with 422 `LOAD_LIMIT`, and the HOD
  can request an exception and assign after it is approved.
- Scheduling a job to expire exceptions: not needed. The board compares `ends_on`
  with today's date on each read.
- A separate HOD approver for exceptions: the PRD gives the HOD both "assign
  teachers" and "approve load exceptions" (Section 4). One person holds both here.
- Automatic weight for laboratory hours: the PRD says limits and the hour value come
  from the institution's policy; every group carries its own hours (1 to 20).

## How it was tested

- `python -m app.migrate` applied `0007_faculty.sql`; `python -m app.seed` added the
  term and 22 faculty rows.
- `pytest`: **92 tests pass** (80 before + 12 new in `api/tests/test_faculty.py`):
  pure proposal rule (case study both options, tie to the same section, skipping a
  teacher who does not fit, gaps with `NOT_QUALIFIED` and `LOAD_LIMIT`); seeded board
  totals and remaining hours; 422 `LOAD_LIMIT` with 20 and 18 for Kulkarni and a
  4 h group, pending exception note, replacing a teacher and the summary after;
  422 `NOT_QUALIFIED` for Leela on Databases, `OUT_OF_DEPARTMENT`, Cloud Basics gap
  with three options and no candidates; exception lifecycle (past end date refused,
  approve gives extra hours, AC3 expiry lists the assignment as above the limit,
  approve allocation then blocks with "20 hours, limit 18", approve then reject
  conflicts, active exception lets it pass); qualifications add, duplicate and
  revoke; PATCH other duties and unavailability with stale version, category-only
  check, bad day, bad time and bad category; approve allocation writes the outbox
  event and blocks later changes, second term over-limit check; CSV export and audit
  row; teacher `/me` own data only, HOD 403, no linked record 404; tenant isolation
  404, no DELETE grants; term and group validation with unique constraint.
- Live check on the seeded database: signed in as Meera Iyer; board showed January
  2027 for Computer Applications with Kulkarni 16 h (remaining 2), Arjun 14 h
  (remaining 4), Leela 4 + 6 = 10 h, open groups BCA-104 B1 and B2 with both
  qualified candidates (Arjun after 16, Kulkarni after 18) and the two options: rule
  gives both to Arjun (16 and 18), share first gives B1 to Kulkarni (18) and B2 to
  Arjun (16). Signed in as Neha Kulkarni: `/faculty/me` showed 16 h teaching,
  0 duties, 16 of 18 h, 2 h remaining, 4 assignments, 3 qualifications and the
  Friday training slot. The teacher could not open `/faculty` (HOD message).
- Browser check: `/faculty` as Meera showed the load bars with the limit line, open
  groups, candidates and both proposal columns; selecting a group highlighted
  qualified teachers; no sideways scroll at 390 px. `/faculty/me` as Neha showed
  the load bar and cards; no sideways scroll at 390 px.
- `npx tsc --noEmit` and `npm run build` pass (18 pages, including `/faculty` and
  `/faculty/me`).

## Not done yet

- Teachers cannot report an error on `/faculty/me` yet; the page tells them to speak
  to the Head of Department (PRD 6.7 F step 5).
- A teacher shared by two departments (PRD 6.7 I) is not modelled: a teacher belongs
  to one department and the board shows the full load for that department only.
- The registrar summary and the timetable coordinator's use of the limits are not
  built yet; Checkpoint 7 (TimeTable) can read the approved allocation rows.
- Terms are created by the API or seed only; there is no admin screen for terms.
- Qualification approval is direct add/revoke by the HOD; there is no separate
  training request workflow. Exceptions are requested and approved by the same HOD
  login.
- Hours are plain weekly hours; the institution's policy value for a laboratory hour
  (for example 1.5) is not a setting yet.
