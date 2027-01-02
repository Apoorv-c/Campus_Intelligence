"""Checkpoint 10: end-to-end test, Riya Verma from enquiry to published timetable.

One flow in one organization (PRD Section 18.1):
public masters -> enquiry -> application -> document upload and verify ->
recommend -> registrar offer with seat hold and fee plan (57,200) -> accept
with the first instalment -> student record -> section -> bank statement
import and automatic match for the second instalment (receipt) -> timetable
generate, submit, approve, publish -> teacher sees the published timetable ->
audit history shows who did what and when.
"""

from datetime import date, timedelta

import pytest

from app.config import settings

from .conftest import owner_conn
from .test_admissions import DOC_TEXT, RIYA, _as, _bootstrap, _upload
from .test_finance import _credit_row, _import
from .test_timetable import SLOTS


@pytest.fixture(autouse=True)
def _isolated_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "ai_provider", "mock")


def test_riya_from_enquiry_to_published_timetable(client, org):
    org_id = org["a"]["id"]
    teacher_user_id = org["a"]["users"]["teacher"]["id"]
    today = date.today()

    # 1. Masters and rules through the API (Admissions bootstrap).
    ids = _bootstrap(client, org)
    programme_id, intake_id = ids["programme_id"], ids["intake_id"]

    # 2. Timetable and finance master rows for the same programme and intake.
    with owner_conn() as conn:
        section_id = str(
            conn.execute(
                "INSERT INTO section (organization_id, intake_id, name, capacity) VALUES (%s, %s, 'A', 40) RETURNING id",
                (org_id, intake_id),
            ).fetchone()["id"]
        )
        term_id = str(
            conn.execute(
                "INSERT INTO academic_term (organization_id, name, starts_on, ends_on) VALUES (%s, 'January 2027', %s, %s) RETURNING id",
                (org_id, today - timedelta(days=10), today + timedelta(days=120)),
            ).fetchone()["id"]
        )
        for code, name, capacity, kind in (
            ("R-101", "Classroom 101", 40, "classroom"),
            ("R-102", "Classroom 102", 40, "classroom"),
        ):
            conn.execute(
                "INSERT INTO room (organization_id, code, name, capacity, kind) VALUES (%s, %s, %s, %s, %s)",
                (org_id, code, name, capacity, kind),
            )
        for day, day_name, period, start, end in SLOTS:
            conn.execute(
                "INSERT INTO time_slot (organization_id, day_of_week, day_name, period, start_time, end_time) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (org_id, day, day_name, period, start, end),
            )
        course_id = conn.execute(
            "INSERT INTO course (organization_id, programme_id, code, name, semester, weekly_hours) "
            "VALUES (%s, %s, 'BCA-101', 'Programming in C', 1, 4) RETURNING id",
            (org_id, programme_id),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO course_requirement (organization_id, course_id, kind, weekly_hours, session_hours, room_kind) "
            "VALUES (%s, %s, 'theory', 4, 1, 'classroom')",
            (org_id, course_id),
        )
        teacher_id = conn.execute(
            "INSERT INTO teacher (organization_id, employee_code, full_name, department, weekly_limit_hours, user_id) "
            "VALUES (%s, 'T001', 'Dr. Neha Kulkarni', 'Computer Applications', 18, %s) RETURNING id",
            (org_id, teacher_user_id),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO teacher_qualification (organization_id, teacher_id, course_id, approved_at) "
            "VALUES (%s, %s, %s, now())",
            (org_id, teacher_id, course_id),
        )
        conn.execute(
            "INSERT INTO teaching_assignment "
            "(organization_id, term_id, department, course_id, section_id, group_label, hours, teacher_id, status) "
            "VALUES (%s, %s, 'Computer Applications', %s, %s, 'A', 4, %s, 'assigned')",
            (org_id, term_id, course_id, section_id, teacher_id),
        )
        bank_account_id = str(
            conn.execute(
                "INSERT INTO bank_account (organization_id, name, bank_name, account_number) "
                "VALUES (%s, 'Fee Collection Account', 'State Bank of India (demo)', 'DEMO-E2E-0001') RETURNING id",
                (org_id,),
            ).fetchone()["id"]
        )

    # 3. Enquiry -> application.
    _as(client, org, "admissions_officer")
    enquiry = client.post(
        "/api/v1/admissions/enquiries",
        json={
            "full_name": RIYA["applicant_name"],
            "mobile": RIYA["mobile"],
            "date_of_birth": RIYA["date_of_birth"],
            "programme_id": programme_id,
            "intake_id": intake_id,
            "source": "walk_in",
        },
    )
    assert enquiry.status_code == 201, enquiry.text
    converted = client.post(
        f"/api/v1/admissions/enquiries/{enquiry.json()['item']['id']}/convert",
        json={
            "intake_id": intake_id,
            "marks_percentage": RIYA["marks_percentage"],
            "guardian_name": RIYA["guardian_name"],
            "guardian_mobile": RIYA["guardian_mobile"],
        },
    )
    assert converted.status_code == 201, converted.text
    application_id = converted.json()["item"]["id"]
    application_no = converted.json()["item"]["application_no"]
    assert converted.json()["item"]["status"] == "submitted"

    # 4. Documents: upload, AI suggestion beside the marksheet, verify all four.
    _as(client, org, "admissions_officer")
    detail = client.get(f"/api/v1/admissions/applications/{application_id}").json()
    for doc in detail["documents"]:
        assert _upload(client, application_id, doc["id"]).status_code == 200
        if doc["kind"] == "marksheet_12":
            suggest = client.post(
                f"/api/v1/admissions/applications/{application_id}/documents/{doc['id']}/suggest",
                json={"document_text": DOC_TEXT},
            )
            assert suggest.status_code == 200, suggest.text
            assert suggest.json()["suggestion_only"] is True
        verified = client.post(f"/api/v1/admissions/applications/{application_id}/documents/{doc['id']}/verify")
        assert verified.status_code == 200, verified.text

    # 5. Recommend, then the registrar makes the offer (seat hold + fee plan).
    recommended = client.post(f"/api/v1/admissions/applications/{application_id}/recommend")
    assert recommended.status_code == 200, recommended.text
    assert recommended.json()["item"]["status"] == "recommended"
    _as(client, org, "registrar")
    offered = client.post(f"/api/v1/admissions/applications/{application_id}/approve")
    assert offered.status_code == 200, offered.text
    assert offered.json()["item"]["status"] == "offered"
    plan = offered.json()["fee_plan"]
    assert plan["total_paise"] == 5720000
    assert [i["amount_paise"] for i in plan["instalments"]] == [2860000, 1430000, 1430000]

    # 6. Accept with the first instalment paid -> student record and section.
    _as(client, org, "admissions_officer")
    accepted = client.post(
        f"/api/v1/admissions/applications/{application_id}/accept",
        json={"first_instalment_paid": True, "payment_reference": "UPI-REF-E2E-001"},
    )
    assert accepted.status_code == 200, accepted.text
    student = accepted.json()["student"]
    assert student["student_no"] == "STU-26-0001"
    student_id = student["id"]
    assert accepted.json()["fee_plan"]["instalments"][0]["status"] == "paid"
    with owner_conn() as conn:
        conn.execute("UPDATE student SET section_id = %s WHERE id = %s", (section_id, student_id))

    # 7. Second instalment through the bank statement: auto match and receipt.
    _as(client, org, "accounts_officer")
    fin_ids = {"org_id": org_id, "bank_account_id": bank_account_id}
    row = _credit_row("14300.00", "634412098871", f"UPI-SANJAY K VERMA-{application_no}-COLLEGE FEE")
    statement = _import(client, fin_ids, [row])
    assert statement.status_code == 201, statement.text
    assert statement.json()["new"] == 1
    # The second instalment is due in 90 days, so the score is 88 and the officer matches it.
    payment = client.get("/api/v1/payments?status=unmatched").json()["items"][0]
    candidates = client.get(f"/api/v1/payments/{payment['id']}/candidates").json()
    assert candidates["candidates"][0]["name"] == "Riya Verma"
    assert candidates["candidates"][0]["score"] == 88
    allocated = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={"student_id": student_id, "note": "Application number in the narration"},
        headers={"Idempotency-Key": "e2e-second-instalment"},
    )
    assert allocated.status_code == 200, allocated.text
    receipt_no = allocated.json()["receipt_no"]
    assert receipt_no.startswith(f"RCT-{today.year}-")
    receipts = client.get("/api/v1/receipts").json()["items"]
    assert len(receipts) == 1 and receipts[0]["receipt_no"] == receipt_no
    ledger = client.get(f"/api/v1/finance/students/{student_id}/ledger").json()
    # The ledger counts bank allocations (14,300). Instalment 1 was paid at acceptance.
    assert ledger["summary"]["paid_paise"] == 1430000
    assert ledger["summary"]["due_paise"] == 1430000
    first, second, third = ledger["plan"]["instalments"]
    assert [i["status"] for i in ledger["plan"]["instalments"]] == ["paid", "paid", "due"]
    assert first["paid_paise"] == 2860000 and first["payment_reference"] == "UPI-REF-E2E-001"
    assert second["paid_paise"] == 1430000 and second["payment_reference"] == "634412098871"
    assert third["paid_paise"] == 0

    # 8. Timetable: generate, check, submit, approve, publish.
    _as(client, org, "timetable_coordinator")
    draft = client.post("/api/v1/timetables/versions", json={"term_id": term_id})
    assert draft.status_code == 201, draft.text
    version_id = draft.json()["version"]["id"]
    generated = client.post(f"/api/v1/timetables/versions/{version_id}/generate")
    assert generated.status_code == 200, generated.text
    assert generated.json()["hard_conflicts"] == 0
    submitted = client.post(f"/api/v1/timetables/versions/{version_id}/submit")
    assert submitted.status_code == 200, submitted.text
    _as(client, org, "registrar")
    approved = client.post(f"/api/v1/timetables/versions/{version_id}/approve")
    assert approved.status_code == 200, approved.text
    published = client.post(f"/api/v1/timetables/versions/{version_id}/publish")
    assert published.status_code == 200, published.text

    # 9. The teacher sees the published timetable; nothing is a draft.
    _as(client, org, "teacher")
    mine = client.get("/api/v1/timetables/me")
    assert mine.status_code == 200, mine.text
    body = mine.json()
    assert body["version"]["status"] == "published"
    assert body["meetings"], "the teacher should see the BCA-101 meetings"
    assert all(m["course_code"] == "BCA-101" for m in body["meetings"])

    # 10. Audit history: who did what and when, newest first.
    _as(client, org, "system_administrator")
    history = client.get("/api/v1/audit", params={"page_size": 100})
    assert history.status_code == 200, history.text
    items = history.json()["items"]
    actions = {i["action"] for i in items}
    for expected in (
        "admissions.enquiry.created",
        "admissions.application.created",
        "admissions.document.verified",
        "admissions.application.recommended",
        "admissions.application.approved",
        "admissions.application.enrolled",
        "finance.payment.allocated",
    ):
        assert expected in actions, f"missing audit action {expected}"
    enrolled = next(i for i in items if i["action"] == "admissions.application.enrolled")
    assert enrolled["actor_role"] == "admissions_officer"
    assert enrolled["actor_name"]
    assert enrolled["created_at"]
    assert enrolled["summary"]
