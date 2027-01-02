"""Create the demo organization, one user for each role and the master data.

Usage (from api/, with the virtual environment active):
    python -m app.seed

The seed uses the PRD case study only: Malwa Institute of Technology and Skills.
All demo users share one password, printed at the end. Safe to run again.
"""

import json
from datetime import date

from .db import connection
from .security import hash_password

ORG = {"name": "Malwa Institute of Technology and Skills", "slug": "mit-indore"}
DEFAULT_PASSWORD = "Campus@123"

USERS = [
    ("Ritu Saxena", "ritu.saxena@mit.edu.in", "admissions_officer"),
    ("Dr. Alok Trivedi", "alok.trivedi@mit.edu.in", "registrar"),
    ("Farida Sheikh", "farida.sheikh@mit.edu.in", "accounts_officer"),
    ("Deepak Joshi", "deepak.joshi@mit.edu.in", "finance_head"),
    ("Manoj Patel", "manoj.patel@mit.edu.in", "timetable_coordinator"),
    ("Dr. Meera Iyer", "meera.iyer@mit.edu.in", "head_of_department"),
    ("Dr. Neha Kulkarni", "neha.kulkarni@mit.edu.in", "teacher"),
    ("Sunita Bhide", "sunita.bhide@mit.edu.in", "campus_administrator"),
    ("Vikram Chauhan", "vikram.chauhan@mit.edu.in", "placement_officer"),
    ("Riya Verma", "riya.verma@mit.edu.in", "student"),
    ("Sanjay Kumar Verma", "sanjay.verma@mit.edu.in", "guardian"),
    ("System Administrator", "admin@mit.edu.in", "system_administrator"),
]

PROGRAMMES = [
    ("BCA", "Bachelor of Computer Applications", "Undergraduate", 3),
    ("BBA", "Bachelor of Business Administration", "Undergraduate", 3),
]

# PRD fee example: ₹57,200 = ₹28,600 + ₹14,300 + ₹14,300 (in paise).
BCA_INSTALMENTS = [
    {"sequence": 1, "label": "First instalment", "amount_paise": 2860000, "due_after_days": 0},
    {"sequence": 2, "label": "Second instalment", "amount_paise": 1430000, "due_after_days": 90},
    {"sequence": 3, "label": "Third instalment", "amount_paise": 1430000, "due_after_days": 180},
]

ROOMS = [
    ("R-101", "Classroom 101", 40, "classroom"),
    ("R-102", "Classroom 102", 40, "classroom"),
    ("LAB-1", "Computer Lab 1", 30, "lab"),
    ("LAB-2", "Lab 2", 30, "lab"),
    ("SEM-1", "Seminar Hall", 80, "seminar"),
]

# Timetable (PRD 6.2): days Monday to Friday, six periods, lunch gap after period 3.
TIMETABLE_SLOTS = [
    (1, "09:00", "10:00"),
    (2, "10:00", "11:00"),
    (3, "11:00", "12:00"),
    (4, "13:00", "14:00"),
    (5, "14:00", "15:00"),
    (6, "15:00", "16:00"),
]
# course code -> (kind, weekly hours, session hours, room kind)
COURSE_REQUIREMENTS = {
    "BCA-101": [("theory", 4, 1, "classroom")],
    "BCA-102": [("theory", 3, 1, "classroom")],
    "BCA-103": [("theory", 2, 1, "classroom")],
    "BCA-104": [("theory", 2, 1, "classroom"), ("lab", 2, 2, "lab")],
    "BCA-105": [("theory", 3, 1, "classroom")],
    "BBA-101": [("theory", 4, 1, "classroom")],
    "BBA-102": [("theory", 3, 1, "classroom")],
}

TEACHERS = [
    ("T001", "Dr. Neha Kulkarni", "neha.kulkarni@mit.edu.in", "Computer Applications", 18),
    ("T002", "Dr. Meera Iyer", "meera.iyer@mit.edu.in", "Computer Applications", 18),
    ("T003", "Rajesh Malviya", "rajesh.malviya@mit.edu.in", "Computer Applications", 16),
    ("T004", "Arjun Rao", "arjun.rao@mit.edu.in", "Computer Applications", 18),
    ("T005", "Leela D'Souza", "leela.dsouza@mit.edu.in", "Computer Applications", 18),
]

COURSES = {
    "BCA": [
        ("BCA-101", "Programming in C", 1, 4),
        ("BCA-102", "Mathematics for Computing", 1, 3),
        ("BCA-103", "Communication Skills", 1, 2),
        ("BCA-104", "Databases", 2, 4),
        ("BCA-105", "Cloud Basics", 2, 3),
    ],
    "BBA": [
        ("BBA-101", "Principles of Management", 1, 4),
        ("BBA-102", "Business Economics", 1, 3),
    ],
}

# PRD 6.7 case study: January 2027 term, Computer Applications department.
FACULTY_DEPARTMENT = "Computer Applications"
FACULTY_TERM = ("January 2027", date(2027, 1, 4), date(2027, 5, 15))
FACULTY_QUALIFICATIONS = {
    "T001": ["BCA-101", "BCA-102", "BCA-104"],
    "T004": ["BCA-101", "BCA-102", "BCA-104"],
    "T005": ["BCA-103"],
}
# Existing teaching load: Kulkarni 16 h, Arjun Rao 14 h, Leela D'Souza 4 h (+ 6 other duties = 10).
FACULTY_ASSIGNMENTS = [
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
# Open groups: Section B needs two laboratory groups of 2 hours each.
FACULTY_OPEN_GROUPS = [
    ("BCA-104", "B", "B1", 2),
    ("BCA-104", "B", "B2", 2),
]


def _seed_masters(conn, org_id) -> int:
    created = 0

    def insert(sql: str, args: tuple) -> int:
        nonlocal created
        created += conn.execute(sql, args).rowcount

    programmes: dict[str, object] = {}
    for code, name, level, years in PROGRAMMES:
        insert(
            "INSERT INTO programme (organization_id, code, name, level, duration_years) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (organization_id, code) DO NOTHING",
            (org_id, code, name, level, years),
        )
        row = conn.execute("SELECT id FROM programme WHERE code = %s", (code,)).fetchone()
        programmes[code] = row["id"]

    intakes: dict[str, object] = {}
    for code, programme_id in programmes.items():
        insert(
            "INSERT INTO intake (organization_id, programme_id, name, academic_year, "
            "starts_on, ends_on, capacity) VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (programme_id, name) DO NOTHING",
            (org_id, programme_id, "2026-27 Odd Semester", "2026-27", date(2026, 7, 1), date(2026, 12, 20), 60),
        )
        row = conn.execute(
            "SELECT id FROM intake WHERE programme_id = %s AND name = %s",
            (programme_id, "2026-27 Odd Semester"),
        ).fetchone()
        intakes[code] = row["id"]

    for intake_id in intakes.values():
        for section_name in ("A", "B"):
            insert(
                "INSERT INTO section (organization_id, intake_id, name, capacity) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (intake_id, name) DO NOTHING",
                (org_id, intake_id, section_name, 30),
            )

    for code, name, capacity, kind in ROOMS:
        insert(
            "INSERT INTO room (organization_id, code, name, capacity, kind) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (organization_id, code) DO NOTHING",
            (org_id, code, name, capacity, kind),
        )

    for employee_code, full_name, email, department, limit in TEACHERS:
        user_row = conn.execute("SELECT id FROM app_user WHERE email = %s", (email,)).fetchone()
        insert(
            "INSERT INTO teacher (organization_id, employee_code, full_name, email, user_id, "
            "department, weekly_limit_hours) VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (organization_id, employee_code) DO NOTHING",
            (org_id, employee_code, full_name, email, user_row["id"] if user_row else None, department, limit),
        )

    # The Head of Department (Dr. Meera Iyer) allocates for Computer Applications.
    conn.execute(
        "UPDATE teacher SET department = %s WHERE organization_id = %s AND employee_code = 'T002' "
        "AND department = 'Management Studies'",
        (FACULTY_DEPARTMENT, org_id),
    )

    for code, course_list in COURSES.items():
        for course_code, name, semester, weekly_hours in course_list:
            insert(
                "INSERT INTO course (organization_id, programme_id, code, name, semester, weekly_hours) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (programme_id, code) DO NOTHING",
                (org_id, programmes[code], course_code, name, semester, weekly_hours),
            )

    bca_total = sum(item["amount_paise"] for item in BCA_INSTALMENTS)
    insert(
        "INSERT INTO fee_structure (organization_id, programme_id, intake_id, name, currency, "
        "total_paise, instalments) VALUES (%s, %s, %s, %s, 'INR', %s, %s::jsonb) "
        "ON CONFLICT (programme_id, name) DO NOTHING",
        (
            org_id,
            programmes["BCA"],
            intakes["BCA"],
            "BCA Fee Structure 2026-27",
            bca_total,
            json.dumps(BCA_INSTALMENTS),
        ),
    )

    # PRD 6.4 / AC1: fee heads 62,000, less merit scholarship 10% of tuition 4,800 = 57,200.
    head_rows = {
        "code": "tuition", "label": "Tuition", "amount_paise": 4800000, "refundable": False,
    }
    bca_heads = [
        head_rows,
        {"code": "laboratory", "label": "Laboratory", "amount_paise": 900000, "refundable": False},
        {"code": "examination", "label": "Examination", "amount_paise": 300000, "refundable": False},
        {"code": "library_deposit", "label": "Library deposit (refundable)", "amount_paise": 200000, "refundable": True},
    ]
    bca_scholarship = {"label": "Merit scholarship", "head": "tuition", "percent": 10}
    conn.execute(
        "UPDATE fee_structure SET fee_heads = %s::jsonb, scholarship = %s::jsonb "
        "WHERE organization_id = %s AND name = %s AND fee_heads = '[]'::jsonb",
        (json.dumps(bca_heads), json.dumps(bca_scholarship), org_id, "BCA Fee Structure 2026-27"),
    )

    # One demo bank account for the statement import (PRD 6.4).
    insert(
        "INSERT INTO bank_account (organization_id, name, bank_name, account_number) "
        "VALUES (%s, %s, %s, %s) ON CONFLICT (organization_id, account_number) DO NOTHING",
        (org_id, "Fee Collection Account", "State Bank of India (demo)", "DEMO-FEE-0001"),
    )

    # Approved eligibility rules with a source and a date (PRD 3, 6.1).
    registrar = conn.execute("SELECT id FROM app_user WHERE email = %s", ("alok.trivedi@mit.edu.in",)).fetchone()
    approved_by = registrar["id"] if registrar else None
    source = "Academic Council minutes, 12 June 2026"
    effective = date(2026, 6, 12)
    common_rules = [
        (
            "required_documents",
            "Documents needed",
            "required_documents",
            {"kinds": ["photo", "marksheet_10", "marksheet_12", "id_proof"]},
        ),
        ("min_age", "Minimum age", "min_age_years", 16),
        ("guardian_under_18", "Guardian for minors", "guardian_under_age", 18),
    ]
    marks_rules = {
        "BCA": [("min_marks_bca", "Minimum class 12 marks (BCA)", "min_percentage", 45)],
        "BBA": [("min_marks_bba", "Minimum class 12 marks (BBA)", "min_percentage", 40)],
    }
    for code, programme_id in programmes.items():
        for rule_code, label, rule_type, value in common_rules + marks_rules.get(code, []):
            insert(
                "INSERT INTO eligibility_rule (organization_id, programme_id, code, label, rule_type, value, "
                "source, effective_date, approved_by, approved_at) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, now()) "
                "ON CONFLICT (programme_id, code) DO NOTHING",
                (org_id, programme_id, rule_code, label, rule_type, json.dumps(value), source, effective, approved_by),
            )
    return created


def _seed_faculty(conn, org_id) -> int:
    """PRD 6.7 demo: January 2027 term, qualifications, existing load and open lab groups."""
    created = 0
    term_name, starts_on, ends_on = FACULTY_TERM
    created += conn.execute(
        "INSERT INTO academic_term (organization_id, name, starts_on, ends_on) "
        "VALUES (%s, %s, %s, %s) ON CONFLICT (organization_id, name) DO NOTHING",
        (org_id, term_name, starts_on, ends_on),
    ).rowcount
    term = conn.execute(
        "SELECT id FROM academic_term WHERE organization_id = %s AND name = %s", (org_id, term_name)
    ).fetchone()

    hod = conn.execute("SELECT id FROM app_user WHERE email = %s", ("meera.iyer@mit.edu.in",)).fetchone()
    approved_by = hod["id"] if hod else None

    teachers = {
        str(row["employee_code"]): row["id"]
        for row in conn.execute(
            "SELECT id, employee_code FROM teacher WHERE organization_id = %s", (org_id,)
        ).fetchall()
    }
    courses = {
        str(row["code"]): row["id"]
        for row in conn.execute(
            """
            SELECT c.id, c.code FROM course c JOIN programme p ON p.id = c.programme_id
            WHERE c.organization_id = %s AND p.code = 'BCA'
            """,
            (org_id,),
        ).fetchall()
    }
    sections = {
        str(row["name"]): row["id"]
        for row in conn.execute(
            """
            SELECT s.id, s.name FROM section s
            JOIN intake i ON i.id = s.intake_id
            JOIN programme p ON p.id = i.programme_id
            WHERE s.organization_id = %s AND p.code = 'BCA' AND i.name = '2026-27 Odd Semester'
            """,
            (org_id,),
        ).fetchall()
    }
    if term is None or not teachers or not courses or not sections:
        return created

    # Other duties for Leela D'Souza (Examination cell, 6 h) and one unavailable slot for Dr. Kulkarni.
    conn.execute(
        "UPDATE teacher SET other_duties_hours = 6, other_duties_note = 'Examination cell' "
        "WHERE organization_id = %s AND employee_code = 'T005' AND other_duties_hours = 0 "
        "AND other_duties_note IS NULL",
        (org_id,),
    )
    friday = json.dumps(
        [{"day": "Friday", "from": "14:00", "to": "18:00", "reason_category": "training"}]
    )
    conn.execute(
        "UPDATE teacher SET unavailable = %s::jsonb WHERE organization_id = %s "
        "AND employee_code = 'T001' AND unavailable = '[]'::jsonb",
        (friday, org_id),
    )

    for employee_code, course_codes in FACULTY_QUALIFICATIONS.items():
        teacher_id = teachers.get(employee_code)
        if teacher_id is None:
            continue
        for course_code in course_codes:
            course_id = courses.get(course_code)
            if course_id is None:
                continue
            created += conn.execute(
                "INSERT INTO teacher_qualification "
                "(organization_id, teacher_id, course_id, approved_by, approved_at) "
                "VALUES (%s, %s, %s, %s, now()) ON CONFLICT (teacher_id, course_id) DO NOTHING",
                (org_id, teacher_id, course_id, approved_by),
            ).rowcount

    for employee_code, course_code, section_name, group_label, hours in FACULTY_ASSIGNMENTS:
        teacher_id = teachers.get(employee_code)
        course_id = courses.get(course_code)
        section_id = sections.get(section_name)
        if teacher_id is None or course_id is None or section_id is None:
            continue
        created += conn.execute(
            """
            INSERT INTO teaching_assignment
                (organization_id, term_id, department, course_id, section_id, group_label, hours,
                 teacher_id, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'assigned')
            ON CONFLICT (term_id, course_id, group_label) DO NOTHING
            """,
            (org_id, term["id"], FACULTY_DEPARTMENT, course_id, section_id, group_label, hours, teacher_id),
        ).rowcount

    for course_code, section_name, group_label, hours in FACULTY_OPEN_GROUPS:
        course_id = courses.get(course_code)
        section_id = sections.get(section_name)
        if course_id is None or section_id is None:
            continue
        created += conn.execute(
            """
            INSERT INTO teaching_assignment
                (organization_id, term_id, department, course_id, section_id, group_label, hours, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'open')
            ON CONFLICT (term_id, course_id, group_label) DO NOTHING
            """,
            (org_id, term["id"], FACULTY_DEPARTMENT, course_id, section_id, group_label, hours),
        ).rowcount
    return created


def _seed_timetable(conn, org_id) -> int:
    """PRD 6.2 demo: slots, course requirements, published version 3 and draft version 4.

    Section B has 34 students and the largest lab has 30 seats, so version 3
    (published) and version 4 (draft) both show one ROOM_CAPACITY conflict.
    """
    from .timetable_engine import check_hard_rules, generate_schedule
    from .timetable import _insert_meeting, _meeting_dicts, _planned_from_assignments, _snapshot

    created = 0
    # Lab 2 (30 seats): section B of BCA has 34 students (PRD AC1 demo).
    for code, name, capacity, kind in ROOMS:
        created += conn.execute(
            "INSERT INTO room (organization_id, code, name, capacity, kind) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (organization_id, code) DO NOTHING",
            (org_id, code, name, capacity, kind),
        ).rowcount
    conn.execute(
        """
        UPDATE section s SET capacity = 34
        FROM intake i JOIN programme p ON p.id = i.programme_id
        WHERE s.intake_id = i.id AND s.organization_id = %s AND s.name = 'B' AND s.capacity = 30
          AND p.code = 'BCA' AND i.name = '2026-27 Odd Semester'
        """,
        (org_id,),
    )

    for day_of_week, day_name in enumerate(("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"), start=1):
        for period, start_time, end_time in TIMETABLE_SLOTS:
            created += conn.execute(
                "INSERT INTO time_slot (organization_id, day_of_week, day_name, period, start_time, end_time) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (organization_id, day_of_week, period) DO NOTHING",
                (org_id, day_of_week, day_name, period, start_time, end_time),
            ).rowcount

    courses = {
        str(r["code"]): r["id"]
        for r in conn.execute("SELECT id, code FROM course WHERE organization_id = %s", (org_id,)).fetchall()
    }
    for course_code, reqs in COURSE_REQUIREMENTS.items():
        course_id = courses.get(course_code)
        if course_id is None:
            continue
        for kind, weekly, session, room_kind in reqs:
            created += conn.execute(
                "INSERT INTO course_requirement (organization_id, course_id, kind, weekly_hours, session_hours, room_kind) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (course_id, kind) DO NOTHING",
                (org_id, course_id, kind, weekly, session, room_kind),
            ).rowcount

    term = conn.execute(
        "SELECT id FROM academic_term WHERE organization_id = %s AND name = %s", (org_id, FACULTY_TERM[0])
    ).fetchone()
    if term is None:
        return created
    has_version = conn.execute(
        "SELECT 1 FROM timetable_version WHERE organization_id = %s AND term_id = %s LIMIT 1", (org_id, term["id"])
    ).fetchone()
    if has_version is not None:
        return created

    snap = _snapshot(conn, org_id, str(term["id"]))
    planned = _planned_from_assignments(conn, snap, str(term["id"]))
    if not planned:
        return created
    result = generate_schedule(planned, snap, locked=[], reference=None)
    if result["unplaced"]:
        return created

    registrar = conn.execute("SELECT id FROM app_user WHERE email = %s", ("alok.trivedi@mit.edu.in",)).fetchone()
    published_by = registrar["id"] if registrar else None
    publisher = conn.execute("SELECT id FROM app_user WHERE email = %s", ("manoj.patel@mit.edu.in",)).fetchone()
    coordinator = publisher["id"] if publisher else None
    v3 = conn.execute(
        "INSERT INTO timetable_version (organization_id, term_id, version_no, status, submitted_by, submitted_at, "
        "approved_by, approved_at, published_by, published_at, created_by, updated_by) "
        "VALUES (%s, %s, 3, 'published', %s, now() - interval '2 days', %s, now() - interval '1 day', %s, now(), %s, %s) RETURNING id",
        (org_id, term["id"], coordinator, published_by, published_by, coordinator, coordinator),
    ).fetchone()
    for m in result["meetings"]:
        _insert_meeting(conn, org_id, str(v3["id"]), m, coordinator)
    saved = _meeting_dicts(conn, org_id, str(v3["id"]))
    conflicts = check_hard_rules(saved, snap)
    conn.execute(
        "UPDATE timetable_version SET conflicts = %s::jsonb WHERE id = %s",
        (json.dumps(conflicts, default=str), v3["id"]),
    )
    v4 = conn.execute(
        "INSERT INTO timetable_version (organization_id, term_id, version_no, status, parent_version_id, created_by, updated_by) "
        "VALUES (%s, %s, 4, 'draft', %s, %s, %s) RETURNING id",
        (org_id, term["id"], v3["id"], coordinator, coordinator),
    ).fetchone()
    for m in saved:
        _insert_meeting(conn, org_id, str(v4["id"]), m, coordinator)
    conn.execute(
        "UPDATE timetable_version SET conflicts = %s::jsonb WHERE id = %s",
        (json.dumps(conflicts, default=str), v4["id"]),
    )
    created += 2
    return created


PARENTCONNECT_TOPICS = [
    ("fees", "Fees", "Fee reminders and receipts", False),
    ("timetable", "Timetable", "Timetable changes and room changes", False),
    ("attendance", "Attendance", "Attendance alerts", False),
    ("exams", "Examinations", "Examination notices", False),
    ("general", "General", "General announcements", False),
    ("emergency", "Urgent safety", "Safety and urgent notices (legal duty)", True),
]
# code, name, topic, title, body (least information: no amounts, placeholders only)
PARENTCONNECT_TEMPLATES = [
    ("FEE-DUE-01", "Fee reminder", "fees", "Fee instalment due",
     "Dear guardian of {student_name}, a fee instalment is due. Please sign in to the parent portal for details."),
    ("TT-CHANGE-02", "Timetable change", "timetable", "Timetable change",
     "Dear guardian of {student_name}, the timetable has changed. Please sign in to the parent portal to see the new timetable."),
    ("ATT-01", "Attendance alert", "attendance", "Attendance alert",
     "Dear guardian of {student_name}, please check the attendance record in the parent portal."),
    ("EXAM-01", "Examination notice", "exams", "Examination notice",
     "Dear guardian of {student_name}, a new examination notice is in the parent portal."),
    ("GEN-01", "General notice", "general", "New message",
     "Dear guardian of {student_name}, there is a new message from {institution} in the parent portal."),
    ("URGENT-SAFETY-01", "Urgent safety notice", "emergency", "Please contact the office",
     "Dear guardian of {student_name}, please contact the institution office now."),
]


def _seed_case_study(conn, org_id) -> int:
    """PRD case study end to end: Riya Verma from enquiry to enrolled student.

    Enquiry -> application -> verified documents -> recommended -> offer and
    seat hold -> fee plan (₹57,200 = 28,600 + 14,300 + 14,300) -> accepted ->
    first instalment paid (payment, allocation, receipt) -> student STU-2026-0001
    in Section A -> guardian link and consent -> ParentConnect topics and
    approved English templates. Safe to run again: every step checks first.
    """
    created = 0
    for code, name, description, legal_duty in PARENTCONNECT_TOPICS:
        created += conn.execute(
            "INSERT INTO notice_topic (organization_id, code, name, description, legal_duty) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (organization_id, code) DO NOTHING",
            (org_id, code, name, description, legal_duty),
        ).rowcount
    registrar = conn.execute("SELECT id FROM app_user WHERE email = %s", ("alok.trivedi@mit.edu.in",)).fetchone()
    approved_by = registrar["id"] if registrar else None
    officer = conn.execute("SELECT id FROM app_user WHERE email = %s", ("ritu.saxena@mit.edu.in",)).fetchone()
    officer_id = officer["id"] if officer else None
    for code, name, topic, title, body in PARENTCONNECT_TEMPLATES:
        exists = conn.execute(
            "SELECT 1 FROM notice_template WHERE organization_id = %s AND code = %s LIMIT 1", (org_id, code)
        ).fetchone()
        if exists is not None:
            continue
        created += conn.execute(
            "INSERT INTO notice_template (organization_id, code, name, topic, language, version_no, title, body, "
            "status, approved_by, approved_at) VALUES (%s, %s, %s, %s, 'en', 1, %s, %s, 'approved', %s, now())",
            (org_id, code, name, topic, title, body, approved_by),
        ).rowcount

    # Riya Verma (student user) and Sanjay Kumar Verma (guardian user), PRD case study.
    student_user = conn.execute("SELECT id FROM app_user WHERE email = %s", ("riya.verma@mit.edu.in",)).fetchone()
    guardian_user = conn.execute("SELECT id FROM app_user WHERE email = %s", ("sanjay.verma@mit.edu.in",)).fetchone()
    if student_user is None or guardian_user is None:
        return created
    programme = conn.execute("SELECT id FROM programme WHERE organization_id = %s AND code = 'BCA'", (org_id,)).fetchone()
    intake = conn.execute(
        "SELECT id FROM intake WHERE organization_id = %s AND programme_id = %s AND name = '2026-27 Odd Semester'",
        (org_id, programme["id"] if programme else None),
    ).fetchone()
    section = conn.execute(
        "SELECT id FROM section WHERE organization_id = %s AND intake_id = %s AND name = 'A'",
        (org_id, intake["id"] if intake else None),
    ).fetchone()
    fee_structure = conn.execute(
        "SELECT * FROM fee_structure WHERE organization_id = %s AND name = 'BCA Fee Structure 2026-27'", (org_id,)
    ).fetchone()
    if programme is None or intake is None or section is None or fee_structure is None:
        return created

    # 1. Enquiry.
    enquiry = conn.execute(
        "SELECT id FROM enquiry WHERE organization_id = %s AND enquiry_no = 'ENQ-2026-0001'", (org_id,)
    ).fetchone()
    if enquiry is None:
        enquiry = conn.execute(
            "INSERT INTO enquiry (organization_id, enquiry_no, full_name, mobile, email, date_of_birth, programme_id, "
            "intake_id, source, notes, status) VALUES (%s, 'ENQ-2026-0001', 'Riya Verma', '9826012345', "
            "'riya.verma@mit.edu.in', '2009-06-14', %s, %s, 'public_form', 'Case study enquiry', 'converted') RETURNING id",
            (org_id, programme["id"], intake["id"]),
        ).fetchone()
        created += 1

    # 2. Application, already taken through recommend, offer, accept and enrol.
    app_row = conn.execute(
        "SELECT id, status FROM application WHERE organization_id = %s AND application_no = 'APP-2026-0187'", (org_id,)
    ).fetchone()
    if app_row is None:
        app_row = conn.execute(
            "INSERT INTO application (organization_id, application_no, enquiry_id, applicant_name, mobile, email, "
            "date_of_birth, programme_id, intake_id, guardian_name, guardian_mobile, guardian_email, status, "
            "recommended_at, recommended_by, approved_at, approved_by, accepted_at, enrolled_at, created_by, updated_by) "
            "VALUES (%s, 'APP-2026-0187', %s, 'Riya Verma', '9826012345', 'riya.verma@mit.edu.in', '2009-06-14', %s, %s, "
            "'Sanjay Kumar Verma', '9826098765', 'sanjay.verma@mit.edu.in', 'enrolled', "
            "now() - interval '20 days', %s, now() - interval '18 days', %s, now() - interval '10 days', now() - interval '9 days', "
            "%s, %s) RETURNING id",
            (org_id, enquiry["id"], programme["id"], intake["id"], officer_id, approved_by, officer_id, officer_id),
        ).fetchone()
        created += 1
    else:
        created += conn.execute(
            "UPDATE application SET enquiry_id = COALESCE(enquiry_id, %s), "
            "recommended_at = COALESCE(recommended_at, now() - interval '20 days'), "
            "recommended_by = COALESCE(recommended_by, %s), approved_at = COALESCE(approved_at, now() - interval '18 days'), "
            "approved_by = COALESCE(approved_by, %s), accepted_at = COALESCE(accepted_at, now() - interval '10 days') "
            "WHERE id = %s AND (enquiry_id IS NULL OR recommended_at IS NULL OR approved_at IS NULL OR accepted_at IS NULL)",
            (enquiry["id"], officer_id, approved_by, app_row["id"]),
        ).rowcount
    conn.execute(
        "UPDATE enquiry SET status = 'converted', converted_application_id = %s WHERE id = %s "
        "AND (status <> 'converted' OR converted_application_id IS NULL)",
        (app_row["id"], enquiry["id"]),
    )

    # 3. Checklist: all four documents verified.
    for kind, label in (
        ("photo", "Passport photo"),
        ("marksheet_10", "Class 10 marksheet"),
        ("marksheet_12", "Class 12 marksheet"),
        ("id_proof", "Identity proof"),
    ):
        created += conn.execute(
            "INSERT INTO application_document (organization_id, application_id, kind, label, status, file_name, "
            "mime_type, size_bytes, verified_at, verified_by, created_by, updated_by) "
            "VALUES (%s, %s, %s, %s, 'verified', %s, 'application/pdf', 24576, now() - interval '19 days', %s, %s, %s) "
            "ON CONFLICT (application_id, kind) DO NOTHING",
            (org_id, app_row["id"], kind, label, f"{kind}.pdf", officer_id, officer_id, officer_id),
        ).rowcount

    # 4. Offer and seat hold.
    offer = conn.execute("SELECT id FROM offer WHERE application_id = %s", (app_row["id"],)).fetchone()
    if offer is None:
        offer = conn.execute(
            "INSERT INTO offer (organization_id, application_id, programme_id, intake_id, status, offered_by, offered_at, "
            "expires_at, accepted_at) VALUES (%s, %s, %s, %s, 'accepted', %s, now() - interval '18 days', "
            "now() - interval '11 days', now() - interval '10 days') RETURNING id",
            (org_id, app_row["id"], programme["id"], intake["id"], approved_by),
        ).fetchone()
        created += 1
    hold = conn.execute("SELECT id FROM seat_hold WHERE application_id = %s", (app_row["id"],)).fetchone()
    if hold is None:
        conn.execute(
            "INSERT INTO seat_hold (organization_id, application_id, intake_id, offer_id, status, expires_at, released_at, "
            "release_reason) VALUES (%s, %s, %s, %s, 'converted', now() - interval '11 days', now() - interval '10 days', "
            "'Offer accepted; the seat became the student record')",
            (org_id, app_row["id"], intake["id"], offer["id"]),
        )
        created += 1

    # 5. Student record in Section A.
    student = conn.execute(
        "SELECT id, section_id, user_id FROM student WHERE organization_id = %s AND application_id = %s",
        (org_id, app_row["id"]),
    ).fetchone()
    if student is None:
        student = conn.execute(
            "INSERT INTO student (organization_id, student_no, user_id, application_id, full_name, date_of_birth, email, "
            "mobile, guardian_name, guardian_mobile, guardian_email, programme_id, intake_id, section_id) "
            "VALUES (%s, 'STU-2026-0001', %s, %s, 'Riya Verma', '2009-06-14', 'riya.verma@mit.edu.in', '9826012345', "
            "'Sanjay Kumar Verma', '9826098765', 'sanjay.verma@mit.edu.in', %s, %s, %s) RETURNING id, section_id, user_id",
            (org_id, student_user["id"], app_row["id"], programme["id"], intake["id"], section["id"]),
        ).fetchone()
        created += 1
    else:
        created += conn.execute(
            "UPDATE student SET section_id = COALESCE(section_id, %s), user_id = COALESCE(user_id, %s) "
            "WHERE id = %s AND (section_id IS NULL OR user_id IS NULL)",
            (section["id"], student_user["id"], student["id"]),
        ).rowcount

    # 6. Fee plan ₹57,200 = 28,600 + 14,300 + 14,300.
    plan = conn.execute("SELECT id FROM fee_plan WHERE application_id = %s", (app_row["id"],)).fetchone()
    if plan is None:
        plan = conn.execute(
            "INSERT INTO fee_plan (organization_id, application_id, student_id, fee_structure_id, name, currency, total_paise, "
            "fee_heads, scholarship_paise) VALUES (%s, %s, %s, %s, %s, 'INR', %s, %s::jsonb, %s) RETURNING id",
            (
                org_id, app_row["id"], student["id"], fee_structure["id"], fee_structure["name"],
                fee_structure["total_paise"], json.dumps(fee_structure["fee_heads"] or []), 480000,
            ),
        ).fetchone()
        created += 1
    existing_sequences = {
        int(r["sequence"])
        for r in conn.execute("SELECT sequence FROM fee_plan_instalment WHERE fee_plan_id = %s", (plan["id"],)).fetchall()
    }
    for item in fee_structure["instalments"] or []:
        if int(item["sequence"]) in existing_sequences:
            continue
        conn.execute(
            "INSERT INTO fee_plan_instalment (organization_id, fee_plan_id, sequence, label, amount_paise, due_on) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (org_id, plan["id"], item["sequence"], item["label"], item["amount_paise"],
             date.today() + __import__("datetime").timedelta(days=int(item.get("due_after_days", 0)) + 14)),
        )
        created += 1
    instalments = conn.execute(
        "SELECT * FROM fee_plan_instalment WHERE fee_plan_id = %s ORDER BY sequence", (plan["id"],)
    ).fetchall()
    first = instalments[0] if instalments else None

    # 7. First instalment paid: payment, receipt and allocation.
    bank_account = conn.execute(
        "SELECT id FROM bank_account WHERE organization_id = %s ORDER BY created_at LIMIT 1", (org_id,)
    ).fetchone()
    payment = conn.execute(
        "SELECT id FROM payment WHERE organization_id = %s AND bank_reference = 'CASE-STUDY-001'", (org_id,)
    ).fetchone()
    if payment is None and first is not None and bank_account is not None:
        payment = conn.execute(
            "INSERT INTO payment (organization_id, bank_account_id, value_date, direction, amount_paise, bank_reference, "
            "narration, status, match_formula, match_score) "
            "VALUES (%s, %s, %s, 'credit', %s, 'CASE-STUDY-001', 'UPI fee payment for Riya Verma (STU-2026-0001)', "
            "'matched', 'match-1.2', 100) RETURNING id",
            (org_id, bank_account["id"], date.today(), int(first["amount_paise"])),
        ).fetchone()
        created += 1
    if payment is not None and first is not None:
        receipt = conn.execute("SELECT id FROM receipt WHERE payment_id = %s", (payment["id"],)).fetchone()
        if receipt is None:
            year = date.today().year
            count = conn.execute(
                "SELECT count(*) AS n FROM receipt WHERE organization_id = %s AND receipt_no LIKE %s",
                (org_id, f"RCT-{year}-%"),
            ).fetchone()["n"]
            receipt = conn.execute(
                "INSERT INTO receipt (organization_id, receipt_no, payment_id, student_id, amount_paise, issued_on, note) "
                "VALUES (%s, %s, %s, %s, %s, %s, 'First instalment (case study seed)') RETURNING id",
                (org_id, f"RCT-{year}-{count + 1:04d}", payment["id"], student["id"], int(first["amount_paise"]), date.today()),
            ).fetchone()
            created += 1
        allocation = conn.execute(
            "SELECT id FROM payment_allocation WHERE payment_id = %s AND instalment_id = %s AND status = 'active'",
            (payment["id"], first["id"]),
        ).fetchone()
        if allocation is None:
            conn.execute(
                "INSERT INTO payment_allocation (organization_id, payment_id, instalment_id, student_id, receipt_id, kind, "
                "amount_paise, formula_version) VALUES (%s, %s, %s, %s, %s, 'instalment', %s, 'match-1.2')",
                (org_id, payment["id"], first["id"], student["id"], receipt["id"], int(first["amount_paise"])),
            )
            created += 1
        prepared = conn.execute(
            "UPDATE fee_plan_instalment SET paid_paise = %s, paid_at = now(), payment_reference = 'CASE-STUDY-001', "
            "status = 'paid', version = version + 1 WHERE id = %s AND paid_paise = 0",
            (int(first["amount_paise"]), first["id"]),
        ).rowcount
        created += prepared

    # 8. Guardian, verified link and consent history rows.
    guardian = conn.execute(
        "INSERT INTO guardian (organization_id, full_name, mobile, email, user_id) "
        "VALUES (%s, 'Sanjay Kumar Verma', '9826098765', 'sanjay.verma@mit.edu.in', %s) "
        "ON CONFLICT (organization_id, mobile) DO UPDATE SET full_name = EXCLUDED.full_name, "
        "user_id = COALESCE(guardian.user_id, EXCLUDED.user_id) RETURNING id",
        (org_id, guardian_user["id"]),
    ).fetchone()
    link = conn.execute(
        "SELECT id FROM guardian_link WHERE student_id = %s AND guardian_id = %s", (student["id"], guardian["id"])
    ).fetchone()
    if link is None:
        link = conn.execute(
            "INSERT INTO guardian_link (organization_id, student_id, guardian_id, status, verified_at, verified_by) "
            "VALUES (%s, %s, %s, 'verified', now(), %s) RETURNING id",
            (org_id, student["id"], guardian["id"], approved_by),
        ).fetchone()
        created += 1
    for topic, granted in (("fees", True), ("timetable", True), ("attendance", False), ("general", False)):
        exists = conn.execute(
            "SELECT 1 FROM guardian_consent WHERE link_id = %s AND topic = %s LIMIT 1", (link["id"], topic)
        ).fetchone()
        if exists is not None:
            continue
        conn.execute(
            "INSERT INTO guardian_consent (organization_id, link_id, topic, granted, note) "
            "VALUES (%s, %s, %s, %s, 'Seeded for the demo')",
            (org_id, link["id"], topic, granted),
        )
        created += 1
    return created


def run() -> None:
    with connection() as conn:
        org = conn.execute(
            """
            INSERT INTO organization (name, slug) VALUES (%s, %s)
            ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name
            RETURNING id
            """,
            (ORG["name"], ORG["slug"]),
        ).fetchone()
        created = 0
        for full_name, email, role in USERS:
            exists = conn.execute("SELECT id FROM app_user WHERE email = %s", (email,)).fetchone()
            if exists:
                continue
            conn.execute(
                """
                INSERT INTO app_user (organization_id, email, full_name, password_hash, role_code)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (org["id"], email, full_name, hash_password(DEFAULT_PASSWORD), role),
            )
            created += 1
        masters_created = _seed_masters(conn, org["id"])
        faculty_created = _seed_faculty(conn, org["id"])
        timetable_created = _seed_timetable(conn, org["id"])
        case_study_created = _seed_case_study(conn, org["id"])
    print(f"organization ready: {ORG['name']}")
    print(f"users created: {created}")
    print(f"master rows created: {masters_created}")
    print(f"faculty rows created: {faculty_created}")
    print(f"timetable rows created: {timetable_created}")
    print(f"case study rows created: {case_study_created}")
    if created:
        print(f"demo password for all users: {DEFAULT_PASSWORD}")


if __name__ == "__main__":
    run()
