"""Checkpoint 7 tests: TimeTable AI (CI-M2, CI-S4, PRD 3.4, 6.2, 12.5).

Covers: pure hard rule checker and soft rule; AC3/T-11 quick capacity check
stops before the algorithm ("Laboratory hours needed: 34. Available: 30.");
AC1 conflict shows 34 students and 30 seats; AC2 repair of the selected
conflict splits the group (0 conflicts, B1/B2 of 17, at most 2 changed
meetings) with Idempotency-Key replay; manual move refused with reason; lock;
compare versions; generate keeps locked meetings; submit -> approve (403 for
self approval) -> publish; AC4 unpublished version hidden from teachers;
student_enrolled checks that section only; ICS and PDF; roles, tenant
isolation and the database unique rules.
"""

from datetime import date, timedelta
from uuid import uuid4

import psycopg
import pytest

from app.db import app_connection
from app.timetable import (
    _insert_meeting,
    _meeting_dicts,
    _planned_from_assignments,
    _snapshot,
    process_enrollment_events,
)
from app.timetable_engine import (
    capacity_check,
    check_hard_rules,
    generate_schedule,
    soft_penalty,
)

from .conftest import TEST_PASSWORD, owner_conn

DEPARTMENT = "Computer Applications"
SLOTS = [
    (1, "Monday", 1, "09:00", "10:00"),
    (1, "Monday", 2, "10:00", "11:00"),
    (1, "Monday", 3, "11:00", "12:00"),
    (1, "Monday", 4, "13:00", "14:00"),
    (1, "Monday", 5, "14:00", "15:00"),
    (1, "Monday", 6, "15:00", "16:00"),
    (2, "Tuesday", 1, "09:00", "10:00"),
    (2, "Tuesday", 2, "10:00", "11:00"),
    (2, "Tuesday", 3, "11:00", "12:00"),
    (2, "Tuesday", 4, "13:00", "14:00"),
    (2, "Tuesday", 5, "14:00", "15:00"),
    (2, "Tuesday", 6, "15:00", "16:00"),
    (3, "Wednesday", 1, "09:00", "10:00"),
    (3, "Wednesday", 2, "10:00", "11:00"),
    (3, "Wednesday", 3, "11:00", "12:00"),
    (3, "Wednesday", 4, "13:00", "14:00"),
    (3, "Wednesday", 5, "14:00", "15:00"),
    (3, "Wednesday", 6, "15:00", "16:00"),
    (4, "Thursday", 1, "09:00", "10:00"),
    (4, "Thursday", 2, "10:00", "11:00"),
    (4, "Thursday", 3, "11:00", "12:00"),
    (4, "Thursday", 4, "13:00", "14:00"),
    (4, "Thursday", 5, "14:00", "15:00"),
    (4, "Thursday", 6, "15:00", "16:00"),
    (5, "Friday", 1, "09:00", "10:00"),
    (5, "Friday", 2, "10:00", "11:00"),
    (5, "Friday", 3, "11:00", "12:00"),
    (5, "Friday", 4, "13:00", "14:00"),
    (5, "Friday", 5, "14:00", "15:00"),
    (5, "Friday", 6, "15:00", "16:00"),
]
REQUIREMENTS = {
    "BCA-101": [("theory", 4, 1, "classroom")],
    "BCA-102": [("theory", 3, 1, "classroom")],
    "BCA-103": [("theory", 2, 1, "classroom")],
    "BCA-104": [("theory", 2, 1, "classroom"), ("lab", 2, 2, "lab")],
    "BCA-105": [("theory", 3, 1, "classroom")],
}


def _login(client, email: str, password: str = TEST_PASSWORD) -> None:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text


def _as(client, org, role: str, key: str = "a") -> None:
    client.post("/api/v1/auth/logout")
    _login(client, org[key]["users"][role]["email"])


def _bootstrap(org, key: str = "a", section_b_capacity: int = 34) -> dict:
    """PRD 6.2 case study: published version 1 from the Faculty assignments."""
    org_id = org[key]["id"]
    teacher_user_id = org[key]["users"]["teacher"]["id"]
    today = date.today()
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
        sections = {"A": None, "B": None}
        for name, capacity in (("A", 30), ("B", section_b_capacity)):
            sections[name] = conn.execute(
                "INSERT INTO section (organization_id, intake_id, name, capacity) VALUES (%s, %s, %s, %s) RETURNING id",
                (org_id, intake["id"], name, capacity),
            ).fetchone()["id"]
        term = conn.execute(
            "INSERT INTO academic_term (organization_id, name, starts_on, ends_on) "
            "VALUES (%s, 'January 2027', %s, %s) RETURNING id",
            (org_id, today - timedelta(days=10), today + timedelta(days=120)),
        ).fetchone()
        rooms = {}
        for code, name, capacity, kind in (
            ("R-101", "Classroom 101", 40, "classroom"),
            ("R-102", "Classroom 102", 40, "classroom"),
            ("LAB-1", "Computer Lab 1", 30, "lab"),
            ("LAB-2", "Lab 2", 30, "lab"),
            ("SEM-1", "Seminar Hall", 80, "seminar"),
        ):
            rooms[code] = conn.execute(
                "INSERT INTO room (organization_id, code, name, capacity, kind) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (org_id, code, name, capacity, kind),
            ).fetchone()["id"]
        slots = {}
        for day, day_name, period, start, end in SLOTS:
            slots[(day, period)] = conn.execute(
                "INSERT INTO time_slot (organization_id, day_of_week, day_name, period, start_time, end_time) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (org_id, day, day_name, period, start, end),
            ).fetchone()["id"]
        courses = {}
        for code, name, weekly in (
            ("BCA-101", "Programming in C", 4),
            ("BCA-102", "Mathematics for Computing", 3),
            ("BCA-103", "Communication Skills", 2),
            ("BCA-104", "Databases", 4),
            ("BCA-105", "Cloud Basics", 3),
        ):
            courses[code] = conn.execute(
                "INSERT INTO course (organization_id, programme_id, code, name, semester, weekly_hours) "
                "VALUES (%s, %s, %s, %s, 1, %s) RETURNING id",
                (org_id, programme["id"], code, name, weekly),
            ).fetchone()["id"]
        for code, reqs in REQUIREMENTS.items():
            for kind, weekly, session, room_kind in reqs:
                conn.execute(
                    "INSERT INTO course_requirement (organization_id, course_id, kind, weekly_hours, session_hours, room_kind) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    (org_id, courses[code], kind, weekly, session, room_kind),
                )
        friday = '[{"day": "Friday", "from": "14:00", "to": "18:00", "reason_category": "training"}]'
        teachers = {}
        teachers["T001"] = conn.execute(
            "INSERT INTO teacher (organization_id, employee_code, full_name, department, weekly_limit_hours, "
            "user_id, unavailable) VALUES (%s, 'T001', 'Dr. Neha Kulkarni', %s, 18, %s, %s::jsonb) RETURNING id",
            (org_id, DEPARTMENT, teacher_user_id, friday),
        ).fetchone()["id"]
        teachers["T004"] = conn.execute(
            "INSERT INTO teacher (organization_id, employee_code, full_name, department, weekly_limit_hours) "
            "VALUES (%s, 'T004', 'Arjun Rao', %s, 18) RETURNING id",
            (org_id, DEPARTMENT),
        ).fetchone()["id"]
        teachers["T005"] = conn.execute(
            "INSERT INTO teacher (organization_id, employee_code, full_name, department, weekly_limit_hours, "
            "other_duties_hours, other_duties_note) VALUES (%s, 'T005', 'Leela D''Souza', %s, 18, 6, 'Examination cell') RETURNING id",
            (org_id, DEPARTMENT),
        ).fetchone()["id"]
        for code, quals in (
            ("T001", ["BCA-101", "BCA-102", "BCA-104"]),
            ("T004", ["BCA-101", "BCA-102", "BCA-104"]),
            ("T005", ["BCA-103"]),
        ):
            for course_code in quals:
                conn.execute(
                    "INSERT INTO teacher_qualification (organization_id, teacher_id, course_id, approved_at) "
                    "VALUES (%s, %s, %s, now())",
                    (org_id, teachers[code], courses[course_code]),
                )
        assignments = [
            ("T001", "BCA-101", "A", "A", 4),
            ("T001", "BCA-101", "B", "B", 4),
            ("T001", "BCA-104", "A", "A", 4),
            ("T001", "BCA-104", "B", "B", 4),
            ("T004", "BCA-101", "A", "A1", 2),
            ("T004", "BCA-101", "A", "A2", 2),
            ("T004", "BCA-101", "B", "B1", 2),
            ("T004", "BCA-101", "B", "B2", 2),
            ("T004", "BCA-102", "A", "A", 3),
            ("T004", "BCA-102", "B", "B", 3),
            ("T005", "BCA-103", "A", "A", 2),
            ("T005", "BCA-103", "B", "B", 2),
        ]
        for code, course_code, section_name, label, hours in assignments:
            conn.execute(
                "INSERT INTO teaching_assignment (organization_id, term_id, department, course_id, section_id, "
                "group_label, hours, teacher_id, status) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'assigned')",
                (org_id, term["id"], DEPARTMENT, courses[course_code], sections[section_name], label, hours, teachers[code]),
            )
        # Open lab groups (no teacher): not placed by the timetable.
        for label in ("B1", "B2"):
            conn.execute(
                "INSERT INTO teaching_assignment (organization_id, term_id, department, course_id, section_id, "
                "group_label, hours, status) VALUES (%s, %s, %s, %s, %s, %s, 2, 'open')",
                (org_id, term["id"], DEPARTMENT, courses["BCA-104"], sections["B"], label),
            )
        snap = _snapshot(conn, org_id, str(term["id"]))
        planned = _planned_from_assignments(conn, snap, str(term["id"]))
        result = generate_schedule(planned, snap, locked=[], reference=None)
        assert not result["unplaced"], result["unplaced"]
        v1 = conn.execute(
            "INSERT INTO timetable_version (organization_id, term_id, version_no, status, submitted_by, submitted_at, "
            "approved_by, approved_at, published_by, published_at) VALUES (%s, %s, 1, 'published', %s, now(), %s, now(), %s, now()) "
            "RETURNING id",
            (org_id, term["id"], org[key]["users"]["timetable_coordinator"]["id"], org[key]["users"]["registrar"]["id"], org[key]["users"]["registrar"]["id"]),
        ).fetchone()
        for m in result["meetings"]:
            _insert_meeting(conn, org_id, str(v1["id"]), m)
        saved = _meeting_dicts(conn, org_id, str(v1["id"]))
        conflicts = check_hard_rules(saved, snap)
        conn.execute(
            "UPDATE timetable_version SET conflicts = %s::jsonb WHERE id = %s",
            (__import__("json").dumps(conflicts, default=str), v1["id"]),
        )
    return {
        "term_id": str(term["id"]),
        "version_id": str(v1["id"]),
        "sections": {k: str(v) for k, v in sections.items()},
        "teachers": {k: str(v) for k, v in teachers.items()},
        "rooms": {k: str(v) for k, v in rooms.items()},
        "courses": {k: str(v) for k, v in courses.items()},
        "slots": {k: str(v) for k, v in slots.items()},
        "conflicts": conflicts,
    }


def _create_draft(client, base: dict, source: str | None = None) -> dict:
    body: dict = {"term_id": base["term_id"]}
    if source:
        body["from_version_id"] = source
    r = client.post("/api/v1/timetables/versions", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---------- pure engine ----------


def _mini_snapshot() -> dict:
    slots = {
        "s1": {"id": "s1", "day_of_week": 1, "day_name": "Monday", "period": 1, "start_time": "09:00", "end_time": "10:00", "label": "Monday 09:00"},
        "s2": {"id": "s2", "day_of_week": 1, "day_name": "Monday", "period": 2, "start_time": "10:00", "end_time": "11:00", "label": "Monday 10:00"},
        "s3": {"id": "s3", "day_of_week": 1, "day_name": "Monday", "period": 3, "start_time": "11:00", "end_time": "12:00", "label": "Monday 11:00"},
        "s4": {"id": "s4", "day_of_week": 1, "day_name": "Monday", "period": 4, "start_time": "13:00", "end_time": "14:00", "label": "Monday 13:00"},
        "s5": {"id": "s5", "day_of_week": 1, "day_name": "Monday", "period": 5, "start_time": "14:00", "end_time": "15:00", "label": "Monday 14:00"},
    }
    rooms = {
        "r1": {"id": "r1", "code": "R-101", "name": "Classroom 101", "capacity": 40, "kind": "classroom"},
        "r2": {"id": "r2", "code": "R-102", "name": "Classroom 102", "capacity": 40, "kind": "classroom"},
        "r3": {"id": "r3", "code": "LAB-1", "name": "Lab 1", "capacity": 30, "kind": "lab"},
        "r4": {"id": "r4", "code": "LAB-2", "name": "Lab 2", "capacity": 30, "kind": "lab"},
    }
    teachers = {
        "t1": {"id": "t1", "name": "Teacher One", "weekly_limit_hours": 18, "other_duties_hours": 0, "unavailable": [], "qualified_course_ids": ["c1", "c2"]},
        "t2": {"id": "t2", "name": "Teacher Two", "weekly_limit_hours": 8, "other_duties_hours": 0, "unavailable": [{"day": "Monday", "from": "11:00", "to": "12:00"}], "qualified_course_ids": ["c1"]},
        "t3": {"id": "t3", "name": "Teacher Three", "weekly_limit_hours": 18, "other_duties_hours": 0, "unavailable": [], "qualified_course_ids": ["c2"]},
    }
    sections = {
        "sec1": {"id": "sec1", "name": "A", "capacity": 30, "students": 30, "label": "Section A"},
        "sec2": {"id": "sec2", "name": "B", "capacity": 34, "students": 34, "label": "Section B"},
    }
    return {"slots": slots, "rooms": rooms, "teachers": teachers, "sections": sections}


def _m(mid, **over) -> dict:
    base = {
        "id": mid, "section_id": "sec1", "course_id": "c1", "teacher_id": "t1", "room_id": "r1",
        "slot_id": "s1", "slot_ids": ["s1"], "kind": "theory", "room_kind": "classroom",
        "duration_hours": 1, "group_label": None, "students": 30, "locked": False,
    }
    base.update(over)
    return base


def test_engine_hard_rules_and_soft_rule():
    snap = _mini_snapshot()
    # Clean meeting has no conflict.
    assert check_hard_rules([_m("m1")], snap) == []

    # Teacher clash.
    meetings = [_m("m1"), _m("m2", teacher_id="t1", room_id="r2", section_id="sec2")]
    codes = {c["code"] for c in check_hard_rules(meetings, snap)}
    assert "TEACHER_CLASH" in codes
    clash = next(c for c in check_hard_rules(meetings, snap) if c["code"] == "TEACHER_CLASH")
    assert clash["id"] == "TEACHER_CLASH:t1:s1" and "Monday 09:00" in clash["message"]

    # Room clash.
    meetings = [_m("m1", teacher_id="t1"), _m("m2", teacher_id="t3", section_id="sec2", slot_id="s2", slot_ids=["s2"], room_id="r1")]
    meetings.append(_m("m3", teacher_id="t2", course_id="c1", section_id="sec2", slot_id="s2", slot_ids=["s2"], room_id="r1"))
    codes = {c["code"] for c in check_hard_rules(meetings, snap)}
    assert "ROOM_CLASH" in codes

    # Section clash: whole section vs own group.
    meetings = [
        _m("m1", section_id="sec1", teacher_id="t1", room_id="r1", slot_id="s3", slot_ids=["s3"]),
        _m("m2", section_id="sec1", teacher_id="t3", course_id="c2", room_id="r2", group_label="A1", slot_id="s3", slot_ids=["s3"]),
    ]
    codes = {c["code"] for c in check_hard_rules(meetings, snap)}
    assert "SECTION_CLASH" in codes

    # Room capacity (AC1): 34 students, 30 seats.
    meetings = [_m("m1", section_id="sec2", room_id="r3", room_kind="lab", kind="lab", students=34, duration_hours=2, slot_id="s1", slot_ids=["s1", "s2"])]
    conflicts = check_hard_rules(meetings, snap)
    cap = next(c for c in conflicts if c["code"] == "ROOM_CAPACITY")
    assert cap["id"] == "ROOM_CAPACITY:m1"
    assert "34" in cap["message"] and "30" in cap["message"]

    # Room type, qualification, unavailability, load, span.
    meetings = [
        _m("m1", room_kind="lab", kind="lab"),  # lab in a classroom
        _m("m2", teacher_id="t3", course_id="c1", section_id="sec2", room_id="r2"),  # not qualified
        _m("m3", teacher_id="t2", section_id="sec2", room_id="r2", slot_id="s3", slot_ids=["s3"]),  # unavailable Monday 11:00
        _m("m4", teacher_id="t2", section_id="sec2", room_id="r2", slot_id="s5", slot_ids=["s5"]),
    ]
    codes = {c["code"] for c in check_hard_rules(meetings, snap)}
    assert {"ROOM_TYPE", "TEACHER_NOT_QUALIFIED", "TEACHER_UNAVAILABLE"} <= codes

    # Teacher load: Teacher Two with a 3 hour limit and 4 hours of meetings.
    tight = _mini_snapshot()
    tight["teachers"]["t2"]["weekly_limit_hours"] = 3
    snap = tight
    spread = [
        _m("L1", teacher_id="t2", section_id="sec1", course_id="c1", room_id="r1", slot_id="s1", slot_ids=["s1"]),
        _m("L2", teacher_id="t2", section_id="sec1", course_id="c1", room_id="r1", slot_id="s2", slot_ids=["s2"]),
        _m("L3", teacher_id="t2", section_id="sec1", course_id="c1", room_id="r1", slot_id="s4", slot_ids=["s4"]),
        _m("L4", teacher_id="t2", section_id="sec1", course_id="c1", room_id="r1", slot_id="s5", slot_ids=["s5"]),
    ]
    codes = {c["code"] for c in check_hard_rules(spread, snap)}
    assert "TEACHER_LOAD" in codes

    # Span: 2-hour meeting across the lunch gap (period 3 to 4).
    meetings = [_m("m1", duration_hours=2, slot_id="s3", slot_ids=["s3", "s4"])]
    codes = {c["code"] for c in check_hard_rules(meetings, snap)}
    assert "SLOT_SPAN" in codes


def test_engine_soft_penalty_and_capacity_check():
    snap = _mini_snapshot()
    reference = [_m("old1", slot_id="s1", slot_ids=["s1"], room_id="r1", teacher_id="t1")]
    base = [_m("n1", slot_id="s1", slot_ids=["s1"], room_id="r1", teacher_id="t1")]
    same = soft_penalty(base, snap, reference=reference)
    assert same["total"] == 0 and same["breakdown"]["changed_meetings"] == 0
    moved = [_m("n1", slot_id="s2", slot_ids=["s2"], room_id="r1", teacher_id="t1")]
    assert soft_penalty(moved, snap, reference=reference)["total"] == 5
    # Gap: section hours at period 1 and period 3 = 1 gap hour (2).
    gap = [
        _m("g1", slot_id="s1", slot_ids=["s1"], teacher_id="t1", room_id="r1"),
        _m("g2", slot_id="s3", slot_ids=["s3"], teacher_id="t3", room_id="r2"),
    ]
    assert soft_penalty(gap, snap)["breakdown"]["student_gap_hours"] == 1
    assert soft_penalty(gap, snap)["total"] == 2

    # AC3 quick capacity check: 34 needed, 30 available.
    planned = [{"room_kind": "lab", "students": 34}]
    error = capacity_check(planned, snap["rooms"])
    assert error["message"] == "Laboratory hours needed: 34. Available: 30."
    assert error["fields"] == {"rooms.lab": "4 hours short"}
    assert capacity_check([{"room_kind": "lab", "students": 30}], snap["rooms"]) is None


# ---------- API flow ----------


def test_ac3_generate_stops_before_algorithm(client, org):
    base = _bootstrap(org, section_b_capacity=34)
    _as(client, org, "timetable_coordinator")
    draft = _create_draft(client, base, source=base["version_id"])
    assert draft["version"]["version_no"] == 2
    r = client.post(f"/api/v1/timetables/versions/{draft['version']['id']}/generate")
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "NOT_SOLVABLE"
    assert error["message"] == "Laboratory hours needed: 34. Available: 30."
    assert error["fields"] == {"rooms.lab": "4 hours short"}
    # Stopped before the algorithm: the draft copied from the published version keeps its meetings.
    view = client.get(f"/api/v1/timetables/versions/{draft['version']['id']}").json()
    assert view["version"]["meeting_count"] == 32
    # A new empty draft derives the requirements and stops at the same check.
    empty_id = None
    with owner_conn() as conn:
        row = conn.execute(
            "INSERT INTO timetable_version (organization_id, term_id, version_no, status) VALUES (%s, %s, 99, 'draft') RETURNING id",
            (org["a"]["id"], base["term_id"]),
        ).fetchone()
        empty_id = str(row["id"])
    r = client.post(f"/api/v1/timetables/versions/{empty_id}/generate")
    assert r.status_code == 422 and r.json()["error"]["code"] == "NOT_SOLVABLE"
    with owner_conn() as conn:
        assert conn.execute("SELECT count(*) AS n FROM meeting WHERE version_id = %s", (empty_id,)).fetchone()["n"] == 0


def test_ac1_ac2_repair_flow_and_publish(client, org):
    base = _bootstrap(org, section_b_capacity=34)
    _as(client, org, "timetable_coordinator")
    draft = _create_draft(client, base, source=base["version_id"])
    v2 = draft["version"]["id"]
    # AC1: the conflict shows 34 students and 30 seats.
    view = client.get(f"/api/v1/timetables/versions/{v2}").json()
    assert view["hard_conflicts"] == 1
    conflict = view["conflicts"][0]
    assert conflict["code"] == "ROOM_CAPACITY"
    assert "34" in conflict["message"] and "30" in conflict["message"]
    flagged = [m for m in view["meetings"] if m["has_conflict"]]
    assert len(flagged) == 1 and flagged[0]["students"] == 34 and flagged[0]["room_capacity"] == 30
    assert flagged[0]["section_name"] == "B" and flagged[0]["kind"] == "lab" and flagged[0]["duration_hours"] == 2

    # Idempotency-Key is required.
    r = client.post(f"/api/v1/timetables/versions/{v2}/repairs", json={"conflict_ids": [conflict["id"]]})
    assert r.status_code == 422
    assert "Idempotency-Key" in r.json()["error"]["fields"]

    key = f"repair-{uuid4()}"
    r = client.post(
        f"/api/v1/timetables/versions/{v2}/repairs",
        json={"conflict_ids": [conflict["id"]], "allow_split": True, "max_changes": 2},
        headers={"Idempotency-Key": key},
    )
    assert r.status_code == 202, r.text
    result = r.json()
    assert result["status"] == "completed"
    assert result["hard_conflicts"] == 0
    assert result["changed_meetings"] <= 2
    assert result["new_version"]["version_no"] == 3
    assert result["new_version"]["status"] == "draft"
    groups = sorted(c["group"] for c in result["changes"])
    assert groups == ["B1", "B2"]
    assert sorted(c["students"] for c in result["changes"]) == [17, 17]
    assert all(c["slot"] and c["room"] and c["teacher"] and c["load_after"] > 0 for c in result["changes"])
    v3 = result["new_version"]["id"]
    view3 = client.get(f"/api/v1/timetables/versions/{v3}").json()
    assert view3["hard_conflicts"] == 0 and view3["conflicts"] == []
    split = [m for m in view3["meetings"] if m["course_code"] == "BCA-104" and m["section_name"] == "B" and m["kind"] == "lab"]
    assert sorted(m["group_label"] for m in split) == ["B1", "B2"]
    assert sorted(m["students"] for m in split) == [17, 17]
    assert all(m["room_type"] == "lab" for m in split)
    assert view3["version"]["meeting_count"] == 33

    # Replay with the same key returns the same job result and makes no new version.
    replay = client.post(
        f"/api/v1/timetables/versions/{v2}/repairs",
        json={"conflict_ids": [conflict["id"]], "allow_split": True, "max_changes": 2},
        headers={"Idempotency-Key": key},
    )
    assert replay.status_code == 202
    assert replay.json()["new_version"]["id"] == v3
    job = client.get(f"/api/v1/jobs/{result['job_id']}")
    assert job.status_code == 200 and job.json()["status"] == "completed"
    versions = client.get(f"/api/v1/timetables/versions?term_id={base['term_id']}").json()["items"]
    assert [v["version_no"] for v in versions] == [3, 2, 1]

    # Compare version 3 with version 1: B1 and B2 added, the whole-section lab removed.
    compare = client.get(f"/api/v1/timetables/versions/{base['version_id']}/compare?other={v3}").json()
    assert compare["summary"]["added"] == 2 and compare["summary"]["removed"] == 1
    assert compare["summary"]["unchanged"] == 31

    # AC4: the teacher still sees the old published version, not the new draft.
    _as(client, org, "teacher")
    me = client.get("/api/v1/timetables/me").json()
    assert me["version"]["version_no"] == 1 and me["version"]["status"] == "published"
    assert all(m["group_label"] is None for m in me["meetings"] if m["kind"] == "lab" and m["section_name"] == "B")

    # Submit: 422 while conflicts exist, then 200 with the message.
    _as(client, org, "timetable_coordinator")
    bad = client.post(f"/api/v1/timetables/versions/{v2}/submit")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "HARD_CONFLICTS"
    submitted = client.post(f"/api/v1/timetables/versions/{v3}/submit")
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["hard_conflicts"] == 0
    assert body["message"] == "Version 3 submitted. 0 hard conflicts, 2 meetings changed"
    with owner_conn() as conn:
        events = conn.execute(
            "SELECT event_type FROM outbox_event WHERE organization_id = %s AND event_type = 'timetable_submitted'",
            (org["a"]["id"],),
        ).fetchall()
    assert len(events) == 1

    # Only the registrar approves and publishes.
    assert client.post(f"/api/v1/timetables/versions/{v3}/approve").status_code == 403
    _as(client, org, "teacher")
    assert client.post(f"/api/v1/timetables/versions/{v3}/approve").status_code == 403
    _as(client, org, "registrar")
    approved = client.post(f"/api/v1/timetables/versions/{v3}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["version"]["status"] == "approved"
    assert client.post(f"/api/v1/timetables/versions/{v3}/approve").status_code == 409
    _as(client, org, "timetable_coordinator")
    assert client.post(f"/api/v1/timetables/versions/{v3}/publish").status_code == 403
    _as(client, org, "registrar")
    published = client.post(f"/api/v1/timetables/versions/{v3}/publish")
    assert published.status_code == 200, published.text
    assert published.json()["version"]["status"] == "published"
    with owner_conn() as conn:
        old = conn.execute("SELECT status FROM timetable_version WHERE id = %s", (base["version_id"],)).fetchone()
        assert old["status"] == "archived"
        event = conn.execute(
            "SELECT payload FROM outbox_event WHERE organization_id = %s AND event_type = 'timetable_published'",
            (org["a"]["id"],),
        ).fetchone()
        payload = event["payload"]
        assert all(s["section_id"] for s in payload["sections"]) and all(t["teacher_id"] for t in payload["teachers"])

    # Teacher now sees version 3 with B1/B2, and gets ICS and PDF.
    _as(client, org, "teacher")
    me = client.get("/api/v1/timetables/me").json()
    assert me["version"]["version_no"] == 3 and me["version"]["status"] == "published"
    # The teacher sees own meetings only: Dr. Kulkarni keeps group B1; Arjun Rao takes B2.
    assert all(m["teacher_code"] == "T001" for m in me["meetings"])
    lab_groups = sorted(m["group_label"] for m in me["meetings"] if m["course_code"] == "BCA-104" and m["section_name"] == "B" and m["kind"] == "lab")
    assert lab_groups == ["B1"]
    ics = client.get("/api/v1/timetables/me/timetable.ics")
    assert ics.status_code == 200 and "BEGIN:VCALENDAR" in ics.text and "BEGIN:VEVENT" in ics.text
    pdf = client.get("/api/v1/timetables/me/timetable.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    # Section ICS and PDF (coordinator).
    _as(client, org, "timetable_coordinator")
    s_ics = client.get(f"/api/v1/timetables/versions/{v3}/sections/{base['sections']['B']}/timetable.ics")
    assert s_ics.status_code == 200 and "SUMMARY:BCA-104" in s_ics.text
    s_pdf = client.get(f"/api/v1/timetables/versions/{v3}/sections/{base['sections']['B']}/timetable.pdf")
    assert s_pdf.status_code == 200 and s_pdf.content.startswith(b"%PDF")


def test_self_approval_blocked_and_states(client, org):
    base = _bootstrap(org, section_b_capacity=30)
    _as(client, org, "timetable_coordinator")
    draft = _create_draft(client, base, source=base["version_id"])
    v2 = draft["version"]["id"]
    # A different registrar submitted: force submitted_by to the registrar user.
    registrar_id = org["a"]["users"]["registrar"]["id"]
    with owner_conn() as conn:
        conn.execute(
            "UPDATE timetable_version SET status = 'submitted', submitted_by = %s, submitted_at = now() WHERE id = %s",
            (registrar_id, v2),
        )
    _as(client, org, "registrar")
    r = client.post(f"/api/v1/timetables/versions/{v2}/approve")
    assert r.status_code == 403 and r.json()["error"]["code"] == "SELF_APPROVAL"
    # Wrong state: publish before approve.
    r = client.post(f"/api/v1/timetables/versions/{v2}/publish")
    assert r.status_code == 409
    # Submit an already submitted version.
    _as(client, org, "timetable_coordinator")
    r = client.post(f"/api/v1/timetables/versions/{v2}/submit")
    assert r.status_code == 409


def test_move_lock_options_stale_and_generate_keeps_locked(client, org):
    base = _bootstrap(org, section_b_capacity=30)
    _as(client, org, "timetable_coordinator")
    draft = _create_draft(client, base, source=base["version_id"])
    v2 = draft["version"]["id"]
    view = client.get(f"/api/v1/timetables/versions/{v2}").json()
    assert view["hard_conflicts"] == 0
    meetings = view["meetings"]
    target = next(m for m in meetings if m["course_code"] == "BCA-103")
    # Options: possible cells for a manual move.
    options = client.get(f"/api/v1/timetables/meetings/{target['id']}/options").json()
    assert options["count"] > 0
    # Move to a valid cell.
    choice = options["options"][0]
    moved = client.post(
        f"/api/v1/timetables/meetings/{target['id']}/move",
        json={"slot_id": choice["slot_id"], "room_id": choice["room_id"]},
        headers={"If-Match": f'"{target["version"]}"'},
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["item"]["slot_id"] == choice["slot_id"]
    # Stale version is refused.
    stale = client.post(
        f"/api/v1/timetables/meetings/{target['id']}/move",
        json={"slot_id": choice["slot_id"], "room_id": choice["room_id"]},
        headers={"If-Match": f'"{target["version"]}"'},
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_VERSION"

    # Manual move refused with the reason: same teacher in the same slot.
    fresh = client.get(f"/api/v1/timetables/versions/{v2}").json()["meetings"]
    t001 = [m for m in fresh if m["teacher_code"] == "T001"]
    first, second = t001[0], t001[1]
    busy_slot = second["slot_ids"][0]
    refused = client.post(
        f"/api/v1/timetables/meetings/{first['id']}/move",
        json={"slot_id": busy_slot},
        headers={"If-Match": f'"{first["version"]}"'},
    )
    assert refused.status_code == 422, refused.text
    err = refused.json()["error"]
    assert err["code"] == "HARD_RULE" and "Move refused:" in err["message"]
    assert err["fields"]["reason"] and err["fields"]["code"] in ("TEACHER_CLASH", "ROOM_CLASH", "SECTION_CLASH")
    # Two-hour meeting cannot start at period 3 (lunch gap).
    lab = next(m for m in fresh if m["duration_hours"] == 2)
    bad_span = client.post(
        f"/api/v1/timetables/meetings/{lab['id']}/move",
        json={"slot_id": base["slots"][(3, 3)]},
        headers={"If-Match": f'"{lab["version"]}"'},
    )
    assert bad_span.status_code == 422 and bad_span.json()["error"]["code"] == "SLOT_SPAN"

    # Lock: a locked meeting cannot move; unlock works.
    lock = client.post(f"/api/v1/timetables/meetings/{first['id']}/lock", json={"locked": True}, headers={"If-Match": f'"{first["version"]}"'})
    assert lock.status_code == 200 and lock.json()["item"]["locked"] is True
    locked_move = client.post(
        f"/api/v1/timetables/meetings/{first['id']}/move",
        json={"slot_id": fresh[5]["slot_ids"][0]},
    )
    assert locked_move.status_code == 409 and locked_move.json()["error"]["code"] == "MEETING_LOCKED"

    # Generate on this draft (section B fits) keeps the locked meeting in its slot.
    locked_view = client.get(f"/api/v1/timetables/versions/{v2}").json()
    locked_meeting = next(m for m in locked_view["meetings"] if m["id"] == first["id"])
    generated = client.post(f"/api/v1/timetables/versions/{v2}/generate")
    assert generated.status_code == 200, generated.text
    assert generated.json()["hard_conflicts"] == 0
    after = client.get(f"/api/v1/timetables/versions/{v2}").json()["meetings"]
    kept = next(m for m in after if m["id"] == first["id"])
    assert kept["locked"] is True and kept["slot_ids"] == locked_meeting["slot_ids"] and kept["room_id"] == locked_meeting["room_id"]

    # A published version cannot be edited; a locked meeting blocks a repair.
    _as(client, org, "timetable_coordinator")
    pub_move = client.post(
        f"/api/v1/timetables/meetings/{view['meetings'][0]['id']}/move",
        json={"slot_id": locked_view["slots"][0]["id"]},
    )
    assert pub_move.status_code == 409


def test_teacher_hidden_and_no_published_message(client, org):
    base = _bootstrap(org, section_b_capacity=30)
    # Remove the published version: teacher gets the empty message.
    with owner_conn() as conn:
        conn.execute(
            "UPDATE timetable_version SET status = 'draft' WHERE id = %s", (base["version_id"],)
        )
    _as(client, org, "teacher")
    me = client.get("/api/v1/timetables/me")
    assert me.status_code == 200
    body = me.json()
    assert body["version"] is None and body["meetings"] == [] and body["message"] == "No published timetable yet."
    assert client.get("/api/v1/timetables/me/timetable.ics").status_code == 404
    # A draft stays hidden from the teacher.
    assert body["version"] is None
    # Office permissions: teacher cannot open the studio; coordinator cannot publish.
    assert client.get("/api/v1/timetables/versions").status_code == 403
    _as(client, org, "timetable_coordinator")
    assert client.post(f"/api/v1/timetables/versions/{base['version_id']}/publish").status_code == 403


def test_student_enrolled_checks_that_section_only(client, org):
    base = _bootstrap(org, section_b_capacity=34)
    org_id = org["a"]["id"]
    # Validate the seed-like state: section B is 34 students, lab has 30 seats.
    with owner_conn() as conn:
        programme = conn.execute("SELECT id FROM programme WHERE organization_id = %s", (org_id,)).fetchone()
        intake = conn.execute("SELECT id FROM intake WHERE organization_id = %s", (org_id,)).fetchone()
        app_no = 0
        for section_name, count in (("A", 1), ("B", 1)):
            for _ in range(count):
                app_no += 1
                app = conn.execute(
                    "INSERT INTO application (organization_id, application_no, applicant_name, mobile, date_of_birth, "
                    "programme_id, intake_id, status) VALUES (%s, %s, 'Test Student', '9000000000', '2005-01-01', %s, %s, 'enrolled') RETURNING id",
                    (org_id, f"APP-{uuid4().hex[:8]}", programme["id"], intake["id"]),
                ).fetchone()
                student = conn.execute(
                    "INSERT INTO student (organization_id, student_no, application_id, full_name, date_of_birth, mobile, "
                    "programme_id, intake_id, section_id) VALUES (%s, %s, %s, 'Test Student', '2005-01-01', '9000000000', %s, %s, %s) RETURNING id",
                    (org_id, f"STU-{uuid4().hex[:8]}", app["id"], programme["id"], intake["id"], base["sections"][section_name]),
                ).fetchone()
                conn.execute(
                    "INSERT INTO outbox_event (organization_id, event_type, entity_type, entity_id, payload) "
                    "VALUES (%s, 'student_enrolled', 'student', %s, %s::jsonb)",
                    (org_id, student["id"], __import__("json").dumps({"student_id": str(student["id"])})),
                )
    result = process_enrollment_events()
    assert result["processed"] == 2
    # Section A has 30 seats of capacity (size 30 fits); section B is 34 (lab 30) -> flagged for B only.
    assert result["flagged"] == 1
    with owner_conn() as conn:
        pub = conn.execute(
            "SELECT conflicts FROM timetable_version WHERE id = %s", (base["version_id"],)
        ).fetchone()
        ids = [c["id"] for c in pub["conflicts"]]
        assert f"SECTION_CAPACITY:{base['sections']['B']}" in ids
        assert f"SECTION_CAPACITY:{base['sections']['A']}" not in ids
        draft = conn.execute(
            "SELECT id, status, parent_version_id FROM timetable_version WHERE term_id = %s AND status = 'draft'",
            (base["term_id"],),
        ).fetchone()
        assert draft is not None and str(draft["parent_version_id"]) == base["version_id"]
        # The first check had no pending draft and opened one; the second event reuses it.
        assert result["drafts_created"] == 1
        pending = conn.execute(
            "SELECT count(*) AS n FROM outbox_event WHERE organization_id = %s AND event_type = 'student_enrolled' AND status = 'pending'",
            (org_id,),
        ).fetchone()["n"]
        assert pending == 0
    # Section capacity endpoint shows the numbers.
    _as(client, org, "timetable_coordinator")
    r = client.post(f"/api/v1/timetables/sections/{base['sections']['B']}/capacity-check")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and body["students"] == 34 and body["shortfall"] == 4
    assert "34" in body["message"] and "30" in body["message"]
    r_a = client.post(f"/api/v1/timetables/sections/{base['sections']['A']}/capacity-check")
    assert r_a.status_code == 200 and r_a.json()["ok"] is True


def test_database_rules_tenant_and_permissions(client, org):
    base = _bootstrap(org, section_b_capacity=34)
    org_id = org["a"]["id"]
    org_b = org["b"]["id"]
    s1 = base["slots"][(1, 1)]
    s2 = base["slots"][(1, 2)]
    with owner_conn() as conn:
        version = conn.execute(
            "INSERT INTO timetable_version (organization_id, term_id, version_no, status) VALUES (%s, %s, 90, 'draft') RETURNING id",
            (org_id, base["term_id"]),
        ).fetchone()["id"]

        def add_meeting(section, course, teacher, room, slot, label=None):
            return conn.execute(
                "INSERT INTO meeting (organization_id, version_id, section_id, course_id, teacher_id, room_id, slot_id, group_label) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (org_id, version, section, course, teacher, room, slot, label),
            ).fetchone()["id"]

        def add_slot(meeting_id, section, teacher, room, slot, group_key="*"):
            conn.execute(
                "INSERT INTO meeting_slot (organization_id, version_id, meeting_id, slot_id, section_id, teacher_id, room_id, group_key) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (org_id, version, meeting_id, slot, section, teacher, room, group_key),
            )

        m1 = add_meeting(base["sections"]["A"], base["courses"]["BCA-101"], base["teachers"]["T001"], base["rooms"]["R-101"], s1)
        add_slot(m1, base["sections"]["A"], base["teachers"]["T001"], base["rooms"]["R-101"], s1)

        # (version, slot, teacher) unique.
        m2 = add_meeting(base["sections"]["B"], base["courses"]["BCA-101"], base["teachers"]["T001"], base["rooms"]["R-102"], s2)
        with pytest.raises(psycopg.errors.UniqueViolation) as err:
            with conn.transaction():
                add_slot(m2, base["sections"]["B"], base["teachers"]["T001"], base["rooms"]["R-102"], s1)
        assert "meeting_slot_version_id_slot_id_teacher_id_key" in str(err.value)

        # (version, slot, room) unique.
        m3 = add_meeting(base["sections"]["B"], base["courses"]["BCA-102"], base["teachers"]["T004"], base["rooms"]["R-101"], s2)
        with pytest.raises(psycopg.errors.UniqueViolation) as err:
            with conn.transaction():
                add_slot(m3, base["sections"]["B"], base["teachers"]["T004"], base["rooms"]["R-101"], s1)
        assert "meeting_slot_version_id_slot_id_room_id_key" in str(err.value)

        # (version, slot, section, group) unique.
        m4 = add_meeting(base["sections"]["A"], base["courses"]["BCA-102"], base["teachers"]["T004"], base["rooms"]["R-102"], s2)
        with pytest.raises(psycopg.errors.UniqueViolation) as err:
            with conn.transaction():
                add_slot(m4, base["sections"]["A"], base["teachers"]["T004"], base["rooms"]["R-102"], s1)
        assert "meeting_slot_version_id_slot_id_section_id_group_key" in str(err.value)

        # Whole-section vs own-group check (trigger).
        m5 = add_meeting(base["sections"]["A"], base["courses"]["BCA-102"], base["teachers"]["T004"], base["rooms"]["R-102"], s2, label="A1")
        with pytest.raises(psycopg.errors.UniqueViolation) as err:
            with conn.transaction():
                add_slot(m5, base["sections"]["A"], base["teachers"]["T004"], base["rooms"]["R-102"], s1, group_key="A1")
        assert "meeting_slot_section_scope" in str(err.value) or "already has a meeting" in str(err.value)

        # One published version per term (partial unique index).
        with pytest.raises(psycopg.errors.UniqueViolation):
            with conn.transaction():
                conn.execute(
                    "INSERT INTO timetable_version (organization_id, term_id, version_no, status) VALUES (%s, %s, 91, 'published')",
                    (org_id, base["term_id"]),
                )

    # Tenant isolation: organization B sees no timetable rows of A.
    with app_connection(org_b) as conn:
        assert conn.execute("SELECT count(*) AS n FROM timetable_version").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM meeting").fetchone()["n"] == 0
    # App role cannot delete a version.
    with app_connection(org_id) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("DELETE FROM timetable_version WHERE id = %s", (version,))
    # Cross-tenant API access is a 404.
    _as(client, org, "timetable_coordinator", key="b")
    r = client.get(f"/api/v1/timetables/versions/{base['version_id']}")
    assert r.status_code == 404
