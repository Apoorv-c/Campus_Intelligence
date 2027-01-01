"""Checkpoint 4 tests: Admissions Desk.

Covers: public form CI-S10, enquiry -> application, checklist, document upload /
verify / return, AI suggestion with manual fallback, eligibility rules with
source and date, recommend (AC2 DOCUMENT_MISSING), registrar approve with seat
hold and lock (AC1 NO_SEAT, also under two real threads), free seats, waiting
list, expiry worker, fee plan 57,200 = 28,600 + 14,300 + 14,300, minor guardian
rule (AC4), acceptance + first instalment -> enrolled, student_enrolled outbox
event, duplicates and merge, CSV export, board, permissions, RLS.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import workers
from app.ai.providers import MockProvider, ProviderReply
from app.config import settings
from app.db import app_connection
from app.main import app as fastapi_app

from .conftest import TEST_PASSWORD, owner_conn

FEE_INSTALMENTS = [
    {"label": "First instalment", "amount_paise": 2860000, "due_after_days": 0},
    {"label": "Second instalment", "amount_paise": 1430000, "due_after_days": 90},
    {"label": "Third instalment", "amount_paise": 1430000, "due_after_days": 180},
]
RIYA = {
    "applicant_name": "Riya Verma",
    "mobile": "9826012345",
    "email": "riya.verma@example.com",
    "date_of_birth": "2008-04-12",
    "guardian_name": "Sanjay Kumar Verma",
    "guardian_mobile": "9826098765",
    "board_or_university": "MP Board",
    "marks_percentage": 78.6,
}
ROHAN = {
    "applicant_name": "Rohan Mehta",
    "mobile": "9826011111",
    "email": "rohan.mehta@example.com",
    "date_of_birth": "2007-05-05",
    "guardian_name": "Suresh Mehta",
    "guardian_mobile": "9826099999",
    "board_or_university": "CBSE",
    "marks_percentage": 80.0,
}
DOC_TEXT = """St. Mary's Higher Secondary School
Marksheet 2025
Name: Riya Verma
Date of birth: 2008-04-12
Guardian: Sanjay Kumar Verma
Board: MP Board
Marks: 78.6%
"""


@pytest.fixture(autouse=True)
def _private_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "document_storage_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "ai_provider", "mock")


def _login(client, email: str, password: str = TEST_PASSWORD) -> None:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text


def _as(client, org, role: str, key: str = "a") -> None:
    client.post("/api/v1/auth/logout")
    _login(client, org[key]["users"][role]["email"])


def _slug(org_id: str) -> str:
    with owner_conn() as conn:
        return conn.execute("SELECT slug FROM organization WHERE id = %s", (org_id,)).fetchone()["slug"]


def _bootstrap(client, org, capacity: int = 60, key: str = "a") -> dict:
    """Programme, intake, fee structure and the four approved rules."""
    _as(client, org, "system_administrator", key)
    p = client.post(
        "/api/v1/masters/programmes",
        json={"code": "BCA", "name": "Bachelor of Computer Applications", "level": "Undergraduate", "duration_years": 3},
    )
    assert p.status_code == 201, p.text
    programme_id = p.json()["item"]["id"]
    i = client.post(
        "/api/v1/masters/intakes",
        json={
            "programme_id": programme_id,
            "name": "2026-27 Odd Semester",
            "academic_year": "2026-27",
            "starts_on": "2026-07-01",
            "ends_on": "2026-12-20",
            "capacity": capacity,
        },
    )
    assert i.status_code == 201, i.text
    intake_id = i.json()["item"]["id"]
    f = client.post(
        "/api/v1/masters/fee-structures",
        json={
            "programme_id": programme_id,
            "intake_id": intake_id,
            "name": "BCA Fee Structure 2026-27",
            "instalments": FEE_INSTALMENTS,
        },
    )
    assert f.status_code == 201, f.text
    assert f.json()["item"]["total_paise"] == 5720000

    _as(client, org, "registrar", key)
    base = {
        "programme_id": programme_id,
        "source": "Academic Council minutes, 12 June 2026",
        "effective_date": "2026-06-12",
    }
    rules = [
        {**base, "code": "required_documents", "label": "Documents needed", "rule_type": "required_documents",
         "value": {"kinds": ["photo", "marksheet_10", "marksheet_12", "id_proof"]}},
        {**base, "code": "min_age", "label": "Minimum age", "rule_type": "min_age_years", "value": 16},
        {**base, "code": "guardian_under_18", "label": "Guardian for minors", "rule_type": "guardian_under_age", "value": 18},
        {**base, "code": "min_marks", "label": "Minimum class 12 marks", "rule_type": "min_percentage", "value": 45},
    ]
    for rule in rules:
        r = client.post("/api/v1/admissions/rules", json=rule)
        assert r.status_code == 201, r.text
    return {"programme_id": programme_id, "intake_id": intake_id}


def _app_payload(ids: dict, base: dict | None = None, **overrides) -> dict:
    payload = dict(base or RIYA)
    payload.update({"programme_id": ids["programme_id"], "intake_id": ids["intake_id"]})
    payload.update(overrides)
    return payload


def _create_app(client, org, ids: dict, base: dict | None = None, **overrides) -> dict:
    _as(client, org, "admissions_officer")
    r = client.post("/api/v1/admissions/applications", json=_app_payload(ids, base, **overrides))
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, application_id: str, doc_id: str, content: bytes = b"\x89PNG test file"):
    return client.post(
        f"/api/v1/admissions/applications/{application_id}/documents/{doc_id}/file",
        files={"file": ("scan.png", content, "image/png")},
    )


def _verify_all(client, org, application_id: str, key: str = "a") -> dict:
    _as(client, org, "admissions_officer", key)
    detail = client.get(f"/api/v1/admissions/applications/{application_id}").json()
    for doc in detail["documents"]:
        if doc["status"] != "verified":
            if not doc["has_file"]:
                up = _upload(client, application_id, doc["id"])
                assert up.status_code == 200, up.text
            v = client.post(f"/api/v1/admissions/applications/{application_id}/documents/{doc['id']}/verify")
            assert v.status_code == 200, v.text
    return client.get(f"/api/v1/admissions/applications/{application_id}").json()


def _ready(client, org, ids: dict, base: dict | None = None, **overrides) -> str:
    detail = _create_app(client, org, ids, base, **overrides)
    app_id = detail["item"]["id"]
    _verify_all(client, org, app_id)
    r = client.post(f"/api/v1/admissions/applications/{app_id}/recommend")
    assert r.status_code == 200, r.text
    return app_id


def _outbox(org_id: str, event_type: str) -> list[dict]:
    with app_connection(org_id) as conn:
        return conn.execute(
            "SELECT * FROM outbox_event WHERE event_type = %s ORDER BY created_at", (event_type,)
        ).fetchall()


# ---------- public form CI-S10 ----------


def test_public_form_shows_programmes_with_free_seats_and_fee(client, org):
    _bootstrap(client, org)
    client.post("/api/v1/auth/logout")
    slug = _slug(org["a"]["id"])

    r = client.get(f"/api/v1/public/{slug}/programmes")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["organization"]["name"].startswith("Test Institute A")
    assert body["currency"] == "INR"
    programme = body["programmes"][0]
    assert programme["code"] == "BCA"
    intake = programme["intakes"][0]
    assert intake["seats"] == {"capacity": 60, "enrolled": 0, "holds": 0, "free": 60}
    assert intake["fee"]["total_paise"] == 5720000
    assert [i["amount_paise"] for i in intake["fee"]["instalments"]] == [2860000, 1430000, 1430000]

    assert client.get("/api/v1/public/ghost-college/programmes").status_code == 404


def test_public_enquiry_checks_duplicates(client, org):
    ids = _bootstrap(client, org)
    client.post("/api/v1/auth/logout")
    slug = _slug(org["a"]["id"])

    body = {
        "full_name": "Riya Verma",
        "mobile": "+91 98260 12345",
        "email": "riya@example.com",
        "date_of_birth": "2008-04-12",
        "programme_id": ids["programme_id"],
        "intake_id": ids["intake_id"],
    }
    first = client.post(f"/api/v1/public/{slug}/enquiries", json=body)
    assert first.status_code == 201, first.text
    assert first.json()["enquiry_no"].startswith("ENQ-")
    assert "call" in first.json()["message"].lower()

    # Same mobile (written another way) is a duplicate.
    same_mobile = client.post(f"/api/v1/public/{slug}/enquiries", json={**body, "full_name": "R Verma", "mobile": "098260-12345"})
    assert same_mobile.status_code == 409
    assert same_mobile.json()["error"]["code"] == "DUPLICATE_APPLICANT"
    assert same_mobile.json()["error"]["fields"]["match"] == first.json()["enquiry_no"]

    # Different mobile but same name and date of birth is also a duplicate.
    same_name = client.post(f"/api/v1/public/{slug}/enquiries", json={**body, "mobile": "9811100011"})
    assert same_name.status_code == 409
    assert same_name.json()["error"]["fields"]["reason"] == "name_and_dob"

    # Bad mobile is refused.
    bad = client.post(f"/api/v1/public/{slug}/enquiries", json={**body, "mobile": "12345"})
    assert bad.status_code == 422
    assert "mobile" in bad.json()["error"]["fields"]


# ---------- enquiry -> application ----------


def test_enquiry_converts_to_application_with_checklist(client, org):
    ids = _bootstrap(client, org)
    _as(client, org, "admissions_officer")

    e = client.post(
        "/api/v1/admissions/enquiries",
        json={
            "full_name": "Riya Verma",
            "mobile": "9826012345",
            "date_of_birth": "2008-04-12",
            "programme_id": ids["programme_id"],
            "intake_id": ids["intake_id"],
            "source": "walk_in",
        },
    )
    assert e.status_code == 201, e.text
    enquiry = e.json()["item"]
    assert enquiry["enquiry_no"].startswith("ENQ-")
    assert enquiry["status"] == "open"

    dup = client.post(
        "/api/v1/admissions/enquiries",
        json={"full_name": "Riya Verma", "mobile": "9826012345", "programme_id": ids["programme_id"]},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_APPLICANT"

    force = client.post(
        "/api/v1/admissions/enquiries",
        json={
            "full_name": "Riya Verma",
            "mobile": "9826012345",
            "programme_id": ids["programme_id"],
            "confirm_duplicate": True,
        },
    )
    assert force.status_code == 201, force.text

    convert_body = {
        "intake_id": ids["intake_id"],
        "marks_percentage": 78.6,
        "guardian_name": "Sanjay Kumar Verma",
        "guardian_mobile": "9826098765",
    }
    # The forced duplicate enquiry above matches on mobile, so convert asks first.
    asked = client.post(f"/api/v1/admissions/enquiries/{enquiry['id']}/convert", json=convert_body)
    assert asked.status_code == 409
    assert asked.json()["error"]["code"] == "DUPLICATE_APPLICANT"

    converted = client.post(
        f"/api/v1/admissions/enquiries/{enquiry['id']}/convert",
        json={**convert_body, "confirm_duplicate": True},
    )
    assert converted.status_code == 201, converted.text
    detail = converted.json()
    assert detail["item"]["application_no"].startswith(f"APP-{date.today().year}-")
    assert detail["item"]["status"] == "submitted"
    assert detail["item"]["enquiry_id"] == enquiry["id"]
    kinds = {d["kind"]: d["status"] for d in detail["documents"]}
    assert kinds == {"photo": "missing", "marksheet_10": "missing", "marksheet_12": "missing", "id_proof": "missing"}

    listed = client.get("/api/v1/admissions/enquiries").json()["items"]
    assert [e["status"] for e in listed if e["id"] == enquiry["id"]] == ["converted"]
    again = client.post(f"/api/v1/admissions/enquiries/{enquiry['id']}/convert", json={})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "INVALID_STATE"


def test_minor_needs_guardian_ac4(client, org):
    ids = _bootstrap(client, org)
    _as(client, org, "admissions_officer")
    minor = {"applicant_name": "Aarav Sharma", "mobile": "9826022222", "date_of_birth": "2010-01-01",
             "guardian_name": None, "guardian_mobile": None, "email": None, "marks_percentage": 70}

    refused = client.post("/api/v1/admissions/applications", json=_app_payload(ids, minor))
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "GUARDIAN_REQUIRED"
    assert "guardian_name" in refused.json()["error"]["fields"]

    draft = client.post("/api/v1/admissions/applications", json=_app_payload(ids, minor, draft=True))
    assert draft.status_code == 201, draft.text
    app_id = draft.json()["item"]["id"]
    assert draft.json()["item"]["status"] == "draft"

    submit = client.post(f"/api/v1/admissions/applications/{app_id}/submit")
    assert submit.status_code == 422
    assert submit.json()["error"]["code"] == "GUARDIAN_REQUIRED"

    patch = client.patch(
        f"/api/v1/admissions/applications/{app_id}",
        headers={"If-Match": '"1"'},
        json={"guardian_name": "Ram Sharma", "guardian_mobile": "9826033333"},
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()["item"]["version"] == 2

    stale = client.patch(
        f"/api/v1/admissions/applications/{app_id}",
        headers={"If-Match": '"1"'},
        json={"marks_percentage": 71},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_VERSION"

    ok = client.post(f"/api/v1/admissions/applications/{app_id}/submit")
    assert ok.status_code == 200, ok.text
    assert ok.json()["item"]["status"] == "submitted"


def test_duplicates_are_found_and_merged(client, org):
    ids = _bootstrap(client, org)
    first = _create_app(client, org, ids)
    app_id = first["item"]["id"]

    dup = client.post("/api/v1/admissions/applications", json=_app_payload(ids))
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_APPLICANT"
    assert dup.json()["error"]["fields"]["match"] == first["item"]["application_no"]

    found = client.get("/api/v1/admissions/duplicates", params={"mobile": "9826012345"})
    assert found.status_code == 200
    assert any(m["id"] == app_id and m["reason"] == "mobile" for m in found.json()["matches"])
    by_name = client.get(
        "/api/v1/admissions/duplicates",
        params={"full_name": "riya verma", "date_of_birth": "2008-04-12"},
    )
    assert by_name.status_code == 200
    assert any(m["reason"] == "name_and_dob" for m in by_name.json()["matches"])

    second = client.post("/api/v1/admissions/applications", json=_app_payload(ids, confirm_duplicate=True))
    assert second.status_code == 201, second.text
    dup_id = second.json()["item"]["id"]
    photo = next(d for d in second.json()["documents"] if d["kind"] == "photo")
    up = _upload(client, dup_id, photo["id"], b"photo-bytes")
    assert up.status_code == 200, up.text

    same = client.post(f"/api/v1/admissions/applications/{app_id}/merge", json={"merge_from_id": app_id})
    assert same.status_code == 422

    merged = client.post(f"/api/v1/admissions/applications/{app_id}/merge", json={"merge_from_id": dup_id})
    assert merged.status_code == 200, merged.text
    detail = merged.json()
    photo_main = next(d for d in detail["documents"] if d["kind"] == "photo")
    assert photo_main["status"] == "uploaded"
    assert photo_main["has_file"] is True

    file_res = client.get(f"/api/v1/admissions/applications/{app_id}/documents/{photo_main['id']}/file")
    assert file_res.status_code == 200
    assert file_res.content == b"photo-bytes"

    old = client.get(f"/api/v1/admissions/applications/{dup_id}").json()
    assert old["item"]["status"] == "merged"
    assert old["item"]["merged_into_id"] == app_id


# ---------- documents ----------


def test_document_upload_verify_return_and_ai_suggestion(client, org, monkeypatch):
    ids = _bootstrap(client, org)
    detail = _create_app(client, org, ids)
    app_id = detail["item"]["id"]
    docs = {d["kind"]: d for d in detail["documents"]}
    photo_id = docs["photo"]["id"]

    # Suggest before upload is refused.
    early = client.post(f"/api/v1/admissions/applications/{app_id}/documents/{photo_id}/suggest", json={"document_text": DOC_TEXT})
    assert early.status_code == 422

    up = _upload(client, app_id, photo_id)
    assert up.status_code == 200, up.text
    assert up.json()["document"]["status"] == "uploaded"

    bad_mime = client.post(
        f"/api/v1/admissions/applications/{app_id}/documents/{docs['marksheet_12']['id']}/file",
        files={"file": ("script.exe", b"MZ", "application/x-msdownload")},
    )
    assert bad_mime.status_code == 422

    # Disallowed file types and permissions.
    _as(client, org, "registrar")
    assert client.post(f"/api/v1/admissions/applications/{app_id}/documents/{photo_id}/verify").status_code == 403
    _as(client, org, "system_administrator")
    assert client.get(f"/api/v1/admissions/applications/{app_id}/documents/{photo_id}/file").status_code == 403

    _as(client, org, "admissions_officer")
    no_reason = client.post(f"/api/v1/admissions/applications/{app_id}/documents/{photo_id}/return", json={})
    assert no_reason.status_code == 422
    returned = client.post(
        f"/api/v1/admissions/applications/{app_id}/documents/{photo_id}/return",
        json={"reason": "The photo is blurred."},
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["document"]["status"] == "returned"
    assert returned.json()["document"]["return_reason"] == "The photo is blurred."
    assert client.post(f"/api/v1/admissions/applications/{app_id}/documents/{photo_id}/verify").status_code == 409

    # AI suggestion beside the image (mock provider): suggestion saved, status unchanged.
    monkeypatch.setattr("app.ai.providers.get_provider", lambda: MockProvider())
    ms_id = docs["marksheet_12"]["id"]
    assert _upload(client, app_id, ms_id).status_code == 200
    suggest = client.post(
        f"/api/v1/admissions/applications/{app_id}/documents/{ms_id}/suggest",
        json={"document_text": DOC_TEXT},
    )
    assert suggest.status_code == 200, suggest.text
    body = suggest.json()
    assert body["suggestion_only"] is True
    assert body["needs_officer_check"] is True
    assert body["suggestion"]["candidate_name"] == "Riya Verma"
    assert body["suggestion"]["marks_percentage"] == 78.6
    assert body["suggestion"]["document_type"] == "marksheet"
    assert body["document"]["status"] == "uploaded"
    assert body["document"]["ai_suggestion"]["candidate_name"] == "Riya Verma"
    assert body["document"]["ai_confidence"] in ("low", "medium", "high")

    # Bad AI output: 503 with the manual message, nothing saved on the document.
    class BadProvider:
        name = "fake"

        def complete(self, request):
            return ProviderReply(text="not json", provider="fake", model=request.model, input_tokens=1, output_tokens=1)

    monkeypatch.setattr("app.ai.providers.get_provider", lambda: BadProvider())
    id_doc = docs["id_proof"]["id"]
    assert _upload(client, app_id, id_doc).status_code == 200
    failed = client.post(
        f"/api/v1/admissions/applications/{app_id}/documents/{id_doc}/suggest",
        json={"document_text": DOC_TEXT},
    )
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "AI_INVALID_OUTPUT"
    assert "by hand" in failed.json()["error"]["message"]
    after = client.get(f"/api/v1/admissions/applications/{app_id}").json()
    id_after = next(d for d in after["documents"] if d["kind"] == "id_proof")
    assert id_after["ai_suggestion"] is None
    assert id_after["status"] == "uploaded"


# ---------- recommend, rules, approve ----------


def test_recommend_needs_verified_documents_and_rules(client, org):
    ids = _bootstrap(client, org)
    detail = _create_app(client, org, ids)
    app_id = detail["item"]["id"]

    # AC2: documents are not verified yet.
    early = client.post(f"/api/v1/admissions/applications/{app_id}/recommend")
    assert early.status_code == 422
    assert early.json()["error"]["code"] == "DOCUMENT_MISSING"
    assert set(early.json()["error"]["fields"]) == {"photo", "marksheet_10", "marksheet_12", "id_proof"}

    # Low marks fail the approved min_percentage rule.
    _verify_all(client, org, app_id)
    low = client.patch(
        f"/api/v1/admissions/applications/{app_id}",
        headers={"If-Match": '"1"'},
        json={"marks_percentage": 30},
    )
    assert low.status_code == 200, low.text
    failed = client.post(f"/api/v1/admissions/applications/{app_id}/recommend")
    assert failed.status_code == 422
    assert failed.json()["error"]["code"] == "NOT_ELIGIBLE"
    assert "min_marks" in failed.json()["error"]["fields"]

    fixed = client.patch(
        f"/api/v1/admissions/applications/{app_id}",
        headers={"If-Match": str(low.json()["item"]["version"])},
        json={"marks_percentage": 78.6},
    )
    assert fixed.status_code == 200, fixed.text

    ok = client.post(f"/api/v1/admissions/applications/{app_id}/recommend")
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["item"]["status"] == "recommended"
    rules = {r["code"]: r for r in body["eligibility"]["rules"]}
    assert rules["min_marks"]["passed"] is True
    assert rules["min_marks"]["source"] == "Academic Council minutes, 12 June 2026"
    assert rules["min_marks"]["effective_date"] == "2026-06-12"
    assert body["eligibility"]["eligible"] is True

    # Admissions Officer cannot approve.
    forbid = client.post(f"/api/v1/admissions/applications/{app_id}/approve")
    assert forbid.status_code == 403
    assert forbid.json()["error"]["code"] == "FORBIDDEN"


def test_approve_offer_seat_fee_plan_and_enrolment(client, org):
    ids = _bootstrap(client, org)
    app_id = _ready(client, org, ids)

    _as(client, org, "registrar")
    approved = client.post(f"/api/v1/admissions/applications/{app_id}/approve")
    assert approved.status_code == 200, approved.text
    detail = approved.json()
    assert detail["item"]["status"] == "offered"
    assert detail["offer"]["status"] == "active"
    assert detail["seat_hold"]["status"] == "active"
    assert detail["seats"] == {"capacity": 60, "enrolled": 0, "holds": 1, "free": 59}

    offer_expires = datetime.fromisoformat(detail["offer"]["expires_at"])
    assert timedelta(days=6, hours=23) < offer_expires - datetime.now(timezone.utc) <= timedelta(days=7, minutes=1)

    # Fee plan: 57,200 = 28,600 + 14,300 + 14,300 rupees, in paise.
    plan = detail["fee_plan"]
    assert plan["currency"] == "INR"
    assert plan["total_paise"] == 5720000
    assert [i["amount_paise"] for i in plan["instalments"]] == [2860000, 1430000, 1430000]
    assert sum(i["amount_paise"] for i in plan["instalments"]) == plan["total_paise"]
    assert all(i["status"] == "due" for i in plan["instalments"])

    events = _outbox(org["a"]["id"], "offer_created")
    assert len(events) == 1
    assert str(events[0]["entity_id"]) == app_id

    with app_connection(org["a"]["id"]) as conn:
        audit = conn.execute(
            "SELECT action FROM audit_event WHERE action = 'admissions.application.approved'"
        ).fetchall()
    assert audit

    # Accept needs the payment reference when the first instalment is paid.
    _as(client, org, "admissions_officer")
    no_ref = client.post(
        f"/api/v1/admissions/applications/{app_id}/accept",
        json={"first_instalment_paid": True},
    )
    assert no_ref.status_code == 422
    assert "payment_reference" in no_ref.json()["error"]["fields"]

    enrolled = client.post(
        f"/api/v1/admissions/applications/{app_id}/accept",
        json={"first_instalment_paid": True, "payment_reference": "UPI-REF-001"},
    )
    assert enrolled.status_code == 200, enrolled.text
    body = enrolled.json()
    assert body["item"]["status"] == "enrolled"
    assert body["item"]["enrolled_at"]
    assert body["student"]["student_no"] == "STU-26-0001"
    assert body["student"]["application_id"] == app_id
    assert body["fee_plan"]["student_id"] == body["student"]["id"]
    assert body["fee_plan"]["instalments"][0]["status"] == "paid"
    assert body["fee_plan"]["instalments"][0]["paid_paise"] == 2860000
    assert body["fee_plan"]["instalments"][0]["payment_reference"] == "UPI-REF-001"
    assert [i["status"] for i in body["fee_plan"]["instalments"][1:]] == ["due", "due"]
    assert body["seat_hold"]["status"] == "converted"
    assert body["seats"] == {"capacity": 60, "enrolled": 1, "holds": 0, "free": 59}

    events = _outbox(org["a"]["id"], "student_enrolled")
    assert len(events) == 1
    assert str(events[0]["entity_id"]) == body["student"]["id"]
    assert events[0]["payload"]["student_no"] == "STU-26-0001"
    assert str(events[0]["payload"]["programme_id"]) == ids["programme_id"]

    with app_connection(org["a"]["id"]) as conn:
        assert conn.execute("SELECT count(*) AS n FROM student").fetchone()["n"] == 1

    again = client.post(
        f"/api/v1/admissions/applications/{app_id}/accept",
        json={"first_instalment_paid": True, "payment_reference": "UPI-REF-001"},
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "INVALID_STATE"


def test_accept_then_enrol_and_reject(client, org):
    ids = _bootstrap(client, org)
    app_id = _ready(client, org, ids)
    _as(client, org, "registrar")
    assert client.post(f"/api/v1/admissions/applications/{app_id}/approve").status_code == 200

    _as(client, org, "admissions_officer")
    accepted = client.post(
        f"/api/v1/admissions/applications/{app_id}/accept",
        json={"first_instalment_paid": False},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["item"]["status"] == "accepted"
    assert accepted.json()["student"] is None
    assert _outbox(org["a"]["id"], "student_enrolled") == []

    no_ref = client.post(f"/api/v1/admissions/applications/{app_id}/enrol", json={})
    assert no_ref.status_code == 422

    enrolled = client.post(
        f"/api/v1/admissions/applications/{app_id}/enrol",
        json={"payment_reference": "CASH-77"},
    )
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json()["item"]["status"] == "enrolled"
    assert enrolled.json()["student"]["student_no"].startswith("STU-26-")
    twice = client.post(f"/api/v1/admissions/applications/{app_id}/enrol", json={"payment_reference": "CASH-77"})
    assert twice.status_code == 409

    # Reject on another application releases the seat and withdraws the offer.
    other_id = _ready(client, org, ids, base=ROHAN)
    _as(client, org, "registrar")
    assert client.post(f"/api/v1/admissions/applications/{other_id}/approve").status_code == 200
    _as(client, org, "admissions_officer")
    rejected = client.post(
        f"/api/v1/admissions/applications/{other_id}/reject",
        json={"reason": "The applicant joined another college."},
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["item"]["status"] == "rejected"
    assert body["seat_hold"]["status"] == "released"
    assert body["offer"]["status"] == "withdrawn"
    assert body["seats"]["holds"] == 0
    assert body["seats"]["free"] == body["seats"]["capacity"] - body["seats"]["enrolled"]


def test_no_seat_waiting_list_and_expiry_worker_ac1(client, org):
    ids = _bootstrap(client, org, capacity=1)
    first = _ready(client, org, ids)
    second = _ready(client, org, ids, base=ROHAN)

    _as(client, org, "registrar")
    ok = client.post(f"/api/v1/admissions/applications/{first}/approve")
    assert ok.status_code == 200, ok.text
    assert ok.json()["seats"] == {"capacity": 1, "enrolled": 0, "holds": 1, "free": 0}

    # AC1: the last seat is held, so the second approval is refused.
    no_seat = client.post(f"/api/v1/admissions/applications/{second}/approve")
    assert no_seat.status_code == 409
    error = no_seat.json()["error"]
    assert error["code"] == "NO_SEAT"
    assert error["fields"]["free_seats"] == "0"
    assert error["fields"]["waiting_list"] == "Suggested"
    assert "waiting list" in error["message"].lower()

    # The refused approval did not change anything.
    unchanged = client.get(f"/api/v1/admissions/applications/{second}").json()
    assert unchanged["item"]["status"] == "recommended"
    assert unchanged["offer"] is None
    assert unchanged["fee_plan"] is None
    assert unchanged["waiting_list"]["suggested"] is True

    _as(client, org, "admissions_officer")
    listed = client.post(f"/api/v1/admissions/applications/{second}/waitlist")
    assert listed.status_code == 200, listed.text
    assert listed.json()["item"]["status"] == "waiting_list"

    # The expiry worker runs every 5 minutes: release holds past the reply time.
    future = datetime.now(timezone.utc) + timedelta(days=settings.offer_reply_days + 1)
    result = workers.expire_offers(future)
    assert result["expired"] >= 1

    expired = client.get(f"/api/v1/admissions/applications/{first}").json()
    assert expired["item"]["status"] == "offer_expired"
    assert expired["offer"]["status"] == "expired"
    assert expired["seat_hold"]["status"] == "expired"
    assert expired["seat_hold"]["release_reason"] == "Offer reply time ended"
    assert expired["seats"] == {"capacity": 1, "enrolled": 0, "holds": 0, "free": 1}
    assert len(_outbox(org["a"]["id"], "offer_expired")) == 1

    # The waiting list entry can now get the free seat.
    _as(client, org, "registrar")
    offered = client.post(f"/api/v1/admissions/applications/{second}/approve")
    assert offered.status_code == 200, offered.text
    assert offered.json()["item"]["status"] == "offered"

    # An offer whose reply time has ended cannot be accepted.
    with owner_conn() as conn:
        conn.execute(
            "UPDATE offer SET expires_at = now() - interval '1 hour' WHERE application_id = %s",
            (second,),
        )
    _as(client, org, "admissions_officer")
    late = client.post(
        f"/api/v1/admissions/applications/{second}/accept",
        json={"first_instalment_paid": False},
    )
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "OFFER_EXPIRED"


def test_two_concurrent_approvals_cannot_take_the_last_seat(org):
    with TestClient(fastapi_app) as c:
        ids = _bootstrap(c, org, capacity=1)
        first = _ready(c, org, ids)
        second = _ready(c, org, ids, base=ROHAN)
    registrar = org["a"]["users"]["registrar"]["email"]

    def approve(app_id: str):
        with TestClient(fastapi_app) as c:
            _login(c, registrar)
            r = c.post(f"/api/v1/admissions/applications/{app_id}/approve")
            return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(approve, [first, second]))
    statuses = sorted(code for code, _ in results)
    assert statuses == [200, 409], results
    loser = next(body for code, body in results if code == 409)
    assert loser["error"]["code"] == "NO_SEAT"
    assert len(_outbox(org["a"]["id"], "offer_created")) == 1


# ---------- rules CRUD and permissions ----------


def test_eligibility_rules_are_approved_settings_with_source_and_date(client, org):
    ids = _bootstrap(client, org)
    _as(client, org, "admissions_officer")
    forbid = client.post(
        "/api/v1/admissions/rules",
        json={"programme_id": ids["programme_id"], "code": "extra", "label": "Extra", "rule_type": "min_age_years",
              "value": 17, "source": "Officer note", "effective_date": "2026-06-12"},
    )
    assert forbid.status_code == 403

    _as(client, org, "registrar")
    dup = client.post(
        "/api/v1/admissions/rules",
        json={"programme_id": ids["programme_id"], "code": "min_marks", "label": "Again", "rule_type": "min_percentage",
              "value": 50, "source": "Academic Council", "effective_date": "2026-06-12"},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE"

    bad = client.post(
        "/api/v1/admissions/rules",
        json={"programme_id": ids["programme_id"], "code": "min_marks_high", "label": "Too high", "rule_type": "min_percentage",
              "value": 150, "source": "Academic Council", "effective_date": "2026-06-12"},
    )
    assert bad.status_code == 422
    assert "value" in bad.json()["error"]["fields"]

    no_source = client.post(
        "/api/v1/admissions/rules",
        json={"programme_id": ids["programme_id"], "code": "min_marks_b", "label": "Marks", "rule_type": "min_percentage",
              "value": 50, "effective_date": "2026-06-12"},
    )
    assert no_source.status_code == 422
    assert "source" in no_source.json()["error"]["fields"]

    created = client.post(
        "/api/v1/admissions/rules",
        json={"programme_id": ids["programme_id"], "code": "min_marks_2027", "label": "Marks from 2027",
              "rule_type": "min_percentage", "value": 50, "source": "Academic Council minutes, 20 Dec 2026",
              "effective_date": "2026-12-20"},
    )
    assert created.status_code == 201, created.text
    rule = created.json()["item"]
    assert rule["version"] == 1
    assert rule["source"] == "Academic Council minutes, 20 Dec 2026"
    assert rule["effective_date"] == "2026-12-20"
    assert rule["approved_by"] == str(org["a"]["users"]["registrar"]["id"])

    updated = client.patch(
        f"/api/v1/admissions/rules/{rule['id']}",
        headers={"If-Match": '"1"'},
        json={"value": 55},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["item"]["value"] == 55.0
    assert updated.json()["item"]["version"] == 2

    stale = client.patch(
        f"/api/v1/admissions/rules/{rule['id']}",
        headers={"If-Match": '"1"'},
        json={"value": 60},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_VERSION"

    bad_patch = client.patch(
        f"/api/v1/admissions/rules/{rule['id']}",
        headers={"If-Match": '"2"'},
        json={"value": "not a number"},
    )
    assert bad_patch.status_code == 422

    listed = client.get("/api/v1/admissions/rules", params={"programme_id": ids["programme_id"]})
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 5
    assert {k["value"] for k in listed.json()["document_kinds"]} >= {"photo", "marksheet_12"}


# ---------- board, CSV export, tenant isolation ----------


def test_board_export_and_list(client, org):
    ids = _bootstrap(client, org)
    detail = _create_app(client, org, ids)
    app_id = detail["item"]["id"]

    board = client.get("/api/v1/admissions/board")
    assert board.status_code == 200
    body = board.json()
    stages = {s["key"]: s["count"] for s in body["stages"]}
    assert stages["submitted"] == 1
    assert body["enquiries_open"] == 0
    assert body["intakes"][0]["free"] == 60
    assert body["offer_reply_days"] == settings.offer_reply_days

    listing = client.get("/api/v1/admissions/applications", params={"status": "submitted", "q": "Riya"})
    assert listing.status_code == 200
    assert [i["application_no"] for i in listing.json()["items"]] == [detail["item"]["application_no"]]
    assert listing.json()["items"][0]["programme_code"] == "BCA"

    bad_filter = client.get("/api/v1/admissions/applications", params={"status": "ghost"})
    assert bad_filter.status_code == 400

    export = client.get("/api/v1/admissions/applications/export.csv")
    assert export.status_code == 200
    assert "text/csv" in export.headers["content-type"]
    lines = export.text.strip().splitlines()
    assert lines[0].startswith("application_no,applicant_name,mobile")
    assert detail["item"]["application_no"] in export.text
    assert "Riya Verma" in export.text

    seats = client.get("/api/v1/admissions/seats", params={"intake_id": ids["intake_id"]})
    assert seats.status_code == 200
    assert seats.json()["seats"]["free"] == 60

    assert client.get("/api/v1/admissions/applications/00000000-0000-0000-0000-000000000000").status_code == 404

    _as(client, org, "system_administrator")
    assert client.get("/api/v1/admissions/applications/export.csv").status_code == 403
    assert client.get("/api/v1/admissions/board").status_code == 403


def test_tenant_isolation_and_no_delete(client, org):
    ids = _bootstrap(client, org)
    detail = _create_app(client, org, ids)
    app_id = detail["item"]["id"]

    _as(client, org, "admissions_officer", "b")
    assert client.get(f"/api/v1/admissions/applications/{app_id}").status_code == 404
    assert client.get("/api/v1/admissions/applications").json()["items"] == []
    assert client.get("/api/v1/admissions/board").json()["stages"][0]["count"] == 0

    with app_connection(org["b"]["id"]) as conn:
        assert conn.execute("SELECT count(*) AS n FROM application").fetchone()["n"] == 0

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with app_connection(org["a"]["id"]) as conn:
            conn.execute("DELETE FROM application WHERE id = %s", (app_id,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with app_connection(org["a"]["id"]) as conn:
            conn.execute("DELETE FROM outbox_event")
