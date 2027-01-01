"""Checkpoint 8 tests: ParentConnect (CI-M3, CI-S6, PRD 6.3, AC1 to AC4, T-07, T-10).

Covers: pure rules (recipient reasons, quiet hours AC4, weekly cap, least
information text, reply length); AC1 preview counts 29 to send and 5 not sent
with reasons; AC2 consent withdrawn after the preview gives skipped_consent
and no email; T-10; AC3 another student's page is 404; guardian link unique and
verified; consent history rows; templates versioned and approved; quiet hours
and scheduler; more than 100 recipients and urgent notices need the registrar
and a second person (403 SELF_APPROVAL); weekly limit of 3 normal messages with
one summary; 18th birthday pause; wrong number block and task; guardian portal
(fees, receipts PDF, notices, reply, change what I receive); staff conversations;
delivery report CSV with masked contacts; roles and tenant isolation.
"""

import json
import os
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pytest

from app.db import app_connection
from app.mail import provider
from app.parentconnect import apply_birthday_pauses, send_notices
from app.parentconnect_engine import (
    check_template_body,
    evaluate_recipients,
    mask_email,
    mask_mobile,
    quiet_hours_send_at,
    reply_error,
    weekly_allows,
)

from .conftest import TEST_PASSWORD, owner_conn

TOPICS = [
    ("fees", "Fees", "Fee reminders", False),
    ("timetable", "Timetable", "Timetable changes", False),
    ("attendance", "Attendance", "Attendance alerts", False),
    ("exams", "Examinations", "Examination notices", False),
    ("general", "General", "General announcements", False),
    ("emergency", "Urgent safety", "Safety notices", True),
]
FEE_BODY = "Dear guardian of {student_name}, a fee instalment is due. Please sign in to the parent portal for details."
TT_BODY = "Dear guardian of {student_name}, the timetable has changed. Please sign in to the parent portal."


def _login(client, email: str, password: str = TEST_PASSWORD) -> None:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text


def _as(client, org, role: str, key: str = "a") -> None:
    client.post("/api/v1/auth/logout")
    _login(client, org[key]["users"][role]["email"])


def _bootstrap(org, key: str = "a", students: int = 2) -> dict:
    org_id = org[key]["id"]
    guardian_user = org[key]["users"]["guardian"]["id"]
    student_user = org[key]["users"]["student"]["id"]
    with owner_conn() as conn:
        programme = conn.execute(
            "INSERT INTO programme (organization_id, code, name, level, duration_years) "
            "VALUES (%s, 'BCA', 'Bachelor of Computer Applications', 'Undergraduate', 3) RETURNING id",
            (org_id,),
        ).fetchone()["id"]
        intake = conn.execute(
            "INSERT INTO intake (organization_id, programme_id, name, academic_year, starts_on, ends_on, capacity) "
            "VALUES (%s, %s, '2026-27 Odd Semester', '2026-27', '2026-07-01', '2026-12-20', 60) RETURNING id",
            (org_id, programme),
        ).fetchone()["id"]
        section = conn.execute(
            "INSERT INTO section (organization_id, intake_id, name, capacity) VALUES (%s, %s, 'B', 34) RETURNING id",
            (org_id, intake),
        ).fetchone()["id"]
        for code, name, description, legal in TOPICS:
            conn.execute(
                "INSERT INTO notice_topic (organization_id, code, name, description, legal_duty) VALUES (%s, %s, %s, %s, %s)",
                (org_id, code, name, description, legal),
            )
        template = conn.execute(
            "INSERT INTO notice_template (organization_id, code, name, topic, language, version_no, title, body, status, approved_by, approved_at) "
            "VALUES (%s, 'FEE-DUE-01', 'Fee reminder', 'fees', 'en', 1, 'Fee instalment due', %s, 'approved', %s, now()) RETURNING id",
            (org_id, FEE_BODY, org[key]["users"]["registrar"]["id"]),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO notice_template (organization_id, code, name, topic, language, version_no, title, body, status, approved_by, approved_at) "
            "VALUES (%s, 'TT-CHANGE-02', 'Timetable change', 'timetable', 'en', 1, 'Timetable change', %s, 'approved', %s, now())",
            (org_id, TT_BODY, org[key]["users"]["registrar"]["id"]),
        )
        student_ids = []
        for index in range(students):
            app_row = conn.execute(
                "INSERT INTO application (organization_id, application_no, applicant_name, mobile, date_of_birth, programme_id, intake_id, status) "
                "VALUES (%s, %s, %s, '9000000000', '2010-06-15', %s, %s, 'enrolled') RETURNING id",
                (org_id, f"APP-{index}-{uuid4().hex[:6]}", f"Student {index:02d}", programme, intake),
            ).fetchone()["id"]
            sid = conn.execute(
                "INSERT INTO student (organization_id, student_no, application_id, full_name, date_of_birth, mobile, email, "
                "programme_id, intake_id, section_id, user_id) VALUES (%s, %s, %s, %s, '2010-06-15', '9000000000', %s, %s, %s, %s, %s) RETURNING id",
                (org_id, f"STU-{index:04d}", app_row, f"Student {index:02d}", f"student{index}@test.local", programme, intake, section,
                 student_user if index == 0 else None),
            ).fetchone()["id"]
            student_ids.append(str(sid))
    return {
        "org_id": org_id,
        "programme_id": str(programme),
        "intake_id": str(intake),
        "section_id": str(section),
        "students": student_ids,
        "guardian_user_id": str(guardian_user),
        "student_user_id": str(student_user),
        "template_id": str(template),
        "key": key,
    }


def _add_guardian(org, base: dict, name: str, mobile: str, email: str | None, user_id: str | None = None) -> str:
    with owner_conn() as conn:
        return str(
            conn.execute(
                "INSERT INTO guardian (organization_id, full_name, mobile, email, user_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (base["org_id"], name, mobile, email, user_id),
            ).fetchone()["id"]
        )


def _link(base: dict, student_id: str, guardian_id: str, status: str = "verified", consents: dict | None = None, verified_by=None) -> str:
    with owner_conn() as conn:
        link_id = conn.execute(
            "INSERT INTO guardian_link (organization_id, student_id, guardian_id, status, verified_at, verified_by) "
            "VALUES (%s, %s, %s, %s, CASE WHEN %s = 'verified' THEN now() ELSE NULL END, %s) RETURNING id",
            (base["org_id"], student_id, guardian_id, status, status, verified_by),
        ).fetchone()["id"]
        for topic, granted in (consents or {}).items():
            conn.execute(
                "INSERT INTO guardian_consent (organization_id, link_id, topic, granted) VALUES (%s, %s, %s, %s)",
                (base["org_id"], link_id, topic, granted),
            )
    return str(link_id)


def _notice(client, base: dict, topic: str = "fees", urgency: str = "normal") -> dict:
    template = base["template_id"]
    if topic != "fees":
        with owner_conn() as conn:
            template = str(
                conn.execute(
                    "SELECT id FROM notice_template WHERE code = 'TT-CHANGE-02' AND organization_id = %s", (base["org_id"],)
                ).fetchone()["id"]
            )
    r = client.post(
        "/api/v1/parentconnect/notices",
        json={"topic": topic, "template_id": template, "urgency": urgency, "audience": {"section_id": base["section_id"]}},
    )
    assert r.status_code == 201, r.text
    return r.json()["item"]


# ---------- pure engine ----------


def test_engine_recipients_quiet_hours_and_text():
    students = [{"student_id": f"s{i}", "full_name": f"Student {i}"} for i in range(34)]
    links = []
    guardians = {}
    consents = {}
    # 29 permitted guardians, 3 without consent, 2 links not verified.
    for i in range(34):
        gid = f"g{i}"
        guardians[gid] = {"id": gid, "full_name": f"Guardian {i}", "email": f"g{i}@test.local", "preferred_language": "en", "status": "active", "user_id": f"u{i}"}
        if i < 29:
            status, consents[(f"l{i}", "fees")] = "verified", True
        elif i < 32:
            status, consents[(f"l{i}", "fees")] = "verified", False
        else:
            status = "pending"
        links.append({"id": f"l{i}", "student_id": f"s{i}", "guardian_id": gid, "status": status})
    result = evaluate_recipients(students, links, guardians, consents, "fees")
    # AC1: 34 students, 29 permitted guardians: 29 to send and 5 not sent with reasons.
    assert result["counts"]["to_send"] == 29
    assert result["counts"]["not_sent"] == 5
    assert result["counts"]["reasons"] == {"link_unverified": 2, "no_consent": 3}
    assert result["counts"]["students"] == 34
    reasons = {r["reason"] for r in result["not_sent"]}
    assert reasons == {"no_consent", "link_unverified"}

    # Paused (18th birthday) and blocked contacts are not sent.
    paused = evaluate_recipients(
        [{"student_id": "s0", "full_name": "A"}],
        [{"id": "l0", "student_id": "s0", "guardian_id": "g0", "status": "paused"}],
        {"g0": {"full_name": "G", "status": "active", "user_id": "u"}},
        {},
        "fees",
    )
    assert paused["counts"]["reasons"] == {"link_paused": 1}
    blocked = evaluate_recipients(
        [{"student_id": "s0", "full_name": "A"}],
        [{"id": "l0", "student_id": "s0", "guardian_id": "g0", "status": "verified"}],
        {"g0": {"full_name": "G", "status": "blocked", "user_id": "u"}},
        {("l0", "fees"): True},
        "fees",
    )
    assert blocked["counts"]["reasons"] == {"guardian_blocked": 1}

    # AC4: quiet hours 20:00 to 08:00 -> next day 08:00 for a normal notice.
    evening = datetime(2027, 1, 5, 21, 30)
    assert quiet_hours_send_at(evening) == datetime(2027, 1, 6, 8, 0)
    assert quiet_hours_send_at(datetime(2027, 1, 5, 7, 15)) == datetime(2027, 1, 5, 8, 0)
    assert quiet_hours_send_at(datetime(2027, 1, 5, 10, 0)) == datetime(2027, 1, 5, 10, 0)
    assert quiet_hours_send_at(evening, "urgent") == evening

    # Weekly limit: 3 normal messages a week, more go into one summary.
    assert weekly_allows(0) and weekly_allows(2)
    assert not weekly_allows(3)

    # Least information: no amounts, no long numbers, only known placeholders.
    assert check_template_body(FEE_BODY) is None
    assert "amount" in check_template_body("Dear guardian, pay Rs. 28600 now.").lower()
    assert "placeholder" in check_template_body("Dear {unknown}, hello there.").lower()

    assert mask_email("sanjay.verma@mit.edu.in") == "s***@mit.edu.in"
    assert mask_mobile("9826098765") == "98******65"
    assert reply_error("hi") is None
    assert "at most 1000" in reply_error("x" * 1001)


# ---------- AC1, AC2 and T-10 ----------


def test_ac1_preview_and_ac2_consent_withdrawn(client, org):
    base = _bootstrap(org, students=34)
    org_id = base["org_id"]
    winner = org["a"]["users"]["timetable_coordinator"]["id"]
    # 29 permitted guardians, 3 without consent, 2 links not verified.
    permitted_guardian = None
    permitted_link = None
    for i in range(34):
        gid = _add_guardian(org, base, f"Guardian {i:02d}", f"98000{i:05d}", f"g{i:02d}@test.local")
        if i < 29:
            link_id = _link(base, base["students"][i], gid, "verified", {"fees": True}, verified_by=winner)
            if i == 0:
                permitted_guardian, permitted_link = gid, link_id
        elif i < 32:
            _link(base, base["students"][i], gid, "verified", {"fees": False}, verified_by=winner)
        else:
            _link(base, base["students"][i], gid, "pending")
    _as(client, org, "admissions_officer")
    notice = _notice(client, base)
    preview = client.post(f"/api/v1/parentconnect/notices/{notice['id']}/preview")
    assert preview.status_code == 200, preview.text
    body = preview.json()
    # AC1: 29 to send and 5 not sent, with reasons.
    assert body["to_send"] == 29 and body["not_sent"] == 5
    assert body["counts"]["reasons"] == {"link_unverified": 2, "no_consent": 3}
    assert body["counts"]["students"] == 34 and body["students_portal"] == 34
    assert len(body["samples"]) > 0 and "Student" in body["samples"][0]["text"]
    assert "34" in str(body["counts"]) or body["students_portal"] == 34

    # Send: queues 29 emails and portal cards; the text has no amount.
    sent = client.post(f"/api/v1/parentconnect/notices/{notice['id']}/send")
    assert sent.status_code == 200, sent.text
    result = sent.json()
    assert result["counts"]["email_queued"] == 29
    assert result["counts"]["portal"] == 0  # these guardians have no portal login
    assert result["counts"]["students_portal"] == 34
    with owner_conn() as conn:
        bodies = [r["body"] for r in conn.execute("SELECT body FROM notice_delivery WHERE notice_id = %s", (notice["id"],)).fetchall()]
    assert all("Rs" not in b and "INR" not in b and "₹" not in b for b in bodies)

    # AC2 / T-10: one guardian withdraws consent after the preview.
    withdraw = client.post(
        f"/api/v1/parentconnect/notices/{notice['id']}/preview"
    )  # notice is queued now: preview is refused, which is fine
    assert withdraw.status_code == 409
    consent = client.post(
        f"/api/v1/parentconnect/links/{permitted_link}/consents", json={"topic": "fees", "granted": False, "note": "Opted out"}
    )
    assert consent.status_code == 200, consent.text
    # Run the worker at a time after the quiet-hours schedule.
    worker_now = datetime.now(timezone.utc) + timedelta(days=1)
    outcome = send_notices(now=worker_now, org_id=org_id)
    assert outcome["processed"] == 29
    assert outcome["sent"] == 28 and outcome["skipped"] == 1
    with owner_conn() as conn:
        skipped = conn.execute(
            "SELECT status, reason FROM notice_delivery WHERE notice_id = %s AND guardian_id = %s AND channel = 'email'",
            (notice["id"], permitted_guardian),
        ).fetchone()
        assert skipped["status"] == "skipped_consent"
        assert "Consent withdrawn" in skipped["reason"]
        caught = conn.execute("SELECT count(*) AS n FROM email_catcher WHERE organization_id = %s", (org_id,)).fetchone()["n"]
        assert caught == 28
        notice_row = conn.execute("SELECT status FROM notice WHERE id = %s", (notice["id"],)).fetchone()
        assert notice_row["status"] == "partially_sent"
    # Consent history keeps both rows.
    history = client.get(f"/api/v1/parentconnect/guardians/{permitted_guardian}/consents").json()
    fees_history = [h for h in history["links"][0]["history"] if h["topic"] == "fees"]
    assert [h["granted"] for h in fees_history] == [False, True]
    assert history["links"][0]["current"]["fees"] is False


# ---------- quiet hours, large audience, urgent second person ----------


def test_quiet_hours_and_approval_rules(client, org):
    base = _bootstrap(org, students=1)
    gid = _add_guardian(org, base, "Asha Rao", "9811111111", "asha@test.local")
    _link(base, base["students"][0], gid, "verified", {"fees": True})
    _as(client, org, "admissions_officer")
    notice = _notice(client, base)
    sent = client.post(f"/api/v1/parentconnect/notices/{notice['id']}/send")
    assert sent.status_code == 200, sent.text
    body = sent.json()
    scheduled = body["scheduled_for"]
    assert scheduled is not None
    parsed = datetime.fromisoformat(scheduled)
    now = datetime.now(timezone.utc)
    expected = quiet_hours_send_at(now)
    assert abs((parsed - expected).total_seconds()) < 120
    if body["quiet_hours"]:
        assert parsed.hour == 8 and parsed.minute == 0
        assert "Quiet hours" in body["message"]

    # Urgent notice needs a second person (approval by the registrar).
    urgent = _notice(client, base, urgency="urgent")
    r = client.post(f"/api/v1/parentconnect/notices/{urgent['id']}/send")
    assert r.status_code == 200
    urgent_body = r.json()
    assert urgent_body["status"] == "awaiting_approval" and urgent_body["needs_approval"] is True
    assert any("second person" in reason for reason in urgent_body["approval_reasons"])
    # The officer cannot approve (no permission).
    assert client.post(f"/api/v1/parentconnect/notices/{urgent['id']}/approve").status_code == 403
    # A registrar who prepared the notice cannot approve it (403 SELF_APPROVAL).
    registrar_id = org["a"]["users"]["registrar"]["id"]
    with owner_conn() as conn:
        conn.execute("UPDATE notice SET requested_by = %s WHERE id = %s", (registrar_id, urgent["id"]))
    _as(client, org, "registrar")
    self_approval = client.post(f"/api/v1/parentconnect/notices/{urgent['id']}/approve")
    assert self_approval.status_code == 403 and self_approval.json()["error"]["code"] == "SELF_APPROVAL"
    # Another registrar approving works: put requested_by back to the officer.
    with owner_conn() as conn:
        conn.execute("UPDATE notice SET requested_by = %s WHERE id = %s", (org["a"]["users"]["admissions_officer"]["id"], urgent["id"]))
    approved = client.post(f"/api/v1/parentconnect/notices/{urgent['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] in ("queued", "sent")
    assert approved.json()["item"]["approved_by"] == str(registrar_id)


def test_large_audience_needs_approval(client, org):
    base = _bootstrap(org, students=101)
    gid = _add_guardian(org, base, "Bulk Guardian", "9822222222", "bulk@test.local")
    with owner_conn() as conn:
        link = conn.execute(
            "INSERT INTO guardian_link (organization_id, student_id, guardian_id, status, verified_at) "
            "VALUES (%s, %s, %s, 'verified', now()) RETURNING id",
            (base["org_id"], base["students"][0], gid),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO guardian_consent (organization_id, link_id, topic, granted) VALUES (%s, %s, 'fees', true)",
            (base["org_id"], link),
        )
        for index in range(1, 101):
            other = conn.execute(
                "INSERT INTO guardian (organization_id, full_name, mobile, email) VALUES (%s, %s, %s, %s) RETURNING id",
                (base["org_id"], f"G {index}", f"98300{index:05d}", f"bulk{index}@test.local"),
            ).fetchone()["id"]
            other_link = conn.execute(
                "INSERT INTO guardian_link (organization_id, student_id, guardian_id, status, verified_at) "
                "VALUES (%s, %s, %s, 'verified', now()) RETURNING id",
                (base["org_id"], base["students"][index], other),
            ).fetchone()["id"]
            conn.execute(
                "INSERT INTO guardian_consent (organization_id, link_id, topic, granted) VALUES (%s, %s, 'fees', true)",
                (base["org_id"], other_link),
            )
    _as(client, org, "admissions_officer")
    notice = _notice(client, base)
    preview = client.post(f"/api/v1/parentconnect/notices/{notice['id']}/preview").json()
    assert preview["to_send"] == 101 and preview["needs_approval"] is True
    assert any("100" in reason for reason in preview["approval_reasons"])
    sent = client.post(f"/api/v1/parentconnect/notices/{notice['id']}/send")
    assert sent.status_code == 200
    body = sent.json()
    assert body["status"] == "awaiting_approval"
    assert "needs the registrar's approval" in body["message"]
    with owner_conn() as conn:
        assert conn.execute("SELECT status FROM notice WHERE id = %s", (notice["id"],)).fetchone()["status"] == "awaiting_approval"
        count = conn.execute("SELECT count(*) AS n FROM notice_delivery WHERE notice_id = %s", (notice["id"],)).fetchone()["n"]
        assert count == 0  # nothing goes out before approval


# ---------- weekly limit and summary ----------


def test_weekly_limit_combines_into_summary(client, org):
    base = _bootstrap(org, students=1)
    gid = _add_guardian(org, base, "Meena Shah", "9844444444", "meena@test.local")
    _link(base, base["students"][0], gid, "verified", {"fees": True, "timetable": True})
    _as(client, org, "admissions_officer")
    worker_now = datetime.now(timezone.utc) + timedelta(days=1)
    for index in range(3):
        notice = _notice(client, base)
        sent = client.post(f"/api/v1/parentconnect/notices/{notice['id']}/send")
        assert sent.status_code == 200 and sent.json()["counts"]["email_queued"] == 1
        send_notices(now=worker_now, org_id=base["org_id"])
    # Fourth normal notice in the same week: combined into one summary.
    fourth = _notice(client, base, topic="timetable")
    sent = client.post(f"/api/v1/parentconnect/notices/{fourth['id']}/send")
    assert sent.status_code == 200, sent.text
    assert sent.json()["counts"]["combined"] == 1
    assert sent.json()["counts"]["email_queued"] == 0
    detail = client.get(f"/api/v1/parentconnect/notices/{fourth['id']}").json()
    statuses = {d["status"] for d in detail["deliveries"] if d["guardian_id"] == gid}
    assert "combined_summary" in statuses
    with owner_conn() as conn:
        summary = conn.execute(
            "SELECT * FROM notice WHERE organization_id = %s AND is_summary = true", (base["org_id"],)
        ).fetchone()
        assert summary is not None
        rows = conn.execute("SELECT channel, status FROM notice_delivery WHERE notice_id = %s", (summary["id"],)).fetchall()
        assert {r["channel"] for r in rows} == {"portal", "email"}


# ---------- AC3 portal, reply, consent, receipts ----------


def test_ac3_portal_cards_reply_and_cross_student_404(client, org):
    base = _bootstrap(org, students=2)
    org_id = base["org_id"]
    gid = _add_guardian(org, base, "Sanjay Kumar Verma", "9826098765", "sanjay.verma@test.local", base["guardian_user_id"])
    _link(base, base["students"][0], gid, "verified", {"fees": True, "timetable": True})
    # Fee plan, paid first instalment and one receipt for the linked student.
    with owner_conn() as conn:
        structure = conn.execute(
            "INSERT INTO fee_structure (organization_id, programme_id, name, total_paise, instalments) "
            "VALUES (%s, %s, 'BCA Fee 2026-27', 5720000, '[]'::jsonb) RETURNING id",
            (org_id, base["programme_id"]),
        ).fetchone()["id"]
        app_row = conn.execute("SELECT application_id FROM student WHERE id = %s", (base["students"][0],)).fetchone()["application_id"]
        plan = conn.execute(
            "INSERT INTO fee_plan (organization_id, application_id, student_id, fee_structure_id, name, currency, total_paise) "
            "VALUES (%s, %s, %s, %s, 'BCA Fee 2026-27', 'INR', 5720000) RETURNING id",
            (org_id, app_row, base["students"][0], structure),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO fee_plan_instalment (organization_id, fee_plan_id, sequence, label, amount_paise, paid_paise, due_on, status) "
            "VALUES (%s, %s, 1, 'First instalment', 2860000, 2860000, CURRENT_DATE - 20, 'paid'), "
            "(%s, %s, 2, 'Second instalment', 2860000, 0, CURRENT_DATE + 10, 'due')",
            (org_id, plan, org_id, plan),
        )
        bank = conn.execute(
            "INSERT INTO bank_account (organization_id, name, bank_name, account_number) VALUES (%s, 'Fee Collection', 'SBI', 'DEMO-1') RETURNING id",
            (org_id,),
        ).fetchone()["id"]
        payment = conn.execute(
            "INSERT INTO payment (organization_id, bank_account_id, value_date, direction, amount_paise, bank_reference, status) "
            "VALUES (%s, %s, CURRENT_DATE, 'credit', 2860000, 'REF-1', 'matched') RETURNING id",
            (org_id, bank),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO receipt (organization_id, receipt_no, payment_id, student_id, amount_paise) VALUES (%s, 'RCT-2026-1129', %s, %s, 2860000)",
            (org_id, payment, base["students"][0]),
        )

    _as(client, org, "guardian")
    portal = client.get("/api/v1/parentconnect/portal")
    assert portal.status_code == 200, portal.text
    data = portal.json()
    assert [c["full_name"] for c in data["children"]] == ["Student 00"]
    assert data["student"]["full_name"] == "Student 00"
    cards = data["cards"]
    assert cards["fees"]["outstanding_paise"] == 2860000
    assert cards["fees"]["next_due"]["label"] == "Second instalment"
    assert cards["fees"]["next_due"]["amount_paise"] == 2860000
    assert cards["fees"]["pay_online"] is False and cards["fees"]["payment_instructions"]["reference"]
    assert len(cards["receipts"]) == 1 and cards["receipts"][0]["receipt_no"] == "RCT-2026-1129"
    assert data["message"] == "No new messages"
    assert len(data["consents"]) == 6

    # Open receipt PDF.
    receipt_url = cards["receipts"][0]["url"]
    pdf = client.get(receipt_url)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    # AC3: another student's page returns 404.
    other = client.get(f"/api/v1/parentconnect/portal?student_id={base['students'][1]}")
    assert other.status_code == 404
    assert client.post("/api/v1/parentconnect/portal/consent", json={"student_id": base["students"][1], "topic": "fees", "granted": True}).status_code == 404
    assert client.post("/api/v1/parentconnect/portal/reply", json={"student_id": base["students"][1], "body": "Hello"}).status_code == 404

    # Change what I receive: consent history gets a new row.
    consent = client.post("/api/v1/parentconnect/portal/consent", json={"student_id": base["students"][0], "topic": "attendance", "granted": True})
    assert consent.status_code == 200
    assert consent.json()["message"] == "Your choice is saved. You can change it at any time"
    lang = client.post("/api/v1/parentconnect/portal/language", json={"language": "hi"})
    assert lang.status_code == 200

    # Reply up to 1,000 characters; long reply is refused.
    too_long = client.post("/api/v1/parentconnect/portal/reply", json={"student_id": base["students"][0], "body": "x" * 1001})
    assert too_long.status_code == 422
    reply = client.post(
        "/api/v1/parentconnect/portal/reply",
        json={"student_id": base["students"][0], "body": "Please check my fee payment. Thank you."},
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["office"] == "accounts"
    conversation_id = reply.json()["conversation_id"]
    mine = client.get("/api/v1/parentconnect/portal/conversations").json()["items"]
    assert len(mine) == 1 and mine[0]["messages"][0]["sender"] == "guardian"
    # Another guardian's conversation id is not visible (404 through role check below).

    # Staff sees the conversation, answers on time and closes it.
    _as(client, org, "admissions_officer")
    conversations = client.get("/api/v1/parentconnect/conversations?office=accounts").json()["items"]
    assert len(conversations) == 1 and conversations[0]["due_at"] is not None
    staff_reply = client.post(f"/api/v1/parentconnect/conversations/{conversation_id}/reply", json={"body": "We checked your payment. Thank you."})
    assert staff_reply.status_code == 200
    closed = client.post(f"/api/v1/parentconnect/conversations/{conversation_id}/close")
    assert closed.status_code == 200
    assert client.post(f"/api/v1/parentconnect/conversations/{conversation_id}/close").status_code == 409
    # History for the staff view shows the guardian consent changes.
    consents = client.get(f"/api/v1/parentconnect/guardians/{gid}/consents").json()
    topics = consents["links"][0]["current"]
    assert topics["attendance"] is True and topics["fees"] is True

    # Guardian gets the staff reply in their portal thread.
    _as(client, org, "guardian")
    thread = client.get(f"/api/v1/parentconnect/portal/conversations/{conversation_id}").json()["item"]
    assert [m["sender"] for m in thread["messages"]] == ["guardian", "staff"]


def test_portal_notices_and_receipt_guard(client, org):
    base = _bootstrap(org, students=1)
    gid = _add_guardian(org, base, "Sanjay", "9826098765", "sanjay@test.local", base["guardian_user_id"])
    _link(base, base["students"][0], gid, "verified", {"fees": True})
    _as(client, org, "admissions_officer")
    notice = _notice(client, base)
    sent = client.post(f"/api/v1/parentconnect/notices/{notice['id']}/send")
    assert sent.status_code == 200
    # Staff notice detail shows masks, not the full email.
    detail = client.get(f"/api/v1/parentconnect/notices/{notice['id']}").json()
    email_rows = [d for d in detail["deliveries"] if d["channel"] == "email"]
    assert any(d["contact_masked"].endswith("@test.local") and "***" in d["contact_masked"] for d in email_rows)
    # Delivery report CSV has masked contacts.
    csv_resp = client.get("/api/v1/parentconnect/notices.csv")
    assert csv_resp.status_code == 200
    assert "s***@test.local" in csv_resp.text and "sanjay@test.local" not in csv_resp.text
    # Guardian portal shows the notice.
    _as(client, org, "guardian")
    portal = client.get("/api/v1/parentconnect/portal").json()
    assert len(portal["cards"]["notices"]) == 1
    assert portal["cards"]["notices"][0]["title"] == "Fee instalment due"
    assert "Student 00" in portal["cards"]["notices"][0]["body"]


# ---------- 18th birthday, wrong number, templates ----------


def test_birthday_pause_and_wrong_number_block(client, org):
    base = _bootstrap(org, students=1)
    org_id = base["org_id"]
    gid = _add_guardian(org, base, "Old Guardian", "9855555555", "old@test.local")
    link = _link(base, base["students"][0], gid, "verified", {"fees": True})
    # Student turns 18 today.
    with owner_conn() as conn:
        conn.execute("UPDATE student SET date_of_birth = %s WHERE id = %s", (date.today() - timedelta(days=18 * 365 + 5), base["students"][0]))
        paused = apply_birthday_pauses(conn, today=date.today(), org_id=org_id)
        assert paused == 1
        row = conn.execute("SELECT status, pause_reason FROM guardian_link WHERE id = %s", (link,)).fetchone()
        assert row["status"] == "paused" and "18" in row["pause_reason"]
    _as(client, org, "admissions_officer")
    notice = _notice(client, base)
    preview = client.post(f"/api/v1/parentconnect/notices/{notice['id']}/preview").json()
    assert preview["to_send"] == 0
    assert preview["counts"]["reasons"] == {"link_paused": 1}

    # Wrong number report: block stops messages and opens a task.
    second = _bootstrap(org, key="b", students=1)
    gid2 = _add_guardian(org, second, "Wrong Number", "9866666666", "wrong@test.local")
    _link(second, second["students"][0], gid2, "verified", {"fees": True})
    _as(client, org, "admissions_officer", key="b")
    notice2 = _notice(client, second)
    assert client.post(f"/api/v1/parentconnect/notices/{notice2['id']}/send").status_code == 200
    blocked = client.post(f"/api/v1/parentconnect/guardians/{gid2}/block", json={"reason": "Wrong number"})
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["item"]["status"] == "blocked" and blocked.json()["task_id"]
    assert client.post(f"/api/v1/parentconnect/guardians/{gid2}/block").status_code == 409
    with owner_conn() as conn:
        pending = conn.execute(
            "SELECT count(*) AS n FROM notice_delivery WHERE guardian_id = %s AND status IN ('pending','scheduled','email_delayed')", (gid2,)
        ).fetchone()["n"]
        assert pending == 0
        task = conn.execute("SELECT status FROM guardian_task WHERE guardian_id = %s", (gid2,)).fetchone()
        assert task["status"] == "open"
    assert client.post(f"/api/v1/parentconnect/tasks/{blocked.json()['task_id']}/done").status_code == 200
    assert client.post(f"/api/v1/parentconnect/tasks/{blocked.json()['task_id']}/done").status_code == 409


def test_templates_versioned_approved_and_links(client, org):
    base = _bootstrap(org, students=2)
    _as(client, org, "admissions_officer")
    # Least information check on new templates.
    bad = client.post(
        "/api/v1/parentconnect/templates",
        json={"code": "FEE-BAD", "name": "Bad", "topic": "fees", "title": "Due", "body": "Dear guardian, please pay Rs. 28600 now."},
    )
    assert bad.status_code == 422 and "amount" in bad.json()["error"]["fields"]["body"].lower()
    new = client.post(
        "/api/v1/parentconnect/templates",
        json={"code": "FEE-DUE-01", "name": "Fee reminder", "topic": "fees", "title": "Fee due", "body": FEE_BODY},
    )
    assert new.status_code == 201, new.text
    item = new.json()["item"]
    assert item["version_no"] == 2 and item["status"] == "draft"
    # A draft template cannot be used for a notice.
    draft_notice = client.post(
        "/api/v1/parentconnect/notices",
        json={"topic": "fees", "template_id": item["id"], "urgency": "normal", "audience": {"section_id": base["section_id"]}},
    )
    assert draft_notice.status_code == 422 and draft_notice.json()["error"]["code"] == "TEMPLATE_NOT_APPROVED"
    # Approve needs the registrar; approving retires version 1.
    assert client.post(f"/api/v1/parentconnect/templates/{item['id']}/approve").status_code == 403
    _as(client, org, "registrar")
    approved = client.post(f"/api/v1/parentconnect/templates/{item['id']}/approve")
    assert approved.status_code == 200 and approved.json()["item"]["status"] == "approved"
    assert client.post(f"/api/v1/parentconnect/templates/{item['id']}/approve").status_code == 409
    templates = client.get("/api/v1/parentconnect/templates").json()["items"]
    versions = [t for t in templates if t["code"] == "FEE-DUE-01"]
    assert sorted((t["version_no"], t["status"]) for t in versions) == [(1, "retired"), (2, "approved")]

    # Guardian link: unique (student, guardian), verified before messages.
    _as(client, org, "admissions_officer")
    guardian = client.post("/api/v1/parentconnect/guardians", json={"full_name": "Neha Guardian", "mobile": "9877777777", "email": "neha@test.local"})
    assert guardian.status_code == 201
    gid = guardian.json()["item"]["id"]
    dup = client.post("/api/v1/parentconnect/guardians", json={"full_name": "Duplicate", "mobile": "9877777777"})
    assert dup.status_code == 409
    link = client.post("/api/v1/parentconnect/links", json={"student_id": base["students"][0], "guardian_id": gid})
    assert link.status_code == 201 and link.json()["item"]["status"] == "pending"
    assert client.post("/api/v1/parentconnect/links", json={"student_id": base["students"][0], "guardian_id": gid}).status_code == 409
    link_id = link.json()["item"]["id"]
    assert client.post(f"/api/v1/parentconnect/links/{link_id}/verify").status_code == 200
    assert client.post(f"/api/v1/parentconnect/links/{link_id}/verify").status_code == 409
    assert client.post(f"/api/v1/parentconnect/links/{link_id}/revoke", json={"reason": "Moved"}).status_code == 200
    # A pending link has no consent and receives nothing.
    pending = client.post("/api/v1/parentconnect/links", json={"student_id": base["students"][1], "guardian_id": gid})
    assert pending.status_code == 201
    notice = client.post(
        "/api/v1/parentconnect/notices",
        json={"topic": "fees", "template_id": item["id"], "urgency": "normal", "audience": {"student_ids": [base["students"][1]]}},
    )
    assert notice.status_code == 201, notice.text
    preview = client.post(f"/api/v1/parentconnect/notices/{notice.json()['item']['id']}/preview").json()
    assert preview["to_send"] == 0 and preview["counts"]["reasons"] == {"link_unverified": 1}


def test_roles_tenant_and_mail_down(client, org):
    base = _bootstrap(org, students=1)
    gid = _add_guardian(org, base, "Ravi", "9888888888", "ravi@test.local")
    _link(base, base["students"][0], gid, "verified", {"fees": True})
    _as(client, org, "admissions_officer")
    notice = _notice(client, base)
    assert client.post(f"/api/v1/parentconnect/notices/{notice['id']}/send").status_code == 200
    # Email provider down: the portal keeps the message and email is delayed.
    os.environ["MAIL_PROVIDER"] = "down"
    try:
        assert provider() == "down"
        result = send_notices(now=datetime.now(timezone.utc) + timedelta(days=1), org_id=base["org_id"])
        assert result["delayed"] == 1 and result["sent"] == 0
        detail = client.get(f"/api/v1/parentconnect/notices/{notice['id']}").json()
        statuses = {d["status"] for d in detail["deliveries"]}
        assert "email_delayed" in statuses and "sent" in statuses
        assert detail["item"]["status"] in ("queued", "sending")
        with app_connection(base["org_id"]) as conn:
            delayed = conn.execute(
                "SELECT reason FROM notice_delivery WHERE notice_id = %s AND channel = 'email'", (notice["id"],)
            ).fetchone()
            assert "down" in delayed["reason"]
    finally:
        os.environ.pop("MAIL_PROVIDER", None)
    # When the provider is back, the delayed email is retried and sent.
    retry = send_notices(now=datetime.now(timezone.utc) + timedelta(days=2), org_id=base["org_id"])
    assert retry["sent"] == 1

    # Roles: guardian cannot use staff endpoints; admissions officer has no portal.
    _as(client, org, "guardian")
    assert client.get("/api/v1/parentconnect/notices").status_code == 403
    assert client.get("/api/v1/parentconnect/guardians").status_code == 403
    _as(client, org, "admissions_officer")
    assert client.get("/api/v1/parentconnect/portal").status_code == 403
    _as(client, org, "finance_head")
    assert client.get("/api/v1/parentconnect/notices").status_code == 403
    # Tenant isolation: organization B cannot see the notice or guardian of A.
    _as(client, org, "admissions_officer", key="b")
    assert client.get(f"/api/v1/parentconnect/notices/{notice['id']}").status_code == 404
    assert client.get("/api/v1/parentconnect/guardians").json()["items"] == []
    with app_connection(org["b"]["id"]) as conn:
        assert conn.execute("SELECT count(*) AS n FROM guardian").fetchone()["n"] == 0
        # Consent history is append-only for the app role.
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("DELETE FROM guardian_consent")
