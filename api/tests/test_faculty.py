"""Checkpoint 6 tests: Faculty Intelligence (CI-M7, CI-S5).

Covers: proposal rule as a pure function (largest remaining, tie to the same
section) and both options shown (rule result gives both groups to Arjun Rao
14 -> 16 -> 18; share first gives B1 to Dr. Kulkarni and B2 to Arjun Rao),
load = teaching + other duties, remaining hours, 422 LOAD_LIMIT with 20 and 18
(AC1), 422 NOT_QUALIFIED for Leela on Databases (AC2), load exception request,
approval, end date check and expiry so the teacher is listed above the limit
again (AC3), qualifications approved and revoked by the head, other duties and
unavailability (category only), no teacher ranking or student feedback,
approve allocation writes allocation_approved, assignment CSV export logged
with purpose, teacher sees own page only, own department only, office
permissions, RLS and no DELETE.
"""

from datetime import date, timedelta

import psycopg
import pytest

from app.db import app_connection
from app.faculty import GAP_OPTIONS, propose_allocations

from .conftest import TEST_PASSWORD, owner_conn

TODAY = date.today()
DEPARTMENT = "Computer Applications"


def _login(client, email: str, password: str = TEST_PASSWORD) -> None:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text


def _as(client, org, role: str, key: str = "a") -> None:
    client.post("/api/v1/auth/logout")
    _login(client, org[key]["users"][role]["email"])


def _as_email(client, email: str) -> None:
    client.post("/api/v1/auth/logout")
    _login(client, email)


def _bootstrap_faculty(org, key: str = "a") -> dict:
    """PRD 6.7 case study: Kulkarni 16 h, Arjun Rao 14 h, Leela 10 h (4 + 6 duties)."""
    org_id = org[key]["id"]
    hod_id = org[key]["users"]["head_of_department"]["id"]
    teacher_user_id = org[key]["users"]["teacher"]["id"]
    with owner_conn() as conn:
        programme = conn.execute(
            "INSERT INTO programme (organization_id, code, name, level, duration_years) "
            "VALUES (%s, 'BCA', 'Bachelor of Computer Applications', 'Undergraduate', 3) RETURNING id",
            (org_id,),
        ).fetchone()
        intake = conn.execute(
            "INSERT INTO intake (organization_id, programme_id, name, academic_year, starts_on, ends_on, capacity) "
            "VALUES (%s, %s, '2026-27 Odd Semester', '2026-27', '2026-07-01', '2026-12-20', 60) RETURNING id",
            (org_id, programme["id"]),
        ).fetchone()
        sections = {}
        for name in ("A", "B"):
            sections[name] = conn.execute(
                "INSERT INTO section (organization_id, intake_id, name, capacity) VALUES (%s, %s, %s, 30) RETURNING id",
                (org_id, intake["id"], name),
            ).fetchone()["id"]
        term = conn.execute(
            "INSERT INTO academic_term (organization_id, name, starts_on, ends_on) "
            "VALUES (%s, 'January 2027', %s, %s) RETURNING id",
            (org_id, TODAY - timedelta(days=10), TODAY + timedelta(days=120)),
        ).fetchone()
        course_specs = [
            ("BCA-101", "Programming in C", 4),
            ("BCA-102", "Mathematics for Computing", 3),
            ("BCA-103", "Communication Skills", 2),
            ("BCA-104", "Databases", 4),
            ("BCA-105", "Cloud Basics", 3),
        ]
        courses = {}
        for code, name, weekly in course_specs:
            courses[code] = conn.execute(
                "INSERT INTO course (organization_id, programme_id, code, name, semester, weekly_hours) "
                "VALUES (%s, %s, %s, %s, 1, %s) RETURNING id",
                (org_id, programme["id"], code, name, weekly),
            ).fetchone()["id"]

        def add_teacher(code, name, department, limit=18, user_id=None, duties=0, note=None):
            return conn.execute(
                "INSERT INTO teacher (organization_id, employee_code, full_name, department, weekly_limit_hours, "
                "user_id, other_duties_hours, other_duties_note) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (org_id, code, name, department, limit, user_id, duties, note),
            ).fetchone()["id"]

        neha = add_teacher("T001", "Dr. Neha Kulkarni", DEPARTMENT, user_id=teacher_user_id)
        meera = add_teacher("T002", "Dr. Meera Iyer", DEPARTMENT, user_id=hod_id)
        arjun = add_teacher("T004", "Arjun Rao", DEPARTMENT)
        leela = add_teacher("T005", "Leela D'Souza", DEPARTMENT, duties=6, note="Examination cell")
        ravi = add_teacher("T009", "Ravi Menon", "Management Studies")

        for teacher_id, codes in (
            (neha, ["BCA-101", "BCA-102", "BCA-104"]),
            (arjun, ["BCA-101", "BCA-102", "BCA-104"]),
            (leela, ["BCA-103"]),
        ):
            for code in codes:
                conn.execute(
                    "INSERT INTO teacher_qualification (organization_id, teacher_id, course_id, approved_by, approved_at) "
                    "VALUES (%s, %s, %s, %s, now())",
                    (org_id, teacher_id, courses[code], hod_id),
                )

        def add_assignment(teacher_id, course_code, section_name, label, hours, status="assigned"):
            return conn.execute(
                "INSERT INTO teaching_assignment "
                "(organization_id, term_id, department, course_id, section_id, group_label, hours, teacher_id, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (
                    org_id, term["id"], DEPARTMENT, courses[course_code], sections[section_name],
                    label, hours, teacher_id, status,
                ),
            ).fetchone()["id"]

        for code, section_name, label, hours in (
            ("BCA-101", "A", "A", 4),
            ("BCA-101", "B", "B", 4),
            ("BCA-104", "A", "A", 4),
            ("BCA-104", "B", "B", 4),
        ):
            add_assignment(neha, code, section_name, label, hours)
        for code, section_name, label, hours in (
            ("BCA-101", "A", "A1", 2),
            ("BCA-101", "A", "A2", 2),
            ("BCA-101", "B", "B1", 2),
            ("BCA-101", "B", "B2", 2),
            ("BCA-102", "A", "A", 3),
            ("BCA-102", "B", "B", 3),
        ):
            add_assignment(arjun, code, section_name, label, hours)
        add_assignment(leela, "BCA-103", "A", "A", 2)
        add_assignment(leela, "BCA-103", "B", "B", 2)
        b1 = add_assignment(None, "BCA-104", "B", "B1", 2, status="open")
        b2 = add_assignment(None, "BCA-104", "B", "B2", 2, status="open")

    return {
        "org_id": org_id,
        "term_id": str(term["id"]),
        "sections": {name: str(value) for name, value in sections.items()},
        "courses": {code: str(value) for code, value in courses.items()},
        "teachers": {
            "neha": str(neha),
            "meera": str(meera),
            "arjun": str(arjun),
            "leela": str(leela),
            "ravi": str(ravi),
        },
        "open": {"B1": str(b1), "B2": str(b2)},
    }


def _board(client, ids: dict) -> dict:
    r = client.get(f"/api/v1/faculty/terms/{ids['term_id']}/workload")
    assert r.status_code == 200, r.text
    return r.json()


def _teacher(board: dict, teacher_id: str) -> dict:
    return next(t for t in board["teachers"] if t["teacher_id"] == teacher_id)


def _add_group(client, ids: dict, course_code: str, label: str, hours: int | None, section: str | None = "B"):
    body: dict = {"course_id": ids["courses"][course_code], "group_label": label}
    if hours is not None:
        body["hours"] = hours
    if section is not None:
        body["section_id"] = ids["sections"][section]
    return client.post(f"/api/v1/faculty/terms/{ids['term_id']}/assignments", json=body)


def _assign(client, assignment_id: str, teacher_id: str):
    return client.post(f"/api/v1/faculty/assignments/{assignment_id}/assign", json={"teacher_id": teacher_id})


def _new_exception(client, ids: dict, teacher_id: str, extra: int, ends_on: date, reason: str = "Temporary cover"):
    return client.post(
        "/api/v1/faculty/load-exceptions",
        json={
            "teacher_id": teacher_id,
            "term_id": ids["term_id"],
            "extra_hours": extra,
            "reason": reason,
            "ends_on": ends_on.isoformat(),
        },
    )


# ---------- proposal rule (pure function) ----------


def test_proposal_rule_and_both_options() -> None:
    # PRD 6.7 D: B1 and B2 are 2 h each. Kulkarni 16 h (limit 18), Arjun Rao 14 h, Leela 10 h not qualified.
    teachers = [
        {
            "teacher_id": "neha", "name": "Dr. Neha Kulkarni", "weekly_limit_hours": 18,
            "teaching_hours": 16, "other_duties_hours": 0, "extra_hours": 0,
            "qualified_course_ids": ["db"], "taught_course_sections": [("prog", "B")],
            "taught_sections": ["B"],
        },
        {
            "teacher_id": "arjun", "name": "Arjun Rao", "weekly_limit_hours": 18,
            "teaching_hours": 14, "other_duties_hours": 0, "extra_hours": 0,
            "qualified_course_ids": ["db"], "taught_course_sections": [("c", "B")],
            "taught_sections": ["B"],
        },
        {
            "teacher_id": "leela", "name": "Leela D'Souza", "weekly_limit_hours": 18,
            "teaching_hours": 4, "other_duties_hours": 6, "extra_hours": 0,
            "qualified_course_ids": ["comm"], "taught_course_sections": [],
            "taught_sections": [],
        },
    ]
    groups = [
        {"assignment_id": "g1", "course_id": "db", "course_name": "Databases", "section_id": "B", "group_label": "B1", "hours": 2},
        {"assignment_id": "g2", "course_id": "db", "course_name": "Databases", "section_id": "B", "group_label": "B2", "hours": 2},
    ]
    rule, share = propose_allocations(groups, teachers)
    assert rule["key"] == "rule" and share["key"] == "share"
    # Rule: largest remaining first. Arjun Rao takes both groups (14 -> 16 -> 18).
    assert [(l["group_label"], l["teacher_name"], l["total_after_hours"]) for l in rule["lines"]] == [
        ("B1", "Arjun Rao", 16),
        ("B2", "Arjun Rao", 18),
    ]
    # Share first: B1 to Dr. Kulkarni (18), B2 to Arjun Rao (16). The page shows both options.
    assert [(l["group_label"], l["teacher_name"], l["total_after_hours"]) for l in share["lines"]] == [
        ("B1", "Dr. Neha Kulkarni", 18),
        ("B2", "Arjun Rao", 16),
    ]
    assert rule["unassigned"] == [] and share["unassigned"] == []

    # Tie to the same section: two teachers with the same remaining hours; the one who
    # already teaches this section gets the group.
    tie_teachers = [
        {
            "teacher_id": "a", "name": "A Teacher", "weekly_limit_hours": 18, "teaching_hours": 14,
            "other_duties_hours": 0, "extra_hours": 0, "qualified_course_ids": ["db"],
            "taught_course_sections": [], "taught_sections": [],
        },
        {
            "teacher_id": "z", "name": "Z Teacher", "weekly_limit_hours": 18, "teaching_hours": 14,
            "other_duties_hours": 0, "extra_hours": 0, "qualified_course_ids": ["db"],
            "taught_course_sections": [("db", "B")], "taught_sections": ["B"],
        },
    ]
    only = [groups[0]]
    assert propose_allocations(only, tie_teachers)[0]["lines"][0]["teacher_id"] == "z"

    # Nobody qualified: show the gap and the three options.
    cloud = [
        {"assignment_id": "g3", "course_id": "cloud", "course_name": "Cloud Basics", "section_id": "B", "group_label": "B", "hours": 3}
    ]
    result = propose_allocations(cloud, teachers)
    for option in result:
        assert option["lines"] == []
        gap = option["unassigned"][0]
        assert gap["reason"] == "NOT_QUALIFIED"
        assert gap["message"] == "Nobody is qualified for Cloud Basics."
        assert gap["gap_options"] == GAP_OPTIONS
    assert "Invite a guest teacher" in GAP_OPTIONS


# ---------- board, assignment and validation ----------


def test_board_load_and_open_groups(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")
    board = _board(client, ids)
    assert board["department"] == DEPARTMENT
    assert board["term"]["name"] == "January 2027"
    names = {t["full_name"] for t in board["teachers"]}
    assert names == {"Dr. Neha Kulkarni", "Dr. Meera Iyer", "Arjun Rao", "Leela D'Souza"}
    assert "Ravi Menon" not in names  # other department is not shown

    neha = _teacher(board, ids["teachers"]["neha"])
    assert neha["teaching_hours"] == 16 and neha["other_duties_hours"] == 0
    assert neha["total_hours"] == 16 and neha["remaining_hours"] == 2 and neha["allowed_hours"] == 18
    assert neha["above_limit"] is False
    arjun = _teacher(board, ids["teachers"]["arjun"])
    assert arjun["total_hours"] == 14 and arjun["remaining_hours"] == 4
    leela = _teacher(board, ids["teachers"]["leela"])
    assert leela["teaching_hours"] == 4 and leela["other_duties_hours"] == 6
    assert leela["total_hours"] == 10 and leela["remaining_hours"] == 8
    meera = _teacher(board, ids["teachers"]["meera"])
    assert meera["total_hours"] == 0 and meera["remaining_hours"] == 18
    # Load, not performance: no ranking or student feedback fields.
    text = str(board).lower()
    assert "feedback" not in text and "ranking" not in text and "score" not in text

    assert board["open_group_count"] == 2
    assert board["allocation_approved"] is False
    first = board["open_groups"][0]
    assert first["group_label"] == "B1" and first["course_name"] == "Databases" and first["hours"] == 2
    assert [c["full_name"] for c in first["candidates"]] == ["Arjun Rao", "Dr. Neha Kulkarni"]
    assert first["candidates"][0]["total_after_hours"] == 16 and first["candidates"][0]["fits"] is True
    assert first["candidates"][1]["total_after_hours"] == 18
    assert first["nobody_qualified"] is False
    # Leela is not qualified for Databases, so she is not a candidate (AC2).
    assert "Leela D'Souza" not in [c["full_name"] for c in first["candidates"]]

    # No teacher ranking or student feedback anywhere in the schema or routes.
    assert "student_feedback" not in text and "teacher_rank" not in text

    # The proposal endpoint shows both options.
    proposal = client.get(f"/api/v1/faculty/terms/{ids['term_id']}/proposal")
    assert proposal.status_code == 200, proposal.text
    body = proposal.json()
    assert body["open_group_count"] == 2
    assert [o["key"] for o in body["options"]] == ["rule", "share"]
    rule_lines = [(l["group_label"], l["teacher_name"]) for l in body["options"][0]["lines"]]
    assert rule_lines == [("B1", "Arjun Rao"), ("B2", "Arjun Rao")]
    share_lines = [(l["group_label"], l["teacher_name"]) for l in body["options"][1]["lines"]]
    assert share_lines == [("B1", "Dr. Neha Kulkarni"), ("B2", "Arjun Rao")]


def test_assign_success_load_limit_and_replace(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")

    # Success state (PRD 9.5): "Arjun Rao assigned to B2. New total 16 hours".
    ok = _assign(client, ids["open"]["B1"], ids["teachers"]["arjun"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["message"] == "Arjun Rao assigned to B1. New total 16 hours"
    assert ok.json()["teacher"]["total_hours"] == 16 and ok.json()["teacher"]["remaining_hours"] == 2
    ok2 = _assign(client, ids["open"]["B2"], ids["teachers"]["arjun"])
    assert ok2.status_code == 200, ok2.text
    assert ok2.json()["message"] == "Arjun Rao assigned to B2. New total 18 hours"
    assert ok2.json()["teacher"]["total_hours"] == 18

    # AC1: Dr. Kulkarni has 16 hours and limit 18. Four more hours -> 422 LOAD_LIMIT with 20 and 18.
    added = _add_group(client, ids, "BCA-104", "LAB4", 4)
    assert added.status_code == 201, added.text
    group_id = added.json()["assignment"]["id"]
    assert added.json()["message"] == "Added group LAB4 for Databases (4 h)."
    heavy = _assign(client, group_id, ids["teachers"]["neha"])
    assert heavy.status_code == 422, heavy.text
    error = heavy.json()["error"]
    assert error["code"] == "LOAD_LIMIT"
    assert "20" in error["message"] and "18" in error["message"]
    assert error["fields"]["new_total_hours"] == "20"
    assert error["fields"]["limit_hours"] == "18"
    assert error["fields"]["current_hours"] == "16"
    assert error["fields"]["requested_hours"] == "4"

    # Assigning the same group to another teacher replaces the first one (one main teacher per group).
    swap = _assign(client, ids["open"]["B1"], ids["teachers"]["neha"])
    assert swap.status_code == 200, swap.text
    assert swap.json()["message"] == "Dr. Neha Kulkarni assigned to B1. New total 18 hours"
    board = _board(client, ids)
    assert _teacher(board, ids["teachers"]["arjun"])["total_hours"] == 16  # B2 only now
    assert _teacher(board, ids["teachers"]["neha"])["total_hours"] == 18

    # Unknown or invalid teacher ids.
    bad = _assign(client, group_id, "not-a-uuid")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    missing = _assign(client, group_id, "00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "VALIDATION_ERROR"

    # Audit rows for the assignments.
    with owner_conn() as conn:
        rows = conn.execute(
            "SELECT action, actor_role FROM audit_event WHERE organization_id = %s "
            "AND action = 'faculty.assignment.assigned'",
            (ids["org_id"],),
        ).fetchall()
    assert len(rows) == 3 and all(r["actor_role"] == "head_of_department" for r in rows)


def test_not_qualified_and_out_of_department(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")
    # AC2: Leela is not qualified for Databases.
    r = _assign(client, ids["open"]["B1"], ids["teachers"]["leela"])
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "NOT_QUALIFIED"
    assert error["message"] == "Leela D'Souza is not qualified for Databases."
    assert error["fields"] == {"teacher": "Leela D'Souza", "course": "Databases"}
    # Dr. Meera Iyer has no qualification for Databases either.
    r = _assign(client, ids["open"]["B1"], ids["teachers"]["meera"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "NOT_QUALIFIED"

    # A teacher of another department cannot be assigned (own department only).
    r = _assign(client, ids["open"]["B1"], ids["teachers"]["ravi"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "OUT_OF_DEPARTMENT"

    # Nobody is qualified for Cloud Basics: error state on the screen.
    added = _add_group(client, ids, "BCA-105", "B", None)
    assert added.status_code == 201, added.text
    assert added.json()["assignment"]["hours"] == 3  # default from the course
    board = _board(client, ids)
    cloud = next(g for g in board["open_groups"] if g["course_code"] == "BCA-105")
    assert cloud["nobody_qualified"] is True
    assert cloud["message"] == "Nobody is qualified for Cloud Basics."
    assert cloud["gap_options"] == GAP_OPTIONS
    r = _assign(client, cloud["assignment_id"], ids["teachers"]["neha"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "NOT_QUALIFIED"


# ---------- load exceptions (AC3) ----------


def test_exception_request_approval_and_expiry(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")
    added = _add_group(client, ids, "BCA-104", "LAB4", 4)
    group_id = added.json()["assignment"]["id"]

    # End date check: a date in the past is refused.
    past = _new_exception(client, ids, ids["teachers"]["neha"], 2, TODAY - timedelta(days=1))
    assert past.status_code == 422, past.text
    assert past.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "ends_on" in past.json()["error"]["fields"]
    # Extra hours and reason are validated.
    bad_extra = _new_exception(client, ids, ids["teachers"]["neha"], 0, TODAY + timedelta(days=10))
    assert bad_extra.status_code == 422 and "extra_hours" in bad_extra.json()["error"]["fields"]
    bad_reason = _new_exception(client, ids, ids["teachers"]["neha"], 2, TODAY + timedelta(days=10), reason="x")
    assert bad_reason.status_code == 422 and "reason" in bad_reason.json()["error"]["fields"]
    # A teacher of another department cannot get an exception from this head.
    other = _new_exception(client, ids, ids["teachers"]["ravi"], 2, TODAY + timedelta(days=10))
    assert other.status_code == 404

    # Request an exception: pending does not count yet.
    end = TODAY + timedelta(days=10)
    created = _new_exception(client, ids, ids["teachers"]["neha"], 2, end, "Two laboratory groups until a new teacher joins")
    assert created.status_code == 201, created.text
    exception = created.json()["item"]
    assert exception["status"] == "pending" and exception["extra_hours"] == 2
    assert exception["ends_on"] == end.isoformat()
    blocked = _assign(client, group_id, ids["teachers"]["neha"])
    assert blocked.status_code == 422 and blocked.json()["error"]["code"] == "LOAD_LIMIT"
    assert "waiting for approval" in blocked.json()["error"]["message"]
    assert blocked.json()["error"]["fields"]["pending_exception_id"] == exception["id"]

    # The head approves the exception; now 16 + 4 = 20 fits inside 18 + 2.
    decided = client.post(
        f"/api/v1/faculty/load-exceptions/{exception['id']}/decision",
        json={"decision": "approve", "note": "Agreed for this month"},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["item"]["status"] == "approved"
    assert decided.json()["item"]["decided_at"] is not None
    assert "approved" in decided.json()["message"]
    assigned = _assign(client, group_id, ids["teachers"]["neha"])
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["teacher"]["total_hours"] == 20
    assert assigned.json()["teacher"]["allowed_hours"] == 20
    assert assigned.json()["message"] == (
        f"Dr. Neha Kulkarni assigned to LAB4. New total 20 hours (exception until {end.isoformat()})"
    )
    board = _board(client, ids)
    neha = _teacher(board, ids["teachers"]["neha"])
    assert neha["total_hours"] == 20 and neha["remaining_hours"] == 0 and neha["above_limit"] is False
    assert neha["active_exception"]["ends_on"] == end.isoformat()
    assert len(board["exceptions"]) == 1 and board["exceptions"][0]["status"] == "approved"

    # A decided exception cannot be decided again.
    again = client.post(
        f"/api/v1/faculty/load-exceptions/{exception['id']}/decision", json={"decision": "reject"}
    )
    assert again.status_code == 409 and again.json()["error"]["code"] == "ALREADY_DECIDED"

    # AC3: the end date passes. The exception no longer counts and the assignment is
    # listed again as above the limit.
    with owner_conn() as conn:
        conn.execute(
            "UPDATE load_exception SET ends_on = %s WHERE id = %s",
            (TODAY - timedelta(days=1), exception["id"]),
        )
    board = _board(client, ids)
    neha = _teacher(board, ids["teachers"]["neha"])
    assert neha["total_hours"] == 20 and neha["allowed_hours"] == 18
    assert neha["above_limit"] is True and neha["over_by_hours"] == 2 and neha["remaining_hours"] == -2
    assert neha["active_exception"] is None
    assert any(a["assignment_id"] == group_id for a in neha["assignments"])

    # A pending exception whose end date passes cannot be approved.
    end2 = TODAY + timedelta(days=3)
    second = _new_exception(client, ids, ids["teachers"]["neha"], 2, end2)
    assert second.status_code == 201
    second_id = second.json()["item"]["id"]
    with owner_conn() as conn:
        conn.execute("UPDATE load_exception SET ends_on = %s WHERE id = %s", (TODAY - timedelta(days=2), second_id))
    late = client.post(f"/api/v1/faculty/load-exceptions/{second_id}/decision", json={"decision": "approve"})
    assert late.status_code == 422 and late.json()["error"]["code"] == "END_DATE_PASSED"

    # A rejected exception does not allow extra hours.
    third = _new_exception(client, ids, ids["teachers"]["neha"], 4, TODAY + timedelta(days=20))
    assert third.status_code == 201
    third_id = third.json()["item"]["id"]
    rejected = client.post(
        f"/api/v1/faculty/load-exceptions/{third_id}/decision", json={"decision": "reject"}
    )
    assert rejected.status_code == 200 and rejected.json()["item"]["status"] == "rejected"
    board = _board(client, ids)
    assert _teacher(board, ids["teachers"]["neha"])["above_limit"] is True

    # The list filters by status.
    listed = client.get(f"/api/v1/faculty/load-exceptions?term_id={ids['term_id']}&status=approved")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [exception["id"]]
    bad = client.get("/api/v1/faculty/load-exceptions?status=bogus")
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "INVALID_FILTER"


# ---------- qualifications, other duties, unavailability ----------


def test_qualification_approve_and_revoke(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")

    # Revoke Arjun Rao's Databases qualification: he can no longer be assigned.
    revoke = client.post(
        f"/api/v1/faculty/teachers/{ids['teachers']['arjun']}/qualifications/{ids['courses']['BCA-104']}/revoke"
    )
    assert revoke.status_code == 200, revoke.text
    assert "can no longer be assigned BCA-104" in revoke.json()["message"]
    blocked = _assign(client, ids["open"]["B1"], ids["teachers"]["arjun"])
    assert blocked.status_code == 422 and blocked.json()["error"]["code"] == "NOT_QUALIFIED"
    twice = client.post(
        f"/api/v1/faculty/teachers/{ids['teachers']['arjun']}/qualifications/{ids['courses']['BCA-104']}/revoke"
    )
    assert twice.status_code == 409 and twice.json()["error"]["code"] == "ALREADY_REVOKED"

    # The head approves it again (the same row is reactivated).
    add = client.post(
        f"/api/v1/faculty/teachers/{ids['teachers']['arjun']}/qualifications",
        json={"course_id": ids["courses"]["BCA-104"]},
    )
    assert add.status_code == 201, add.text
    assert add.json()["message"] == "Arjun Rao is qualified for Databases."
    duplicate = client.post(
        f"/api/v1/faculty/teachers/{ids['teachers']['arjun']}/qualifications",
        json={"course_id": ids["courses"]["BCA-104"]},
    )
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "DUPLICATE"
    ok = _assign(client, ids["open"]["B1"], ids["teachers"]["arjun"])
    assert ok.status_code == 200, ok.text

    # A new qualification lets a teacher take a new course.
    cloud = client.post(
        f"/api/v1/faculty/teachers/{ids['teachers']['leela']}/qualifications",
        json={"course_id": ids["courses"]["BCA-105"]},
    )
    assert cloud.status_code == 201
    added = _add_group(client, ids, "BCA-105", "B", 3)
    assert added.status_code == 201
    assign_cloud = _assign(client, added.json()["assignment"]["id"], ids["teachers"]["leela"])
    assert assign_cloud.status_code == 200, assign_cloud.text
    assert "New total 13 hours" in assign_cloud.json()["message"]  # 4 + 6 + 3

    # Validation and department scope.
    bad_course = client.post(
        f"/api/v1/faculty/teachers/{ids['teachers']['leela']}/qualifications",
        json={"course_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert bad_course.status_code == 422 and "course_id" in bad_course.json()["error"]["fields"]
    other = client.post(
        f"/api/v1/faculty/teachers/{ids['teachers']['ravi']}/qualifications",
        json={"course_id": ids["courses"]["BCA-104"]},
    )
    assert other.status_code == 404 and other.json()["error"]["code"] == "NOT_FOUND"
    other_revoke = client.post(
        f"/api/v1/faculty/teachers/{ids['teachers']['ravi']}/qualifications/{ids['courses']['BCA-104']}/revoke"
    )
    assert other_revoke.status_code == 404


def test_teacher_other_duties_and_unavailability(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")
    board = _board(client, ids)
    neha = _teacher(board, ids["teachers"]["neha"])
    old_version = neha["version"]
    url = f"/api/v1/faculty/teachers/{ids['teachers']['neha']}"
    slot = {"day": "Friday", "from": "14:00", "to": "18:00", "reason_category": "training"}
    changed = client.patch(
        url,
        json={"other_duties_hours": 2, "other_duties_note": "Examination cell", "unavailable": [slot]},
        headers={"If-Match": f'"{old_version}"'},
    )
    assert changed.status_code == 200, changed.text
    item = changed.json()["item"]
    assert item["other_duties_hours"] == 2 and item["other_duties_note"] == "Examination cell"
    assert item["unavailable"] == [slot]
    assert item["version"] == neha["version"] + 1
    assert changed.json()["message"] == "Saved teacher data for Dr. Neha Kulkarni."

    # Total load now includes the other duties: 16 + 2 = 18, remaining 0.
    board = _board(client, ids)
    neha = _teacher(board, ids["teachers"]["neha"])
    assert neha["total_hours"] == 18 and neha["remaining_hours"] == 0
    added = _add_group(client, ids, "BCA-104", "LAB2", 2)
    assert added.status_code == 201
    over = _assign(client, added.json()["assignment"]["id"], ids["teachers"]["neha"])
    assert over.status_code == 422 and over.json()["error"]["code"] == "LOAD_LIMIT"
    assert over.json()["error"]["fields"]["new_total_hours"] == "20"

    # Stale version is refused (send the version from before the first change).
    stale = client.patch(url, json={"other_duties_hours": 0}, headers={"If-Match": f'"{old_version}"'})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_VERSION"

    # Reason category only: no extra detail keys, no bad day or time, no unknown category.
    bad_details = client.patch(url, json={"unavailable": [{**slot, "note": "Hospital name"}]})
    assert bad_details.status_code == 422
    assert "category only" in bad_details.json()["error"]["fields"]["unavailable"]
    bad_day = client.patch(url, json={"unavailable": [{**slot, "day": "Funday"}]})
    assert bad_day.status_code == 422 and "unavailable" in bad_day.json()["error"]["fields"]
    bad_time = client.patch(url, json={"unavailable": [{**slot, "from": "18:00", "to": "14:00"}]})
    assert bad_time.status_code == 422 and "end time" in bad_time.json()["error"]["fields"]["unavailable"]
    bad_cat = client.patch(url, json={"unavailable": [{**slot, "reason_category": "details"}]})
    assert bad_cat.status_code == 422 and "reason category" in bad_cat.json()["error"]["fields"]["unavailable"]
    too_many = client.patch(url, json={"other_duties_hours": 21})
    assert too_many.status_code == 422 and "other_duties_hours" in too_many.json()["error"]["fields"]
    unknown = client.patch(url, json={"weekly_limit_hours": 40})
    assert unknown.status_code == 422 and unknown.json()["error"]["fields"].get("weekly_limit_hours") == "Unknown field."
    empty = client.patch(url, json={})
    assert empty.status_code == 422 and empty.json()["error"]["code"] == "VALIDATION_ERROR"

    # A teacher of another department is not found for this head.
    other = client.patch(
        f"/api/v1/faculty/teachers/{ids['teachers']['ravi']}", json={"other_duties_hours": 1}
    )
    assert other.status_code == 404 and other.json()["error"]["code"] == "NOT_FOUND"


# ---------- allocation approval and the outbox event ----------


def test_approve_allocation_writes_event(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")

    # Open groups block the approval.
    early = client.post(f"/api/v1/faculty/terms/{ids['term_id']}/allocation/approve")
    assert early.status_code == 422, early.text
    error = early.json()["error"]
    assert error["code"] == "OPEN_GROUPS"
    assert error["fields"] == {"BCA-104 B1": "no teacher", "BCA-104 B2": "no teacher"}

    # The head chooses one group each: B1 to Dr. Kulkarni (18 h), B2 to Arjun Rao (16 h).
    assert _assign(client, ids["open"]["B1"], ids["teachers"]["neha"]).status_code == 200
    assert _assign(client, ids["open"]["B2"], ids["teachers"]["arjun"]).status_code == 200
    approved = client.post(f"/api/v1/faculty/terms/{ids['term_id']}/allocation/approve")
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["event"] == "allocation_approved"
    assert body["approved"] == 14
    assert "Allocation approved" in body["message"]

    board = _board(client, ids)
    assert board["allocation_approved"] is True
    assert board["all_groups_assigned"] is True
    assert board["open_group_count"] == 0
    assert all(a["status"] == "approved" for t in board["teachers"] for a in t["assignments"])

    with owner_conn() as conn:
        events = conn.execute(
            "SELECT event_type, entity_type, entity_id, payload FROM outbox_event "
            "WHERE organization_id = %s AND event_type = 'allocation_approved'",
            (ids["org_id"],),
        ).fetchall()
    assert len(events) == 1
    payload = events[0]["payload"]
    assert payload["department"] == DEPARTMENT
    assert payload["term_name"] == "January 2027"
    assert len(payload["assignments"]) == 14
    by_group = {(a["course_code"], a["group_label"]): a for a in payload["assignments"]}
    assert by_group[("BCA-104", "B1")]["teacher_name"] == "Dr. Neha Kulkarni"
    assert by_group[("BCA-104", "B2")]["teacher_name"] == "Arjun Rao"

    # After approval the allocation cannot change.
    again = client.post(f"/api/v1/faculty/terms/{ids['term_id']}/allocation/approve")
    assert again.status_code == 409 and again.json()["error"]["code"] == "ALREADY_APPROVED"
    reassign = _assign(client, ids["open"]["B1"], ids["teachers"]["arjun"])
    assert reassign.status_code == 409 and reassign.json()["error"]["code"] == "ALLOCATION_APPROVED"
    add = _add_group(client, ids, "BCA-105", "B", 3)
    assert add.status_code == 409 and add.json()["error"]["code"] == "ALLOCATION_APPROVED"

    # A second term: an assignment above the limit after its exception expires blocks approval.
    term = client.post(
        "/api/v1/faculty/terms",
        json={"name": "May 2027", "starts_on": "2027-05-01", "ends_on": "2027-08-31"},
    )
    assert term.status_code == 201, term.text
    term_id = term.json()["item"]["id"]
    # Simulate an assignment left above the limit after its exception expired (20 h, limit 18).
    with owner_conn() as conn:
        conn.execute(
            "INSERT INTO teaching_assignment "
            "(organization_id, term_id, department, course_id, section_id, group_label, hours, teacher_id, status) "
            "VALUES (%s, %s, %s, %s, %s, 'B', 20, %s, 'assigned')",
            (
                ids["org_id"], term_id, DEPARTMENT, ids["courses"]["BCA-104"],
                ids["sections"]["B"], ids["teachers"]["neha"],
            ),
        )
    block = client.post(f"/api/v1/faculty/terms/{term_id}/allocation/approve")
    assert block.status_code == 422 and block.json()["error"]["code"] == "LOAD_LIMIT"
    assert "Dr. Neha Kulkarni (T001)" in block.json()["error"]["fields"]
    assert block.json()["error"]["fields"]["Dr. Neha Kulkarni (T001)"] == "20 hours, limit 18"
    # With an approved, unexpired exception the same allocation can be approved.
    created = client.post(
        "/api/v1/faculty/load-exceptions",
        json={
            "teacher_id": ids["teachers"]["neha"], "term_id": term_id, "extra_hours": 2,
            "reason": "Short cover", "ends_on": (TODAY + timedelta(days=2)).isoformat(),
        },
    )
    assert created.status_code == 201
    decided = client.post(
        f"/api/v1/faculty/load-exceptions/{created.json()['item']['id']}/decision",
        json={"decision": "approve"},
    )
    assert decided.status_code == 200
    ok_again = client.post(f"/api/v1/faculty/terms/{term_id}/allocation/approve")
    assert ok_again.status_code == 200, ok_again.text
    assert ok_again.json()["approved"] == 1


# ---------- export ----------


def test_assignment_export_csv_is_logged(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")
    r = client.get(
        f"/api/v1/faculty/assignments.csv?term_id={ids['term_id']}&purpose=Academic Council review"
    )
    assert r.status_code == 200, r.text
    assert "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    rows = r.text.strip().splitlines()
    assert rows[0].startswith("term,department,course_code,course_name,section,group_label,hours")
    # 12 filled groups + 2 open groups; nothing from another department.
    assert len(rows) == 15
    assert "Ravi Menon" not in r.text and "Management Studies" not in r.text
    assert "January 2027,Computer Applications,BCA-104,Databases,B,B1,2,,,," in r.text
    assert ",open" in r.text
    assert "Dr. Neha Kulkarni" in r.text and "Arjun Rao" in r.text
    with owner_conn() as conn:
        audit = conn.execute(
            "SELECT actor_role, summary, data FROM audit_event WHERE organization_id = %s "
            "AND action = 'faculty.assignments.exported' ORDER BY created_at DESC LIMIT 1",
            (ids["org_id"],),
        ).fetchone()
    assert audit is not None and audit["actor_role"] == "head_of_department"
    assert audit["data"]["purpose"] == "Academic Council review"
    assert audit["data"]["department"] == DEPARTMENT
    assert audit["data"]["rows"] == 14

    # A teacher cannot export the department list.
    _as(client, org, "teacher")
    denied = client.get(f"/api/v1/faculty/assignments.csv?term_id={ids['term_id']}")
    assert denied.status_code == 403


# ---------- teacher page, permissions, tenant and no DELETE ----------


def test_teacher_sees_own_workload_only(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "teacher")
    r = client.get("/api/v1/faculty/me")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["teacher"]["full_name"] == "Dr. Neha Kulkarni"
    assert body["teacher"]["department"] == DEPARTMENT
    load = body["load"]
    assert load["teaching_hours"] == 16 and load["other_duties_hours"] == 0
    assert load["total_hours"] == 16 and load["allowed_hours"] == 18
    assert load["remaining_hours"] == 2 and load["above_limit"] is False
    assert body["term"]["name"] == "January 2027"
    codes = sorted(a["course_code"] for a in body["assignments"])
    assert codes == ["BCA-101", "BCA-101", "BCA-104", "BCA-104"]
    assert {q["code"] for q in body["qualifications"]} == {"BCA-101", "BCA-102", "BCA-104"}
    # Only own data: no other teacher appears.
    text = r.text
    assert "Arjun Rao" not in text and "Leela" not in text and "Meera Iyer" not in text
    assert "Ravi Menon" not in text
    # No ranking or student feedback.
    lowered = text.lower()
    assert "feedback" not in lowered and "ranking" not in lowered and "score" not in lowered

    # The teacher cannot open the board or change anything.
    assert client.get(f"/api/v1/faculty/terms/{ids['term_id']}/workload").status_code == 403
    assert client.get(f"/api/v1/faculty/terms/{ids['term_id']}/proposal").status_code == 403
    assert client.get("/api/v1/faculty/terms").status_code == 403
    assert _assign(client, ids["open"]["B1"], ids["teachers"]["neha"]).status_code == 403
    assert client.post(f"/api/v1/faculty/terms/{ids['term_id']}/allocation/approve").status_code == 403
    assert _new_exception(client, ids, ids["teachers"]["neha"], 2, TODAY + timedelta(days=5)).status_code == 403
    patch = client.patch(f"/api/v1/faculty/teachers/{ids['teachers']['neha']}", json={"other_duties_hours": 0})
    assert patch.status_code == 403
    assert client.get("/api/v1/faculty/load-exceptions").status_code == 403

    # The head of department does not have workload.read_own.
    _as(client, org, "head_of_department")
    assert client.get("/api/v1/faculty/me").status_code == 403

    # A teacher user with no linked teacher record gets a clear 404.
    with owner_conn() as conn:
        email = f"new.teacher.{ids['org_id']}@test.local"
        conn.execute(
            "INSERT INTO app_user (organization_id, email, full_name, password_hash, role_code) "
            "VALUES (%s, %s, 'New Teacher', %s, 'teacher')",
            (ids["org_id"], email, org["a"]["users"]["teacher"].get("hash") or ""),
        )
    # Use the same password hash as the fixture user so login works.
    with owner_conn() as conn:
        conn.execute(
            "UPDATE app_user SET password_hash = (SELECT password_hash FROM app_user WHERE email = %s) "
            "WHERE email = %s",
            (org["a"]["users"]["teacher"]["email"], email),
        )
    _as_email(client, email)
    missing = client.get("/api/v1/faculty/me")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"


def test_office_permissions_tenant_isolation_and_no_delete(client, org) -> None:
    ids = _bootstrap_faculty(org)
    ids_b = _bootstrap_faculty(org, "b")

    # Every other office is refused by default (deny-by-default matrix).
    for role in (
        "admissions_officer", "registrar", "accounts_officer", "finance_head", "system_administrator",
    ):
        _as(client, org, role)
        assert client.get(f"/api/v1/faculty/terms/{ids['term_id']}/workload").status_code == 403, role
        assert client.get("/api/v1/faculty/terms").status_code == 403, role
        assert _assign(client, ids["open"]["B1"], ids["teachers"]["neha"]).status_code == 403, role
        add = client.post(
            f"/api/v1/faculty/terms/{ids['term_id']}/assignments",
            json={"course_id": ids["courses"]["BCA-105"], "group_label": "X", "hours": 2},
        )
        assert add.status_code == 403, role
        assert client.post(
            f"/api/v1/faculty/teachers/{ids['teachers']['neha']}/qualifications",
            json={"course_id": ids["courses"]["BCA-105"]},
        ).status_code == 403, role

    # An unsigned user gets 401.
    client.post("/api/v1/auth/logout")
    assert client.get(f"/api/v1/faculty/terms/{ids['term_id']}/workload").status_code == 401

    # Tenant isolation: the head of organization B cannot see or change organization A.
    _as(client, org, "head_of_department", key="b")
    assert client.get(f"/api/v1/faculty/terms/{ids['term_id']}/workload").status_code == 404
    assert client.get(f"/api/v1/faculty/terms/{ids['term_id']}/proposal").status_code == 404
    board_b = _board(client, ids_b)
    assert {t["full_name"] for t in board_b["teachers"]} == {
        "Dr. Neha Kulkarni", "Dr. Meera Iyer", "Arjun Rao", "Leela D'Souza",
    }
    assert len(client.get("/api/v1/faculty/terms").json()["items"]) == 1
    cross = _assign(client, ids["open"]["B1"], ids_b["teachers"]["neha"])
    assert cross.status_code == 404 and cross.json()["error"]["code"] == "NOT_FOUND"
    cross_teacher = client.patch(
        f"/api/v1/faculty/teachers/{ids['teachers']['neha']}", json={"other_duties_hours": 1}
    )
    assert cross_teacher.status_code == 404
    cross_exception = client.post(
        f"/api/v1/faculty/load-exceptions/{'00000000-0000-0000-0000-000000000000'}/decision",
        json={"decision": "approve"},
    )
    assert cross_exception.status_code == 404

    # A head of department without a teacher record gets 403 NO_DEPARTMENT.
    with owner_conn() as conn:
        email = f"lost.hod.{ids['org_id']}@test.local"
        row = conn.execute(
            "INSERT INTO app_user (organization_id, email, full_name, password_hash, role_code) "
            "VALUES (%s, %s, 'Lost Head', (SELECT password_hash FROM app_user WHERE email = %s), "
            "'head_of_department') RETURNING id",
            (ids["org_id"], email, org["a"]["users"]["registrar"]["email"]),
        ).fetchone()
    _as_email(client, email)
    no_dept = client.get(f"/api/v1/faculty/terms/{ids['term_id']}/workload")
    assert no_dept.status_code == 403 and no_dept.json()["error"]["code"] == "NO_DEPARTMENT"

    # The application role has no DELETE grant on the new tables.
    for table in ("teaching_assignment", "load_exception", "teacher_qualification", "academic_term"):
        with owner_conn() as conn:
            conn.execute("SET ROLE campus_app")
            conn.execute("SELECT set_config('app.organization_id', %s, true)", (str(ids["org_id"]),))
            try:
                conn.execute(f"DELETE FROM {table}")
                assert False, f"campus_app must not delete {table}"
            except psycopg.errors.InsufficientPrivilege:
                conn.rollback()

    # The tables have row level security and tenant policies.
    with owner_conn() as conn:
        secured = conn.execute(
            "SELECT c.relname, c.relrowsecurity FROM pg_class c WHERE c.relname = ANY(%s)",
            (["academic_term", "teacher_qualification", "teaching_assignment", "load_exception"],),
        ).fetchall()
    assert {r["relname"] for r in secured if r["relrowsecurity"]} == {
        "academic_term", "teacher_qualification", "teaching_assignment", "load_exception",
    }


def test_term_and_group_validation(client, org) -> None:
    ids = _bootstrap_faculty(org)
    _as(client, org, "head_of_department")

    terms = client.get("/api/v1/faculty/terms")
    assert terms.status_code == 200
    assert [t["name"] for t in terms.json()["items"]] == ["January 2027"]

    duplicate = client.post(
        "/api/v1/faculty/terms",
        json={"name": "january 2027", "starts_on": "2027-01-01", "ends_on": "2027-04-01"},
    )
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "DUPLICATE"
    bad_dates = client.post(
        "/api/v1/faculty/terms",
        json={"name": "May 2027", "starts_on": "2027-05-01", "ends_on": "2027-04-01"},
    )
    assert bad_dates.status_code == 422 and "ends_on" in bad_dates.json()["error"]["fields"]
    bad_name = client.post(
        "/api/v1/faculty/terms", json={"name": "X", "starts_on": "2027-05-01", "ends_on": "2027-08-01"}
    )
    assert bad_name.status_code == 422 and "name" in bad_name.json()["error"]["fields"]
    good = client.post(
        "/api/v1/faculty/terms",
        json={"name": "May 2027", "starts_on": "2027-05-01", "ends_on": "2027-08-31"},
    )
    assert good.status_code == 201 and good.json()["item"]["name"] == "May 2027"

    # Add a group: duplicate, unknown course or section, bad label, bad hours.
    duplicate_group = _add_group(client, ids, "BCA-104", "B1", 2)
    assert duplicate_group.status_code == 409 and duplicate_group.json()["error"]["code"] == "DUPLICATE"
    unknown_course = client.post(
        f"/api/v1/faculty/terms/{ids['term_id']}/assignments",
        json={"course_id": "00000000-0000-0000-0000-000000000000", "group_label": "Z", "hours": 2},
    )
    assert unknown_course.status_code == 422 and "course_id" in unknown_course.json()["error"]["fields"]
    unknown_section = client.post(
        f"/api/v1/faculty/terms/{ids['term_id']}/assignments",
        json={
            "course_id": ids["courses"]["BCA-105"], "group_label": "Z", "hours": 2,
            "section_id": "00000000-0000-0000-0000-000000000000",
        },
    )
    assert unknown_section.status_code == 422 and "section_id" in unknown_section.json()["error"]["fields"]
    bad_label = client.post(
        f"/api/v1/faculty/terms/{ids['term_id']}/assignments",
        json={"course_id": ids["courses"]["BCA-105"], "group_label": "bad label!", "hours": 2},
    )
    assert bad_label.status_code == 422 and "group_label" in bad_label.json()["error"]["fields"]
    bad_hours = client.post(
        f"/api/v1/faculty/terms/{ids['term_id']}/assignments",
        json={"course_id": ids["courses"]["BCA-105"], "group_label": "Z", "hours": 21},
    )
    assert bad_hours.status_code == 422 and "hours" in bad_hours.json()["error"]["fields"]

    # The head's own department is set by the server, not by the request.
    sneaky = client.post(
        f"/api/v1/faculty/terms/{ids['term_id']}/assignments",
        json={
            "course_id": ids["courses"]["BCA-105"], "group_label": "Z", "hours": 3,
            "department": "Management Studies",
        },
    )
    assert sneaky.status_code == 422 and sneaky.json()["error"]["fields"].get("department") == "Unknown field."
    created = _add_group(client, ids, "BCA-105", "C", 3)
    assert created.status_code == 201, created.text
    assert created.json()["assignment"]["department"] == DEPARTMENT
    assert created.json()["assignment"]["status"] == "open"
    assert created.json()["assignment"]["teacher_id"] is None

    # The database unique rule: one row per term + course + group.
    with owner_conn() as conn:
        constraints = conn.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'teaching_assignment'::regclass AND contype = 'u'"
        ).fetchall()
    assert constraints, "teaching_assignment needs UNIQUE (term_id, course_id, group_label)"
