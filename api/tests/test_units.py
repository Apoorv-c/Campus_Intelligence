"""Checkpoint 10 unit tests: seats, fee plan instalments, match points, overlap,
timetable checks and load (PRD Section 17 unit tests).

The bigger pure-function checks live in the module tests (match score in
test_finance.py, hard/soft rules and capacity in test_timetable.py, proposal
rule in test_faculty.py). These short tests pin the small rules directly.
"""

from datetime import date

from app.admissions import _seats
from app.db import app_connection
from app.finance import decide_auto, score_instalment
from app.masters import _convert_instalments
from app.timetable_engine import _loads, _teacher_allowed, capacity_check, check_hard_rules

from .conftest import owner_conn
from .test_timetable import _m, _mini_snapshot


def test_seat_count_formula_is_capacity_minus_enrolled_minus_holds(org):
    with owner_conn() as conn:
        programme = conn.execute(
            "INSERT INTO programme (organization_id, code, name, level, duration_years) "
            "VALUES (%s, 'BCA', 'Bachelor of Computer Applications', 'Undergraduate', 3) RETURNING id",
            (org["a"]["id"],),
        ).fetchone()
        intake = conn.execute(
            "INSERT INTO intake (organization_id, programme_id, name, academic_year, starts_on, ends_on, capacity) "
            "VALUES (%s, %s, '2026-27 Odd Semester', '2026-27', '2026-07-01', '2026-12-20', 60) RETURNING id",
            (org["a"]["id"], programme["id"]),
        ).fetchone()
    with app_connection(org["a"]["id"]) as conn:
        assert _seats(conn, str(intake["id"])) == {"capacity": 60, "enrolled": 0, "holds": 0, "free": 60}
    with owner_conn() as conn:
        conn.execute("UPDATE intake SET capacity = 30 WHERE id = %s", (intake["id"],))
    with app_connection(org["a"]["id"]) as conn:
        seats = _seats(conn, str(intake["id"]))
    assert seats["free"] == seats["capacity"] - seats["enrolled"] - seats["holds"] == 30


def test_fee_plan_instalments_add_up_to_the_total():
    instalments = _convert_instalments(
        [
            {"label": "First instalment", "amount_paise": 2860000, "due_after_days": 0},
            {"label": "Second instalment", "amount_paise": 1430000, "due_after_days": 90},
            {"label": "Third instalment", "amount_paise": 1430000, "due_after_days": 180},
        ]
    )
    assert [i["amount_paise"] for i in instalments] == [2860000, 1430000, 1430000]
    assert [i["sequence"] for i in instalments] == [1, 2, 3]
    assert sum(i["amount_paise"] for i in instalments) == 5720000


def test_match_points_for_an_uncertain_payment():
    riya = {
        "amount_paise": 2860000, "paid_paise": 0, "waived_paise": 0, "due_on": date.today(),
        "application_no": "APP-2026-0187", "student_no": "STU-26-0001",
        "student_name": "Riya Verma", "guardian_name": "Sanjay Kumar Verma",
    }
    scored = score_instalment(
        payment_amount_paise=2860000,
        narration="UPI-SANJAY K VERMA-COLLEGE FEE",
        value_date=date.today(),
        instalment=riya,
        total_due_paise=5720000,
    )
    assert scored["score"] == 68
    assert scored["reasons"] == {"amount": 40, "reference": 0, "name": 18, "date": 10}
    assert decide_auto([{"score": 68, "student_id": "riya"}]) is None
    assert decide_auto([{"score": 90, "student_id": "a"}, {"score": 80, "student_id": "b"}]) is None
    assert decide_auto([{"score": 90, "student_id": "a"}, {"score": 75, "student_id": "b"}]) is not None


def test_overlap_rules_for_teacher_room_and_groups():
    snap = _mini_snapshot()
    teacher = [_m("m1"), _m("m2", teacher_id="t1", room_id="r2", section_id="sec2")]
    assert {c["code"] for c in check_hard_rules(teacher, snap)} >= {"TEACHER_CLASH"}
    room = [_m("m1"), _m("m2", teacher_id="t3", course_id="c2", section_id="sec2", room_id="r1")]
    assert {c["code"] for c in check_hard_rules(room, snap)} >= {"ROOM_CLASH"}
    # Two groups of the same section may run at the same time.
    groups = [
        _m("g1", group_label="A1", slot_id="s2", slot_ids=["s2"], room_id="r1"),
        _m("g2", group_label="A2", teacher_id="t3", course_id="c2", slot_id="s2", slot_ids=["s2"], room_id="r2"),
    ]
    assert "SECTION_CLASH" not in {c["code"] for c in check_hard_rules(groups, snap)}
    # A whole-section meeting and a group meeting of that section may not.
    mixed = [
        _m("g1", slot_id="s3", slot_ids=["s3"], room_id="r1"),
        _m("g2", group_label="A1", teacher_id="t3", course_id="c2", slot_id="s3", slot_ids=["s3"], room_id="r2"),
    ]
    assert "SECTION_CLASH" in {c["code"] for c in check_hard_rules(mixed, snap)}


def test_timetable_checks_capacity_and_load():
    snap = _mini_snapshot()
    error = capacity_check([{"room_kind": "lab", "students": 34}], snap["rooms"])
    assert error["message"] == "Laboratory hours needed: 34. Available: 30."

    work = [
        _m("L1", teacher_id="t1", section_id="sec1", slot_id="s1", slot_ids=["s1"]),
        _m("L2", teacher_id="t1", section_id="sec2", slot_id="s2", slot_ids=["s2"]),
    ]
    assert _loads(work, snap) == {"t1": 2}

    # Load counts teaching hours plus other duties; extra hours raise the limit.
    tight = _mini_snapshot()
    tight["teachers"]["t1"]["weekly_limit_hours"] = 3
    tight["teachers"]["t1"]["other_duties_hours"] = 2
    assert "TEACHER_LOAD" in {c["code"] for c in check_hard_rules(work, tight)}
    tight["teachers"]["t1"]["extra_hours"] = 2
    assert "TEACHER_LOAD" not in {c["code"] for c in check_hard_rules(work, tight)}
    assert _teacher_allowed({"weekly_limit_hours": 18}, 2) == 20
