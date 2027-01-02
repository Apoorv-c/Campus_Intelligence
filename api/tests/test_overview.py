"""Checkpoint 9 tests: registrar overview CI-S1, reports, outbox worker and job polling.

Covers: pipeline counts by stage; Stuck list with age and owner; pending
approvals with a direct approve action for simple items (and no action for
items this role cannot approve, or for items the user prepared); reports for
the admissions funnel and fee collection with CSV export (logged in audit);
outbox worker marks events processed, retries a failed handler and marks it
failed after the last attempt; GET /api/v1/jobs/{id}; permissions and tenant
isolation.
"""

import json

from app.outbox import process_outbox

from .conftest import TEST_PASSWORD, owner_conn


def _login(client, email: str, password: str = TEST_PASSWORD) -> None:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text


def _as(client, org, role: str, key: str = "a") -> None:
    client.post("/api/v1/auth/logout")
    _login(client, org[key]["users"][role]["email"])


def _base(org, key: str = "a") -> dict:
    """Programme, intake, section and fee structure for one test organization."""
    org_id = org[key]["id"]
    with owner_conn() as conn:
        p = conn.execute(
            "INSERT INTO programme (organization_id, code, name, level, duration_years) "
            "VALUES (%s, 'BCA', 'Bachelor of Computer Applications', 'Undergraduate', 3) RETURNING id",
            (org_id,),
        ).fetchone()
        i = conn.execute(
            "INSERT INTO intake (organization_id, programme_id, name, academic_year, starts_on, ends_on, capacity) "
            "VALUES (%s, %s, '2026-27 Odd Semester', '2026-27', '2026-07-01', '2026-12-20', 60) RETURNING id",
            (org_id, p["id"]),
        ).fetchone()
        s = conn.execute(
            "INSERT INTO section (organization_id, intake_id, name, capacity) VALUES (%s, %s, 'A', 30) RETURNING id",
            (org_id, i["id"]),
        ).fetchone()
        fs = conn.execute(
            "INSERT INTO fee_structure (organization_id, programme_id, intake_id, name, currency, total_paise, instalments) "
            "VALUES (%s, %s, %s, 'BCA Fee Structure 2026-27', 'INR', 5720000, %s::jsonb) RETURNING id",
            (
                org_id, p["id"], i["id"],
                json.dumps([
                    {"sequence": 1, "label": "First instalment", "amount_paise": 2860000, "due_after_days": 0},
                    {"sequence": 2, "label": "Second instalment", "amount_paise": 1430000, "due_after_days": 90},
                    {"sequence": 3, "label": "Third instalment", "amount_paise": 1430000, "due_after_days": 180},
                ]),
            ),
        ).fetchone()
    return {"org_id": org_id, "programme_id": p["id"], "intake_id": i["id"], "section_id": s["id"], "fee_structure_id": fs["id"]}


def _application(conn, base: dict, no: str, name: str, status: str, *, old_days: int = 5) -> object:
    return conn.execute(
        "INSERT INTO application (organization_id, application_no, applicant_name, mobile, date_of_birth, "
        "programme_id, intake_id, status, created_at, updated_at) "
        "VALUES (%s, %s, %s, '9826012345', '2008-04-12', %s, %s, %s, "
        f"now() - interval '{old_days} days', now() - interval '{old_days} days') RETURNING id",
        (base["org_id"], no, name, base["programme_id"], base["intake_id"], status),
    ).fetchone()


def test_overview_stuck_list_and_pending_approvals(client, org):
    base = _base(org)
    org_id = base["org_id"]
    officer = org["a"]["users"]["admissions_officer"]["id"]
    registrar = org["a"]["users"]["registrar"]["id"]
    coordinator = org["a"]["users"]["timetable_coordinator"]["id"]
    finance_head = org["a"]["users"]["finance_head"]["id"]

    with owner_conn() as conn:
        # Open enquiry, old.
        enquiry = conn.execute(
            "INSERT INTO enquiry (organization_id, enquiry_no, full_name, mobile, programme_id, status, created_at) "
            "VALUES (%s, 'ENQ-OLD-1', 'Old Enquiry', '9826000001', %s, 'open', now() - interval '5 days') RETURNING id",
            (org_id, base["programme_id"]),
        ).fetchone()
        # Applications: submitted (old), recommended (old), enrolled (for finance approval).
        app_submitted = _application(conn, base, "APP-T-001", "Submitted One", "submitted", old_days=4)
        app_recommended = conn.execute(
            "INSERT INTO application (organization_id, application_no, applicant_name, mobile, date_of_birth, "
            "programme_id, intake_id, status, recommended_at, recommended_by, created_at, updated_at) "
            "VALUES (%s, 'APP-T-002', 'Recommended One', '9826000002', '2008-04-12', %s, %s, 'recommended', "
            "now() - interval '3 days', %s, now() - interval '4 days', now() - interval '3 days') RETURNING id",
            (org_id, base["programme_id"], base["intake_id"], officer),
        ).fetchone()
        app_enrolled = _application(conn, base, "APP-T-003", "Enrolled One", "enrolled", old_days=20)
        student = conn.execute(
            "INSERT INTO student (organization_id, student_no, application_id, full_name, date_of_birth, mobile, "
            "programme_id, intake_id, section_id) VALUES (%s, 'STU-T-001', %s, 'Enrolled One', '2008-04-12', "
            "'9826000003', %s, %s, %s) RETURNING id",
            (org_id, app_enrolled["id"], base["programme_id"], base["intake_id"], base["section_id"]),
        ).fetchone()
        # Refund request waiting for the finance head.
        approval = conn.execute(
            "INSERT INTO finance_approval (organization_id, kind, status, student_id, amount_paise, reason, requested_by, created_at) "
            "VALUES (%s, 'refund', 'pending', %s, 500000, 'Paid twice', %s, now() - interval '4 days') RETURNING id",
            (org_id, student["id"], finance_head),
        ).fetchone()
        # Timetable version waiting for the registrar.
        term = conn.execute(
            "INSERT INTO academic_term (organization_id, name, starts_on, ends_on) "
            "VALUES (%s, 'January 2027', '2027-01-04', '2027-05-15') RETURNING id",
            (org_id,),
        ).fetchone()
        version = conn.execute(
            "INSERT INTO timetable_version (organization_id, term_id, version_no, status, conflicts, submitted_by, submitted_at) "
            "VALUES (%s, %s, 2, 'submitted', '[]'::jsonb, %s, now() - interval '3 days') RETURNING id",
            (org_id, term["id"], coordinator),
        ).fetchone()
        # Notice waiting for the registrar, prepared by the admissions officer.
        notice = conn.execute(
            "INSERT INTO notice (organization_id, topic, title, body, status, requested_by, created_at, updated_at) "
            "VALUES (%s, 'general', 'General notice 1', 'Please check the portal.', 'awaiting_approval', %s, "
            "now() - interval '3 days', now() - interval '3 days') RETURNING id",
            (org_id, officer),
        ).fetchone()
        # Second notice prepared by the registrar: no self approval.
        own_notice = conn.execute(
            "INSERT INTO notice (organization_id, topic, title, body, status, requested_by, created_at, updated_at) "
            "VALUES (%s, 'general', 'General notice 2', 'Please check the portal.', 'awaiting_approval', %s, "
            "now() - interval '3 days', now() - interval '3 days') RETURNING id",
            (org_id, registrar),
        ).fetchone()
        # Bank line waiting in the matching queue.
        account = conn.execute(
            "INSERT INTO bank_account (organization_id, name, account_number) VALUES (%s, 'Fee Account', 'ACC-T-1') RETURNING id",
            (org_id,),
        ).fetchone()
        conn.execute(
            "INSERT INTO payment (organization_id, bank_account_id, value_date, direction, amount_paise, bank_reference, "
            "status, created_at) VALUES (%s, %s, CURRENT_DATE, 'credit', 2860000, 'REF-OLD-1', 'unmatched', "
            "now() - interval '3 days')",
            (org_id, account["id"]),
        )

    _as(client, org, "registrar")
    r = client.get("/api/v1/overview")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stuck_after_days"] == 2
    assert body["enquiries_open"] == 1
    stages = {s["key"]: s["count"] for s in body["stages"]}
    assert stages["recommended"] == 1 and stages["enrolled"] == 1 and stages["submitted"] == 1

    stuck = body["stuck"]
    assert body["stuck_count"] == len(stuck) and len(stuck) >= 6
    assert all(item["age_days"] >= 2 for item in stuck)
    # Oldest first.
    assert [item["age_hours"] for item in stuck] == sorted((item["age_hours"] for item in stuck), reverse=True)

    by_kind = {}
    for item in stuck:
        by_kind.setdefault(item["kind"], []).append(item)
    assert by_kind["enquiry"][0]["reference"] == "ENQ-OLD-1"
    assert by_kind["enquiry"][0]["owner"] == "Admissions Officer"
    assert by_kind["payment"][0]["owner"] == "Accounts Officer"
    assert by_kind["finance_approval"][0]["owner"] == "Finance Head"
    assert any(i["reference"] == "APP-T-001" and i["owner"] == "Admissions Officer" for i in by_kind["application"])
    assert any(i["reference"] == "APP-T-002" and i["owner"] == "Registrar" for i in by_kind["application"])
    assert by_kind["timetable_version"][0]["owner"] == "Registrar"
    assert len(by_kind["notice"]) == 2

    approvals = {(item["kind"], item["reference"]): item for item in body["approvals"]}
    rec = approvals[("application", "APP-T-002")]
    assert rec["can_approve"] is True
    assert rec["action"]["method"] == "POST"
    assert rec["action"]["path"] == f"/admissions/applications/{app_recommended['id']}/approve"
    version_item = approvals[("timetable_version", "Version 2 · January 2027")]
    assert version_item["can_approve"] is True
    assert version_item["action"]["path"] == f"/timetables/versions/{version['id']}/approve"
    notice_item = approvals[("notice", "General notice 1")]
    assert notice_item["can_approve"] is True
    assert notice_item["action"]["path"] == f"/parentconnect/notices/{notice['id']}/approve"
    # The registrar cannot approve a refund (that is the finance head's job).
    finance_item = approvals[("finance_approval", "Refund")]
    assert finance_item["can_approve"] is False and finance_item["action"] is None
    assert finance_item["blocked_reason"]
    # The registrar prepared this notice, so a second person is needed.
    own_item = approvals[("notice", "General notice 2")]
    assert own_item["can_approve"] is False
    assert "Another person" in own_item["blocked_reason"]

    # Approve the simple items through the action the overview gives.
    approved = client.post(f"/api/v1{notice_item['action']['path']}")
    assert approved.status_code == 200, approved.text
    approved_version = client.post(f"/api/v1{version_item['action']['path']}")
    assert approved_version.status_code == 200, approved_version.text
    after = client.get("/api/v1/overview").json()
    left = {(item["kind"], item["reference"]) for item in after["approvals"]}
    assert ("notice", "General notice 1") not in left
    assert ("timetable_version", "Version 2 · January 2027") not in left
    # The prepared-by-registrar notice is still there, waiting for another person.
    assert ("notice", "General notice 2") in left


def test_overview_is_tenant_scoped_and_role_guarded(client, org):
    for key in ("a", "b"):
        base = _base(org, key)
        with owner_conn() as conn:
            conn.execute(
                "INSERT INTO enquiry (organization_id, enquiry_no, full_name, mobile, programme_id, status, created_at) "
                "VALUES (%s, 'ENQ-SCOPE-1', 'Scoped Enquiry', '9826000010', %s, 'open', now() - interval '6 days')",
                (base["org_id"], base["programme_id"]),
            )
            _application(conn, base, "APP-SCOPE-1", "Scoped Applicant", "submitted", old_days=6)

    _as(client, org, "registrar", "a")
    body = client.get("/api/v1/overview").json()
    refs = {item["reference"] for item in body["stuck"]}
    assert refs == {"ENQ-SCOPE-1", "APP-SCOPE-1"}

    _as(client, org, "teacher", "a")
    assert client.get("/api/v1/overview").status_code == 403
    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/overview").status_code == 401


def test_reports_funnel_and_collection(client, org):
    base = _base(org)
    org_id = base["org_id"]
    officer = org["a"]["users"]["admissions_officer"]["id"]
    registrar = org["a"]["users"]["registrar"]["id"]

    with owner_conn() as conn:
        conn.execute(
            "INSERT INTO enquiry (organization_id, enquiry_no, full_name, mobile, programme_id, status) "
            "VALUES (%s, 'ENQ-R-1', 'Funnel Enquiry', '9826000020', %s, 'converted')",
            (org_id, base["programme_id"]),
        )
        conn.execute(
            "INSERT INTO application (organization_id, application_no, applicant_name, mobile, date_of_birth, "
            "programme_id, intake_id, status) VALUES (%s, 'APP-R-000', 'Draft One', '9826000021', '2008-04-12', %s, %s, 'draft')",
            (org_id, base["programme_id"], base["intake_id"]),
        )
        app_offered = conn.execute(
            "INSERT INTO application (organization_id, application_no, applicant_name, mobile, date_of_birth, "
            "programme_id, intake_id, status, recommended_at, recommended_by, approved_at, approved_by) "
            "VALUES (%s, 'APP-R-001', 'Offered One', '9826000022', '2008-04-12', %s, %s, 'offered', "
            "now() - interval '5 days', %s, now() - interval '4 days', %s) RETURNING id",
            (org_id, base["programme_id"], base["intake_id"], officer, registrar),
        ).fetchone()
        app_enrolled = conn.execute(
            "INSERT INTO application (organization_id, application_no, applicant_name, mobile, date_of_birth, "
            "programme_id, intake_id, status, recommended_at, recommended_by, approved_at, approved_by, accepted_at, enrolled_at) "
            "VALUES (%s, 'APP-R-002', 'Enrolled One', '9826000023', '2008-04-12', %s, %s, 'enrolled', "
            "now() - interval '9 days', %s, now() - interval '8 days', %s, now() - interval '7 days', now() - interval '6 days') "
            "RETURNING id",
            (org_id, base["programme_id"], base["intake_id"], officer, registrar),
        ).fetchone()
        student = conn.execute(
            "INSERT INTO student (organization_id, student_no, application_id, full_name, date_of_birth, mobile, "
            "programme_id, intake_id, section_id) VALUES (%s, 'STU-R-001', %s, 'Enrolled One', '2008-04-12', "
            "'9826000023', %s, %s, %s) RETURNING id",
            (org_id, app_enrolled["id"], base["programme_id"], base["intake_id"], base["section_id"]),
        ).fetchone()
        plan = conn.execute(
            "INSERT INTO fee_plan (organization_id, application_id, student_id, fee_structure_id, name, currency, "
            "total_paise, fee_heads, scholarship_paise) VALUES (%s, %s, %s, %s, 'BCA Fee Structure 2026-27', 'INR', "
            "5720000, '[]'::jsonb, 480000) RETURNING id",
            (org_id, app_enrolled["id"], student["id"], base["fee_structure_id"]),
        ).fetchone()
        instalments = []
        for sequence, label, amount in (
            (1, "First instalment", 2860000),
            (2, "Second instalment", 1430000),
            (3, "Third instalment", 1430000),
        ):
            instalments.append(conn.execute(
                "INSERT INTO fee_plan_instalment (organization_id, fee_plan_id, sequence, label, amount_paise, due_on) "
                "VALUES (%s, %s, %s, %s, %s, CURRENT_DATE + %s) RETURNING id",
                (org_id, plan["id"], sequence, label, amount, sequence * 30),
            ).fetchone())
        account = conn.execute(
            "INSERT INTO bank_account (organization_id, name, account_number) VALUES (%s, 'Fee Account', 'ACC-R-1') RETURNING id",
            (org_id,),
        ).fetchone()
        payment = conn.execute(
            "INSERT INTO payment (organization_id, bank_account_id, value_date, direction, amount_paise, bank_reference, status) "
            "VALUES (%s, %s, CURRENT_DATE, 'credit', 2860000, 'REF-R-1', 'matched') RETURNING id",
            (org_id, account["id"]),
        ).fetchone()
        receipt = conn.execute(
            "INSERT INTO receipt (organization_id, receipt_no, payment_id, student_id, amount_paise, issued_on) "
            "VALUES (%s, 'RCT-2027-0001', %s, %s, 2860000, CURRENT_DATE) RETURNING id",
            (org_id, payment["id"], student["id"]),
        ).fetchone()
        conn.execute(
            "INSERT INTO payment_allocation (organization_id, payment_id, instalment_id, student_id, receipt_id, kind, "
            "amount_paise) VALUES (%s, %s, %s, %s, %s, 'instalment', 2860000)",
            (org_id, payment["id"], instalments[0]["id"], student["id"], receipt["id"]),
        )
        conn.execute(
            "UPDATE fee_plan_instalment SET paid_paise = 2860000, status = 'paid', paid_at = now() WHERE id = %s",
            (instalments[0]["id"],),
        )

    _as(client, org, "registrar")
    funnel_res = client.get("/api/v1/reports/admissions-funnel")
    assert funnel_res.status_code == 200, funnel_res.text
    funnel = funnel_res.json()
    assert funnel["enquiries"] == {"total": 1, "converted": 1}
    assert funnel["applications_total"] == 3
    steps = {step["key"]: step for step in funnel["funnel"]}
    assert steps["enquiries"]["count"] == 1
    assert steps["submitted"]["count"] == 2
    assert steps["recommended"]["count"] == 2
    assert steps["offered"]["count"] == 2
    assert steps["accepted"]["count"] == 1
    assert steps["enrolled"]["count"] == 1
    assert steps["submitted"]["from_previous_percent"] == 200.0
    assert steps["accepted"]["from_previous_percent"] == 50.0
    assert steps["enrolled"]["from_enquiries_percent"] == 100.0
    assert funnel["by_programme"][0]["code"] == "BCA"
    assert funnel["by_programme"][0]["enrolled"] == 1
    statuses = {row["key"]: row["count"] for row in funnel["by_status"]}
    assert statuses["draft"] == 1 and statuses["offered"] == 1 and statuses["enrolled"] == 1

    # Filters and errors.
    assert client.get("/api/v1/reports/admissions-funnel?from=nope").status_code == 422
    unknown = client.get("/api/v1/reports/admissions-funnel?bogus=1")
    assert unknown.status_code == 400 and unknown.json()["error"]["code"] == "UNKNOWN_FILTER"
    other = client.get(f"/api/v1/reports/admissions-funnel?programme_id={base['section_id']}")
    assert other.status_code == 200 and other.json()["applications_total"] == 0

    collection = client.get("/api/v1/reports/collection").json()
    summary = collection["summary"]
    assert summary["demand_paise"] == 5720000
    assert summary["collected_paise"] == 2860000
    assert summary["waived_paise"] == 0
    assert summary["outstanding_paise"] == 2860000
    assert summary["active_plans"] == 1
    assert summary["collection_percent"] == 50.0
    assert collection["by_programme"][0]["code"] == "BCA"
    assert collection["by_programme"][0]["collected_paise"] == 2860000
    by_sequence = {row["sequence"]: row for row in collection["by_instalment"]}
    assert by_sequence[1]["collected_paise"] == 2860000
    assert by_sequence[2]["outstanding_paise"] == 1430000
    assert len(collection["by_month"]) == 1 and collection["by_month"][0]["collected_paise"] == 2860000

    funnel_csv = client.get("/api/v1/reports/admissions-funnel.csv")
    assert funnel_csv.status_code == 200
    assert funnel_csv.headers["content-type"].startswith("text/csv")
    assert funnel_csv.text.startswith("section,key,label,count,from_previous_percent,from_enquiries_percent")
    assert "funnel,enrolled,Enrolled,1,100.0,100.0" in funnel_csv.text
    collection_csv = client.get("/api/v1/reports/collection.csv")
    assert collection_csv.status_code == 200
    assert "STU-R-001,Enrolled One,BCA,5720000,2860000,0,2860000" in collection_csv.text

    with owner_conn() as conn:
        events = conn.execute(
            "SELECT action, data FROM audit_event WHERE organization_id = %s AND action = 'reports.exported'",
            (org_id,),
        ).fetchall()
    assert len(events) == 2
    assert {e["data"]["report"] for e in events} == {"admissions-funnel", "collection"}

    # Accounts Officer has reports.read; a teacher does not.
    _as(client, org, "accounts_officer")
    assert client.get("/api/v1/reports/collection").status_code == 200
    _as(client, org, "teacher")
    assert client.get("/api/v1/reports/admissions-funnel").status_code == 403
    assert client.get("/api/v1/reports/collection.csv").status_code == 403


def test_outbox_worker_retries_and_marks_failed(client, org, monkeypatch):
    org_id = org["a"]["id"]
    with owner_conn() as conn:
        ok_event = conn.execute(
            "INSERT INTO outbox_event (organization_id, event_type, entity_type, payload) "
            "VALUES (%s, 'offer_expired', 'application', '{}'::jsonb) RETURNING id",
            (org_id,),
        ).fetchone()
        later_event = conn.execute(
            "INSERT INTO outbox_event (organization_id, event_type, entity_type, payload, available_at) "
            "VALUES (%s, 'first_instalment_paid', 'student', '{}'::jsonb, now() + interval '1 hour') RETURNING id",
            (org_id,),
        ).fetchone()
        bad_event = conn.execute(
            "INSERT INTO outbox_event (organization_id, event_type, entity_type, payload) "
            "VALUES (%s, 'student_enrolled', 'student', '{}'::jsonb) RETURNING id",
            (org_id,),
        ).fetchone()

    def broken_dispatch(conn, row):
        if row["event_type"] == "student_enrolled":
            raise RuntimeError("handler failed on purpose")
        return {}

    monkeypatch.setattr("app.outbox._dispatch", broken_dispatch)
    first = process_outbox()
    assert first["processed"] == 1
    assert first["failed"] == 1

    with owner_conn() as conn:
        ok_row = conn.execute("SELECT * FROM outbox_event WHERE id = %s", (ok_event["id"],)).fetchone()
        assert ok_row["status"] == "processed" and ok_row["processed_at"] is not None and ok_row["attempts"] == 1
        later_row = conn.execute("SELECT * FROM outbox_event WHERE id = %s", (later_event["id"],)).fetchone()
        assert later_row["status"] == "pending" and later_row["attempts"] == 0
        bad_row = conn.execute("SELECT * FROM outbox_event WHERE id = %s", (bad_event["id"],)).fetchone()
        assert bad_row["status"] == "pending"
        assert bad_row["attempts"] == 1
        assert "handler failed on purpose" in bad_row["last_error"]
        available = bad_row["available_at"]

    # A failed event is not tried again before its next time.
    with owner_conn() as conn:
        conn.execute("UPDATE outbox_event SET available_at = now() + interval '1 hour' WHERE id = %s", (bad_event["id"],))
    assert process_outbox()["failed"] == 0

    # Retry until the last allowed attempt, then the event is failed.
    from datetime import timedelta

    from app.config import settings

    now = available + timedelta(hours=2)
    for _ in range(settings.outbox_max_attempts):
        process_outbox(now=now)
        now = now + timedelta(hours=2)
    with owner_conn() as conn:
        final = conn.execute("SELECT * FROM outbox_event WHERE id = %s", (bad_event["id"],)).fetchone()
        assert final["status"] == "failed"
        assert final["attempts"] == settings.outbox_max_attempts
        assert final["last_error"]


def test_job_polling_endpoint(client, org):
    org_a = org["a"]["id"]
    org_b = org["b"]["id"]
    with owner_conn() as conn:
        job = conn.execute(
            "INSERT INTO timetable_job (organization_id, kind, status, request, result) "
            "VALUES (%s, 'repair', 'completed', '{\"conflict_ids\": [\"X\"]}'::jsonb, '{\"new_version_id\": \"Y\"}'::jsonb) "
            "RETURNING id",
            (org_a,),
        ).fetchone()
        other_job = conn.execute(
            "INSERT INTO timetable_job (organization_id, kind, status, request, result) "
            "VALUES (%s, 'generate', 'failed', '{}'::jsonb, NULL) RETURNING id",
            (org_b,),
        ).fetchone()

    _as(client, org, "timetable_coordinator", "a")
    r = client.get(f"/api/v1/jobs/{job['id']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == str(job["id"])
    assert body["kind"] == "repair" and body["status"] == "completed"
    assert body["result"] == {"new_version_id": "Y"}
    assert body["request"] == {"conflict_ids": ["X"]}
    assert body["created_at"] and body["updated_at"]

    # The registrar can poll too (timetable.read / reports.read).
    _as(client, org, "registrar", "a")
    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 200
    # Another tenant's job is not visible.
    assert client.get(f"/api/v1/jobs/{other_job['id']}").status_code == 404
    # Bad id.
    assert client.get("/api/v1/jobs/not-a-uuid").status_code == 404
    # A teacher cannot poll jobs.
    _as(client, org, "teacher", "a")
    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 403
