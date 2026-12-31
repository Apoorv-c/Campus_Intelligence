"""Checkpoint 5 tests: Campus Finance (CI-M4).

Covers: match score match-1.2 as a pure function (Riya 68, Rahul 59, Kavita 50),
auto match only at 90+ with no other candidate within 15, statement import with
opening + credits - debits = closing (TOTAL_MISMATCH refuses the whole file),
BAD_ROW with row numbers, repeat import skips known references (T-06), three
column candidates with reasons, allocate / split / not a fee, 422
OVER_ALLOCATED (AC4, T-21), earliest due first, receipts RCT-YYYY-NNNN,
credit balance, reversal entries (nothing deleted), refund and waiver two-person
rule with 403 SELF_APPROVAL, audit event and a database check (AC5, T-07),
first_instalment_paid and student_enrolled events, ledger, receipt PDF, journal
CSV, mock statement generator with the truth file apart, permissions, RLS and
no DELETE.
"""

import csv
import io
from datetime import date, timedelta
from decimal import Decimal

import psycopg
import pytest

from app.db import app_connection
from app.finance import (
    decide_auto,
    name_similarity,
    payer_name_from_narration,
    reference_found,
    score_instalment,
    scholarship_paise_for,
)
from app.mock_bank import generate as generate_statement

from .conftest import TEST_PASSWORD, owner_conn

FEE_HEADS = [
    {"code": "tuition", "label": "Tuition", "amount_paise": 4800000, "refundable": False},
    {"code": "laboratory", "label": "Laboratory", "amount_paise": 900000, "refundable": False},
    {"code": "examination", "label": "Examination", "amount_paise": 300000, "refundable": False},
    {"code": "library_deposit", "label": "Library deposit (refundable)", "amount_paise": 200000, "refundable": True},
]
SCHOLARSHIP = {"label": "Merit scholarship", "head": "tuition", "percent": 10}
INSTALMENTS = [("First instalment", 2860000, 0), ("Second instalment", 1430000, 90), ("Third instalment", 1430000, 180)]
NARRATION_RIYA = "UPI-SANJAY K VERMA-COLLEGE FEE"
TODAY = date.today()


def _login(client, email: str, password: str = TEST_PASSWORD) -> None:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text


def _as(client, org, role: str, key: str = "a") -> None:
    client.post("/api/v1/auth/logout")
    _login(client, org[key]["users"][role]["email"])


def _bootstrap_finance(org, key: str = "a") -> dict:
    org_id = org[key]["id"]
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
        structure = conn.execute(
            "INSERT INTO fee_structure (organization_id, programme_id, intake_id, name, currency, total_paise, "
            "instalments, fee_heads, scholarship) VALUES (%s, %s, %s, 'BCA Fee Structure 2026-27', 'INR', 5720000, "
            "%s::jsonb, %s::jsonb, %s::jsonb) RETURNING id",
            (
                org_id, programme["id"], intake["id"],
                '[{"label": "First instalment", "amount_paise": 2860000, "due_after_days": 0},'
                ' {"label": "Second instalment", "amount_paise": 1430000, "due_after_days": 90},'
                ' {"label": "Third instalment", "amount_paise": 1430000, "due_after_days": 180}]',
                __import__("json").dumps(FEE_HEADS),
                __import__("json").dumps(SCHOLARSHIP),
            ),
        ).fetchone()
        account = conn.execute(
            "INSERT INTO bank_account (organization_id, name, bank_name, account_number) "
            "VALUES (%s, 'Fee Collection Account', 'State Bank of India (demo)', 'DEMO-FEE-0001') RETURNING id",
            (org_id,),
        ).fetchone()
    return {
        "org_id": org_id,
        "programme_id": str(programme["id"]),
        "intake_id": str(intake["id"]),
        "fee_structure_id": str(structure["id"]),
        "bank_account_id": str(account["id"]),
    }


def _add_person(
    ids: dict,
    *,
    name: str,
    guardian: str,
    app_no: str,
    student_no: str | None = None,
    status: str = "enrolled",
    mobile: str = "9826012345",
    due_offsets: tuple[int, int, int] = (0, 90, 180),
) -> dict:
    """Application + fee plan + instalments (+ student record when enrolled)."""
    import json

    with owner_conn() as conn:
        application = conn.execute(
            """
            INSERT INTO application
                (organization_id, application_no, applicant_name, mobile, date_of_birth, programme_id,
                 intake_id, guardian_name, guardian_mobile, marks_percentage, status, enrolled_at)
            VALUES (%s, %s, %s, %s, '2008-04-12', %s, %s, %s, '9826098765', 78.6, %s,
                    CASE WHEN %s = 'enrolled' THEN now() ELSE NULL END)
            RETURNING id
            """,
            (ids["org_id"], app_no, name, mobile, ids["programme_id"], ids["intake_id"], guardian, status, status),
        ).fetchone()
        plan = conn.execute(
            """
            INSERT INTO fee_plan
                (organization_id, application_id, fee_structure_id, name, total_paise, fee_heads, scholarship_paise)
            VALUES (%s, %s, %s, 'BCA Fee Structure 2026-27', 5720000, %s::jsonb, 480000)
            RETURNING id
            """,
            (ids["org_id"], application["id"], ids["fee_structure_id"], json.dumps(FEE_HEADS)),
        ).fetchone()
        student = None
        if status == "enrolled" and student_no:
            student = conn.execute(
                """
                INSERT INTO student
                    (organization_id, student_no, application_id, full_name, date_of_birth, mobile,
                     guardian_name, guardian_mobile, programme_id, intake_id, status)
                VALUES (%s, %s, %s, %s, '2008-04-12', %s, %s, '9826098765', %s, %s, 'enrolled')
                RETURNING id, student_no, full_name
                """,
                (
                    ids["org_id"], student_no, application["id"], name, mobile, guardian,
                    ids["programme_id"], ids["intake_id"],
                ),
            ).fetchone()
            conn.execute(
                "UPDATE fee_plan SET student_id = %s WHERE id = %s", (student["id"], plan["id"])
            )
        instalment_rows = []
        for sequence, (label, amount, _default) in enumerate(INSTALMENTS, start=1):
            row = conn.execute(
                """
                INSERT INTO fee_plan_instalment
                    (organization_id, fee_plan_id, sequence, label, amount_paise, due_on)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, sequence, amount_paise, due_on
                """,
                (ids["org_id"], plan["id"], sequence, label, amount, TODAY + timedelta(days=due_offsets[sequence - 1])),
            ).fetchone()
            instalment_rows.append(row)
    return {
        "application_id": str(application["id"]),
        "fee_plan_id": str(plan["id"]),
        "student_id": str(student["id"]) if student else None,
        "student_no": student["student_no"] if student else None,
        "application_no": app_no,
        "instalments": [
            {"id": str(r["id"]), "sequence": r["sequence"], "amount_paise": r["amount_paise"], "due_on": r["due_on"].isoformat()}
            for r in instalment_rows
        ],
    }


def _csv_bytes(rows: list[tuple[str, str, str, str, str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["value_date", "direction", "amount", "bank_reference", "narration"])
    for row in rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


def _import(client, ids: dict, rows, *, opening: int = 50000000, closing: int | None = None, filename: str = "statement.csv"):
    credits = sum(int(Decimal(r[2]) * 100) for r in rows if r[1] == "credit")
    debits = sum(int(Decimal(r[2]) * 100) for r in rows if r[1] == "debit")
    if closing is None:
        closing = opening + credits - debits
    return client.post(
        "/api/v1/bank-statements",
        files={"file": (filename, _csv_bytes(rows), "text/csv")},
        data={
            "bank_account_id": ids["bank_account_id"],
            "opening_balance_paise": str(opening),
            "closing_balance_paise": str(closing),
        },
    )


def _credit_row(amount: str, ref: str, narration: str, day: str | None = None) -> tuple[str, str, str, str, str]:
    return ((day or TODAY.isoformat()), "credit", amount, ref, narration)


def _outbox(org_id: str, event_type: str) -> list[dict]:
    with app_connection(org_id) as conn:
        return conn.execute(
            "SELECT * FROM outbox_event WHERE event_type = %s ORDER BY created_at", (event_type,)
        ).fetchall()


# ---------- pure scoring function match-1.2 ----------


def test_match_score_is_a_pure_function():
    # PRD 6.4: fee heads 62,000, less 10% of tuition 4,800 = 57,200.
    assert scholarship_paise_for(FEE_HEADS, SCHOLARSHIP) == 480000
    assert sum(h["amount_paise"] for h in FEE_HEADS) - 480000 == 5720000
    assert scholarship_paise_for([], SCHOLARSHIP) == 0

    assert payer_name_from_narration(NARRATION_RIYA) == "SANJAY K VERMA"
    assert name_similarity("SANJAY K VERMA", "Sanjay Kumar Verma") == 0.90
    assert name_similarity("SANJAY K VERMA", "Suresh Verma") == 0.45
    assert name_similarity("SANJAY K VERMA", "Mahesh Jain") == 0.0
    assert reference_found(NARRATION_RIYA, "APP-2026-0187", "STU-26-0001") is None
    assert reference_found("UPI-SANJAY-APP-2026-0187", "APP-2026-0187", "STU-26-0001") == "APP-2026-0187"

    riya = {
        "amount_paise": 2860000, "paid_paise": 0, "waived_paise": 0, "due_on": TODAY,
        "application_no": "APP-2026-0187", "student_no": "STU-26-0001",
        "student_name": "Riya Verma", "guardian_name": "Sanjay Kumar Verma",
    }
    scored = score_instalment(
        payment_amount_paise=2860000, narration=NARRATION_RIYA, value_date=TODAY,
        instalment=riya, total_due_paise=5720000,
    )
    assert scored["score"] == 68
    assert scored["reasons"] == {"amount": 40, "reference": 0, "name": 18, "date": 10}

    # AC3: narration with the application number, exact amount, right name and date.
    with_ref = dict(riya, guardian_name="Sanjay Kumar Verma")
    scored_ref = score_instalment(
        payment_amount_paise=2860000, narration="UPI-SANJAY K VERMA-APP-2026-0187",
        value_date=TODAY, instalment=with_ref, total_due_paise=5720000,
    )
    assert scored_ref["score"] == 98
    assert scored_ref["reasons"]["reference"] == 30
    assert "APP-2026-0187" in scored_ref["reason_text"]["reference"]

    # Paying the total due at once: amount 15 instead of 40.
    total = score_instalment(
        payment_amount_paise=5720000, narration="NEFT-RIYA VERMA", value_date=TODAY,
        instalment=riya, total_due_paise=5720000,
    )
    assert total["reasons"]["amount"] == 15

    # Date 10 points only within 7 days of the due date.
    late = score_instalment(
        payment_amount_paise=2860000, narration=NARRATION_RIYA, value_date=TODAY + timedelta(days=8),
        instalment=riya, total_due_paise=5720000,
    )
    assert late["reasons"]["date"] == 0

    # Auto match: 90 or more AND no other candidate within 15 points.
    assert decide_auto([]) is None
    assert decide_auto([{"score": 89, "student_id": "a"}]) is None
    assert decide_auto([{"score": 90, "student_id": "a"}]) is not None
    assert decide_auto([{"score": 90, "student_id": "a"}, {"score": 80, "student_id": "b"}]) is None
    assert decide_auto([{"score": 90, "student_id": "a"}, {"score": 75, "student_id": "b"}]) is not None


# ---------- statement import ----------


def test_statement_total_mismatch_refuses_whole_file(client, org):
    ids = _bootstrap_finance(org)
    person = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")
    rows = [_credit_row("28600.00", "634412098871", NARRATION_RIYA)]
    _as(client, org, "accounts_officer")
    # T-20: closing balance is INR 1,200 short.
    credits = 2860000
    r = _import(client, ids, rows, opening=50000000, closing=50000000 + credits - 120000)
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "TOTAL_MISMATCH"
    assert "1,200" in error["message"]
    assert error["fields"]["difference_paise"] == "120000"
    assert error["fields"]["computed_closing_paise"] == str(50000000 + credits)
    with owner_conn() as conn:
        assert conn.execute("SELECT count(*) AS n FROM payment WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM bank_statement WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 0
    assert person["student_id"]


def test_bad_row_reports_row_number_and_imports_nothing(client, org):
    ids = _bootstrap_finance(org)
    _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")
    rows = [
        _credit_row("28600.00", "634412098871", NARRATION_RIYA),
        ("10-12-2026", "credit", "14300.00", "634412098872", "bad date"),
        (TODAY.isoformat(), "sideways", "14300.00", "634412098873", "bad direction"),
        (TODAY.isoformat(), "credit", "14300.444", "634412098874", "too many decimals"),
    ]
    _as(client, org, "accounts_officer")
    r = _import(client, ids, rows)
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "BAD_ROW"
    assert "Row 3" in error["message"]
    assert "row_3" in error["fields"] and "row_5" in error["fields"]
    with owner_conn() as conn:
        assert conn.execute("SELECT count(*) AS n FROM payment WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 0


def test_import_scores_candidates_and_repeat_import_skips_known(client, org):
    ids = _bootstrap_finance(org)
    riya = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001", mobile="9826012345")
    rahul = _add_person(ids, name="Rahul Verma", guardian="Suresh Verma", app_no="APP-2026-0171", student_no="STU-26-0002", mobile="9826012346")
    kavita = _add_person(ids, name="Kavita Jain", guardian="Mahesh Jain", app_no="APP-2026-0192", student_no="STU-26-0003", mobile="9826012347")

    # T-05: an uncertain payment for Riya, Rahul and Kavita. Nothing matches automatically.
    _as(client, org, "accounts_officer")
    rows = [
        _credit_row("28600.00", "634412098871", NARRATION_RIYA),
        _credit_row("14300.00", "634412098872", "NEFT-UNKNOWN SHOP-COLLEGE FEE"),
    ]
    r = _import(client, ids, rows)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["lines"] == 2
    assert body["new"] == 2
    assert body["already_known"] == 0
    assert body["matched"] == 0
    assert body["in_queue"] == 2
    assert body["credits_paise"] == 2860000 + 1430000

    payments = client.get("/api/v1/payments?status=unmatched").json()["items"]
    line = next(p for p in payments if p["bank_reference"] == "634412098871")
    assert line["status"] == "unmatched"
    assert line["match_score"] == 68

    cands = client.get(f"/api/v1/payments/{line['id']}/candidates")
    assert cands.status_code == 200, cands.text
    data = cands.json()
    assert data["formula"] == "match-1.2"
    assert data["automatic_from"] == 90
    assert data["auto"]["matched"] is False
    scores = [(c["name"], c["score"]) for c in data["candidates"]]
    assert scores[:3] == [("Riya Verma", 68), ("Rahul Verma", 59), ("Kavita Jain", 50)]
    top = data["candidates"][0]
    assert top["reasons"] == {"amount": 40, "reference": 0, "name": 18, "date": 10}
    assert "Equal to the open amount" in top["reason_text"]["amount"]
    assert top["student_id"] == riya["student_id"]
    # Nothing was allocated by itself.
    with owner_conn() as conn:
        assert conn.execute("SELECT count(*) AS n FROM payment_allocation WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 0

    # T-06: the same CSV again makes no new payment.
    again = _import(client, ids, rows)
    assert again.status_code == 201, again.text
    body = again.json()
    assert body["new"] == 0
    assert body["already_known"] == 2
    assert body["lines"] == 2
    with owner_conn() as conn:
        assert conn.execute("SELECT count(*) AS n FROM payment WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 2
    assert rahul["student_id"] and kavita["student_id"]


def test_reference_found_auto_matches_with_reason(client, org):
    ids = _bootstrap_finance(org)
    riya = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")
    _add_person(ids, name="Rahul Verma", guardian="Suresh Verma", app_no="APP-2026-0171", student_no="STU-26-0002", mobile="9826012346")

    _as(client, org, "accounts_officer")
    rows = [_credit_row("28600.00", "634412098871", "UPI-SANJAY K VERMA-APP-2026-0187-COLLEGE FEE")]
    r = _import(client, ids, rows)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["matched"] == 1
    assert body["in_queue"] == 0

    payments = client.get("/api/v1/payments?status=matched").json()["items"]
    assert len(payments) == 1
    payment = payments[0]
    assert payment["match_formula"] == "match-1.2"
    assert payment["match_score"] == 98
    detail = client.get(f"/api/v1/payments/{payment['id']}").json()
    assert detail["payment"]["amount_paise"] == 2860000
    assert detail["allocations"][0]["kind"] == "instalment"
    assert detail["allocations"][0]["amount_paise"] == 2860000
    assert detail["allocations"][0]["receipt_no"].startswith(f"RCT-{TODAY.year}-")
    assert detail["allocations"][0]["formula_version"] == "match-1.2"

    ledger = client.get(f"/api/v1/finance/students/{riya['student_id']}/ledger")
    assert ledger.status_code == 200, ledger.text
    data = ledger.json()
    assert data["summary"]["total_paise"] == 5720000
    assert data["summary"]["gross_paise"] == 6200000
    assert data["summary"]["scholarship_paise"] == 480000
    assert data["summary"]["paid_paise"] == 2860000
    assert data["summary"]["due_paise"] == 2860000
    assert data["plan"]["instalments"][0]["status"] == "paid"
    assert data["plan"]["instalments"][0]["payment_reference"] == "634412098871"
    assert data["plan"]["instalments"][1]["status"] == "due"

    # Student was enrolled in setup: only first_instalment_paid is new.
    events = [e["event_type"] for e in _outbox_rows(ids["org_id"])]
    assert "first_instalment_paid" in events
    first_event = _outbox(ids["org_id"], "first_instalment_paid")[0]
    assert first_event["payload"]["student_id"] == riya["student_id"]
    assert first_event["payload"]["amount_paise"] == 2860000

    with app_connection(ids["org_id"]) as conn:
        audit = conn.execute(
            "SELECT action, data FROM audit_event WHERE action = 'finance.payment.allocated'"
        ).fetchall()
    assert audit and audit[-1]["data"]["auto"] is True
    assert audit[-1]["data"]["score"] == 98


def _outbox_rows(org_id: str) -> list[dict]:
    with app_connection(org_id) as conn:
        return conn.execute("SELECT event_type FROM outbox_event ORDER BY created_at").fetchall()


# ---------- allocation, split, credit, not a fee, reversal ----------


def _match_payment(client, ids: dict, rows, **kwargs):
    r = _import(client, ids, rows, **kwargs)
    assert r.status_code == 201, r.text
    return r.json()


def test_over_allocated_and_due_first_with_receipt(client, org):
    ids = _bootstrap_finance(org)
    riya = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")
    rahul = _add_person(ids, name="Rahul Verma", guardian="Suresh Verma", app_no="APP-2026-0171", student_no="STU-26-0002", mobile="9826012346")
    _as(client, org, "accounts_officer")
    _match_payment(client, ids, [_credit_row("28600.00", "634412098871", NARRATION_RIYA)])
    payment = client.get("/api/v1/payments?status=unmatched").json()["items"][0]

    # Idempotency-Key is required (PRD 12.4).
    missing_key = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={"student_id": riya["student_id"]},
    )
    assert missing_key.status_code == 422
    assert "Idempotency-Key" in missing_key.json()["error"]["fields"]

    # T-21 / AC4: 28,600 to Riya and 100 to Rahul is more than the payment.
    over = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={
            "allocations": [
                {"instalment_id": riya["instalments"][0]["id"], "amount_paise": 2860000},
                {"instalment_id": rahul["instalments"][0]["id"], "amount_paise": 10000},
            ],
            "note": "Split try",
        },
        headers={"Idempotency-Key": "over-1"},
    )
    assert over.status_code == 422, over.text
    err = over.json()["error"]
    assert err["code"] == "OVER_ALLOCATED"
    assert err["fields"]["requested_paise"] == "2870000"
    assert err["fields"]["over_paise"] == "10000"

    # A part bigger than the amount due on the instalment is also OVER_ALLOCATED.
    too_much = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={"allocations": [{"instalment_id": riya["instalments"][0]["id"], "amount_paise": 2870000}]},
        headers={"Idempotency-Key": "over-2"},
    )
    assert too_much.status_code == 422
    assert too_much.json()["error"]["code"] == "OVER_ALLOCATED"

    # Match to Riya: earliest due first, whole payment, one receipt.
    ok = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={"student_id": riya["student_id"], "note": "Called registered number, last 4 digits agree"},
        headers={"Idempotency-Key": "match-1"},
    )
    assert ok.status_code == 200, ok.text
    match = ok.json()
    assert match["status"] == "receipted"
    assert match["auto"] is False
    assert match["receipt_no"] == f"RCT-{TODAY.year}-0001"
    assert match["student"]["student_no"] == "STU-26-0001"
    assert match["allocations"][0]["instalment_id"] == riya["instalments"][0]["id"]
    assert match["allocations"][0]["amount_paise"] == 2860000
    assert "first_instalment_paid" in match["events"]

    # Same Idempotency-Key returns the same answer and makes no second receipt.
    repeat = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={"student_id": riya["student_id"]},
        headers={"Idempotency-Key": "match-1"},
    )
    assert repeat.status_code == 200
    assert repeat.json()["receipt_no"] == match["receipt_no"]
    with owner_conn() as conn:
        assert conn.execute("SELECT count(*) AS n FROM receipt WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 1
        assert conn.execute("SELECT count(*) AS n FROM payment_allocation WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 1

    # A matched payment cannot take more.
    again = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={"student_id": riya["student_id"]},
        headers={"Idempotency-Key": "match-2"},
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "ALREADY_MATCHED"
    cands = client.get(f"/api/v1/payments/{payment['id']}/candidates")
    assert cands.status_code == 409 and cands.json()["error"]["code"] == "ALREADY_MATCHED"

    # Receipt list, PDF and journal CSV.
    receipts = client.get("/api/v1/receipts").json()["items"]
    assert len(receipts) == 1
    assert receipts[0]["receipt_no"] == match["receipt_no"]
    pdf = client.get(f"/api/v1/receipts/{receipts[0]['id']}/pdf")
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF-1.4")
    assert match["receipt_no"].encode() in pdf.content
    journal = client.get("/api/v1/finance/journal.csv")
    assert journal.status_code == 200
    assert journal.headers["content-type"].startswith("text/csv")
    lines = journal.text.strip().splitlines()
    assert lines[0].startswith("entry_date,entry_type,receipt_no")
    assert any(match["receipt_no"] in line and "2860000" in line for line in lines[1:])


def test_split_payment_credit_balance_and_ledger(client, org):
    ids = _bootstrap_finance(org)
    riya = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")
    rahul = _add_person(ids, name="Rahul Verma", guardian="Suresh Verma", app_no="APP-2026-0171", student_no="STU-26-0002", mobile="9826012346")
    _as(client, org, "accounts_officer")

    # One payment of INR 50,000 for two children, with INR 5,000 kept as Riya's credit.
    _match_payment(client, ids, [_credit_row("50000.00", "634412098999", "UPI-SANJAY K VERMA-COLLEGE FEE")])
    payment = client.get("/api/v1/payments?status=unmatched").json()["items"][0]
    r = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={
            "allocations": [
                {"instalment_id": riya["instalments"][0]["id"], "amount_paise": 2860000},
                {"instalment_id": rahul["instalments"][0]["id"], "amount_paise": 1430000},
            ],
            "credit": [{"student_id": riya["student_id"], "amount_paise": 500000}],
            "note": "One transfer for two children",
        },
        headers={"Idempotency-Key": "split-1"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "partly_allocated"
    assert body["receipt_no"] is None
    assert len(body["receipts"]) == 2
    assert {x["student_no"] for x in body["receipts"]} == {"STU-26-0001", "STU-26-0002"}
    assert sum(x["amount_paise"] for x in body["receipts"]) == 2860000 + 1430000 + 500000
    assert body["payment"]["allocated_paise"] == 4790000
    assert body["payment"]["unallocated_paise"] == 210000
    numbers = sorted(x["receipt_no"] for x in body["receipts"])
    assert numbers == [f"RCT-{TODAY.year}-0001", f"RCT-{TODAY.year}-0002"]

    riya_ledger = client.get(f"/api/v1/finance/students/{riya['student_id']}/ledger").json()
    assert riya_ledger["summary"]["paid_paise"] == 2860000
    assert riya_ledger["summary"]["credited_paise"] == 500000
    assert riya_ledger["summary"]["credit_paise"] == 500000
    assert riya_ledger["summary"]["due_paise"] == 2860000
    kinds = [e["kind"] for e in riya_ledger["entries"]]
    assert kinds == ["charge", "charge", "charge", "payment", "credit"]
    last = riya_ledger["entries"][-1]
    assert last["balance_paise"] == riya_ledger["summary"]["due_paise"] - riya_ledger["summary"]["credit_paise"]

    rahul_ledger = client.get(f"/api/v1/finance/students/{rahul['student_id']}/ledger").json()
    assert rahul_ledger["summary"]["paid_paise"] == 1430000
    assert rahul_ledger["summary"]["due_paise"] == 5720000 - 1430000
    inst1 = rahul_ledger["plan"]["instalments"][0]
    assert inst1["status"] == "partly_paid"
    assert inst1["paid_paise"] == 1430000

    # Search students shows due and credit.
    found = client.get("/api/v1/finance/students?q=Riya")
    assert found.status_code == 200
    item = found.json()["items"][0]
    assert item["student_no"] == "STU-26-0001"
    assert item["due_paise"] == 2860000
    assert item["credit_paise"] == 500000


def test_overpayment_keeps_credit_due_first(client, org):
    ids = _bootstrap_finance(org)
    riya = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")
    _as(client, org, "accounts_officer")
    _match_payment(client, ids, [_credit_row("60000.00", "634412098001", "NEFT-RIYA VERMA-COLLEGE FEE")])
    payment = client.get("/api/v1/payments?status=unmatched").json()["items"][0]
    r = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={"student_id": riya["student_id"]},
        headers={"Idempotency-Key": "overpay-1"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "receipted"
    kinds = [a["kind"] for a in body["allocations"]]
    assert kinds == ["instalment", "instalment", "instalment", "credit"]
    amounts = [a["amount_paise"] for a in body["allocations"]]
    assert amounts == [2860000, 1430000, 1430000, 280000]
    ledger = client.get(f"/api/v1/finance/students/{riya['student_id']}/ledger").json()
    assert ledger["summary"]["due_paise"] == 0
    assert ledger["summary"]["credit_paise"] == 280000
    assert [i["status"] for i in ledger["plan"]["instalments"]] == ["paid", "paid", "paid"]


def test_not_a_fee_and_reversal_keeps_rows(client, org):
    ids = _bootstrap_finance(org)
    riya = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")
    _as(client, org, "accounts_officer")
    _match_payment(client, ids, [
        _credit_row("28600.00", "634412098871", NARRATION_RIYA),
        _credit_row("1500.00", "634412098872", "UPI-RANDOM SHOP"),
    ])
    items = client.get("/api/v1/payments?status=unmatched").json()["items"]
    matched_line = next(p for p in items if p["bank_reference"] == "634412098871")
    shop_line = next(p for p in items if p["bank_reference"] == "634412098872")

    # Not a fee needs a reason.
    no_reason = client.post(f"/api/v1/payments/{shop_line['id']}/not-a-fee", json={"reason": ""})
    assert no_reason.status_code == 422
    marked = client.post(f"/api/v1/payments/{shop_line['id']}/not-a-fee", json={"reason": "Shop payment, not a fee"})
    assert marked.status_code == 200, marked.text
    assert marked.json()["payment"]["status"] == "not_fee"
    cands = client.get(f"/api/v1/payments/{shop_line['id']}/candidates")
    assert cands.status_code == 409

    # Match the first line, then reverse it: nothing is deleted.
    ok = client.post(
        f"/api/v1/payments/{matched_line['id']}/allocations",
        json={"student_id": riya["student_id"]},
        headers={"Idempotency-Key": "rev-1"},
    )
    assert ok.status_code == 200, ok.text
    allocation_id = ok.json()["allocations"][0]["id"]
    receipt_id = ok.json()["receipts"][0]["id"]

    no_reason_rev = client.post(f"/api/v1/payment-allocations/{allocation_id}/reversal", json={"reason": "x"})
    assert no_reason_rev.status_code == 422
    rev = client.post(
        f"/api/v1/payment-allocations/{allocation_id}/reversal",
        json={"reason": "Cheque returned by the bank"},
    )
    assert rev.status_code == 200, rev.text
    rev_body = rev.json()
    assert rev_body["reversal"]["amount_paise"] == 2860000
    assert rev_body["instalment"]["status"] == "due"
    assert rev_body["instalment"]["paid_paise"] == 0
    assert rev_body["payment"]["status"] == "unmatched"
    assert rev_body["payment"]["allocated_paise"] == 0

    # The old allocation and the receipt stay visible.
    detail = client.get(f"/api/v1/payments/{matched_line['id']}").json()
    assert len(detail["allocations"]) == 1
    assert detail["allocations"][0]["status"] == "reversed"
    assert detail["allocations"][0]["reversal_reason"] == "Cheque returned by the bank"
    assert detail["allocations"][0]["receipt_no"] == ok.json()["receipt_no"]
    assert client.get("/api/v1/receipts").json()["items"]
    assert receipt_id

    ledger = client.get(f"/api/v1/finance/students/{riya['student_id']}/ledger").json()
    assert ledger["summary"]["paid_paise"] == 0
    assert ledger["summary"]["reversed_paise"] == 2860000
    assert ledger["summary"]["due_paise"] == 5720000
    kinds = [e["kind"] for e in ledger["entries"]]
    assert kinds == ["charge", "charge", "charge", "payment", "reversal"]
    assert ledger["entries"][-1]["balance_paise"] == 5720000

    # A second reversal is refused.
    again = client.post(
        f"/api/v1/payment-allocations/{allocation_id}/reversal",
        json={"reason": "Try again"},
    )
    assert again.status_code == 409
    with owner_conn() as conn:
        assert conn.execute("SELECT count(*) AS n FROM reversal WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 1
        assert conn.execute("SELECT count(*) AS n FROM payment_allocation WHERE organization_id = %s", (ids["org_id"],)).fetchone()["n"] == 1
    events = _outbox_rows(ids["org_id"])
    assert any(e["event_type"] == "payment_reversed" for e in events)


# ---------- refunds, waivers and the two-person rule ----------


def test_refund_needs_two_people_ac5_t07(client, org):
    ids = _bootstrap_finance(org)
    riya = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")
    _as(client, org, "accounts_officer")
    _match_payment(client, ids, [_credit_row("60000.00", "634412098001", "NEFT-RIYA VERMA")])
    payment = client.get("/api/v1/payments?status=unmatched").json()["items"][0]
    match = client.post(
        f"/api/v1/payments/{payment['id']}/allocations",
        json={"student_id": riya["student_id"]},
        headers={"Idempotency-Key": "refund-setup"},
    )
    assert match.status_code == 200, match.text

    # A refund bigger than the credit balance is refused.
    too_big = client.post(
        "/api/v1/approvals",
        json={"kind": "refund", "student_id": riya["student_id"], "amount_paise": 300000, "reason": "Extra money paid"},
    )
    assert too_big.status_code == 422
    assert too_big.json()["error"]["code"] == "OVER_REFUND"

    created = client.post(
        "/api/v1/approvals",
        json={"kind": "refund", "student_id": riya["student_id"], "amount_paise": 200000, "reason": "Extra money paid"},
    )
    assert created.status_code == 201, created.text
    approval = created.json()["item"]
    assert approval["status"] == "pending"
    assert approval["requested_by"] == str(org["a"]["users"]["accounts_officer"]["id"])

    # AC5 / T-07: the same person approves -> 403 SELF_APPROVAL, with an audit event.
    self_try = client.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        json={"decision": "approve", "note": "Mine"},
    )
    assert self_try.status_code == 403, self_try.text
    assert self_try.json()["error"]["code"] == "SELF_APPROVAL"
    with app_connection(ids["org_id"]) as conn:
        audit = conn.execute(
            "SELECT action, data FROM audit_event WHERE action = 'finance.approval.self_approval_blocked'"
        ).fetchall()
        row = conn.execute("SELECT status FROM finance_approval WHERE id = %s", (approval["id"],)).fetchone()
    assert len(audit) == 1
    assert audit[0]["data"]["decision"] == "approve"
    assert row["status"] == "pending"

    # The database also refuses to store the same person as requester and approver.
    with owner_conn() as conn:
        try:
            conn.execute(
                "UPDATE finance_approval SET decided_by = requested_by, status = 'approved' WHERE id = %s",
                (approval["id"],),
            )
            assert False, "the check constraint should refuse a self approval"
        except psycopg.errors.CheckViolation:
            conn.rollback()

    # Finance head sees the queue (CI-S13) and approves. Credit 2,800 -> 800 rupees.
    _as(client, org, "finance_head")
    pending = client.get("/api/v1/approvals?status=pending")
    assert pending.status_code == 200, pending.text
    assert [x["id"] for x in pending.json()["items"]] == [approval["id"]]
    assert pending.json()["items"][0]["student_no"] == "STU-26-0001"
    assert pending.json()["items"][0]["requested_by_name"] == "Test accounts_officer"

    decided = client.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        json={"decision": "approve", "note": "Checked the transfer"},
    )
    assert decided.status_code == 200, decided.text
    body = decided.json()["item"]
    assert body["status"] == "approved"
    assert body["decided_by"] == str(org["a"]["users"]["finance_head"]["id"])
    ledger = client.get(f"/api/v1/finance/students/{riya['student_id']}/ledger").json()
    assert ledger["summary"]["credit_paise"] == 80000
    assert ledger["summary"]["refunded_paise"] == 200000
    assert ledger["entries"][-1]["kind"] == "refund"
    assert ledger["entries"][-1]["balance_paise"] == ledger["summary"]["due_paise"] - ledger["summary"]["credit_paise"]
    assert any(e["event_type"] == "refund_approved" for e in _outbox_rows(ids["org_id"]))

    # Deciding again is refused.
    second = client.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        json={"decision": "reject"},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "INVALID_STATE"


def test_waiver_approval_and_permissions(client, org):
    ids = _bootstrap_finance(org)
    riya = _add_person(ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")

    # Finance head cannot create a request (no finance.allocate) and cannot import.
    _as(client, org, "finance_head")
    make = client.post(
        "/api/v1/approvals",
        json={"kind": "waiver", "student_id": riya["student_id"], "instalment_id": riya["instalments"][1]["id"], "amount_paise": 100000, "reason": "Staff ward"},
    )
    assert make.status_code == 403
    head_import = _import(client, ids, [_credit_row("100.00", "634410000001", "UPI-TEST")])
    assert head_import.status_code == 403

    _as(client, org, "accounts_officer")
    # A waiver needs the instalment id and cannot pass the amount due.
    missing_inst = client.post(
        "/api/v1/approvals",
        json={"kind": "waiver", "student_id": riya["student_id"], "amount_paise": 100000, "reason": "Staff ward"},
    )
    assert missing_inst.status_code == 422
    created = client.post(
        "/api/v1/approvals",
        json={
            "kind": "waiver",
            "student_id": riya["student_id"],
            "instalment_id": riya["instalments"][1]["id"],
            "amount_paise": 100000,
            "reason": "Staff ward concession",
        },
    )
    assert created.status_code == 201, created.text
    approval = created.json()["item"]
    assert approval["instalment_label"].startswith("Instalment 2")

    # Another accounts user cannot decide either (no approve permission, not the requester).
    # Use the finance head for the proper approval.
    _as(client, org, "finance_head")
    decided = client.post(f"/api/v1/approvals/{approval['id']}/decision", json={"decision": "approve"})
    assert decided.status_code == 200, decided.text
    ledger = client.get(f"/api/v1/finance/students/{riya['student_id']}/ledger").json()
    inst2 = ledger["plan"]["instalments"][1]
    assert inst2["waived_paise"] == 100000
    assert inst2["due_paise"] == 1430000 - 100000
    assert inst2["status"] == "partly_paid"
    assert ledger["summary"]["waived_paise"] == 100000
    assert ledger["summary"]["due_paise"] == 5720000 - 100000
    assert any(e["kind"] == "waiver" for e in ledger["entries"])

    # Accounts officer cannot open approvals for a refund, but can read the queue.
    _as(client, org, "accounts_officer")
    assert client.get("/api/v1/approvals?status=all").status_code == 200

    # Other roles are kept out of finance.
    for role in ("registrar", "admissions_officer", "system_administrator"):
        _as(client, org, role)
        assert client.get("/api/v1/payments").status_code == 403, role
        assert client.get("/api/v1/finance/overview").status_code == 403, role
        assert client.get("/api/v1/approvals").status_code == 403, role


def test_accept_then_bank_payment_enrols_and_emits_events(client, org):
    ids = _bootstrap_finance(org)
    accepted = _add_person(
        ids, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0199", status="accepted",
    )
    assert accepted["student_id"] is None

    _as(client, org, "accounts_officer")
    # No student yet: the candidate is the accepted application.
    rows = [_credit_row("28600.00", "634412098871", "UPI-SANJAY K VERMA-APP-2026-0199-COLLEGE FEE")]
    r = _import(client, ids, rows)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["matched"] == 1

    with owner_conn() as conn:
        application = conn.execute(
            "SELECT status FROM application WHERE id = %s", (accepted["application_id"],)
        ).fetchone()
        student = conn.execute(
            "SELECT id, student_no, full_name FROM student WHERE application_id = %s", (accepted["application_id"],)
        ).fetchone()
        plan = conn.execute("SELECT student_id FROM fee_plan WHERE id = %s", (accepted["fee_plan_id"],)).fetchone()
    assert application["status"] == "enrolled"
    assert student is not None
    assert student["student_no"].startswith("STU-")
    assert str(plan["student_id"]) == str(student["id"])

    events = [e["event_type"] for e in _outbox_rows(ids["org_id"])]
    assert "first_instalment_paid" in events
    assert "student_enrolled" in events
    enrolled_event = _outbox(ids["org_id"], "student_enrolled")[0]
    assert str(enrolled_event["entity_id"]) == str(student["id"])
    first_event = _outbox(ids["org_id"], "first_instalment_paid")[0]
    assert str(first_event["entity_id"]) == str(student["id"])
    assert first_event["payload"]["application_no"] == "APP-2026-0199"

    ledger = client.get(f"/api/v1/finance/students/{student['id']}/ledger")
    assert ledger.status_code == 200, ledger.text
    assert ledger.json()["summary"]["due_paise"] == 2860000
    assert ledger.json()["plan"]["instalments"][0]["status"] == "paid"

    # The payment detail shows the receipt and the allocation.
    payment = client.get("/api/v1/payments?status=matched").json()["items"][0]
    detail = client.get(f"/api/v1/payments/{payment['id']}").json()
    assert detail["allocations"][0]["receipt_no"] == f"RCT-{TODAY.year}-0001"


def test_tenant_isolation_no_delete_and_overview(client, org):
    ids_a = _bootstrap_finance(org, "a")
    ids_b = _bootstrap_finance(org, "b")
    riya = _add_person(ids_a, name="Riya Verma", guardian="Sanjay Kumar Verma", app_no="APP-2026-0187", student_no="STU-26-0001")

    _as(client, org, "accounts_officer", "a")
    assert _import(client, ids_a, [_credit_row("28600.00", "634412098871", NARRATION_RIYA)]).status_code == 201
    payment_a = client.get("/api/v1/payments?status=unmatched").json()["items"][0]
    overview = client.get("/api/v1/finance/overview").json()
    assert overview["queue"] == 1
    assert overview["unmatched_paise"] == 2860000
    assert overview["last_statement"]["lines"] == 1
    assert overview["match_formula"] == "match-1.2"
    assert overview["auto_match_from"] == 90

    # Org B cannot see org A's payment, student or bank account (row level security).
    _as(client, org, "accounts_officer", "b")
    assert client.get(f"/api/v1/payments/{payment_a['id']}/candidates").status_code == 404
    assert client.get(f"/api/v1/finance/students/{riya['student_id']}/ledger").status_code == 404
    assert client.get("/api/v1/payments").json()["items"] == []
    # Using org A's bank account from org B gives 404.
    r = client.post(
        "/api/v1/bank-statements",
        files={"file": ("s.csv", _csv_bytes([_credit_row("100.00", "634410000099", "UPI-TEST")]), "text/csv")},
        data={
            "bank_account_id": ids_a["bank_account_id"],
            "opening_balance_paise": "0",
            "closing_balance_paise": "10000",
        },
    )
    assert r.status_code == 404

    # The application role has no DELETE grant.
    with owner_conn() as conn:
        conn.execute("SET ROLE campus_app")
        conn.execute("SELECT set_config('app.organization_id', %s, true)", (str(ids_a["org_id"]),))
        try:
            conn.execute("DELETE FROM payment")
            assert False, "campus_app must not delete payments"
        except psycopg.errors.InsufficientPrivilege:
            conn.rollback()


# ---------- mock statement generator (PRD 16.1) ----------


def test_mock_statement_generator_keeps_truth_apart():
    first = generate_statement(lines=10, seed=11, today=date(2026, 12, 10))
    first_rows = list(csv.DictReader(io.StringIO(first["statement_csv"])))
    assert len(first_rows) == first["lines"]
    assert list(first_rows[0].keys()) == ["value_date", "direction", "amount", "bank_reference", "narration"]
    assert "correct_owner" not in first["statement_csv"]
    assert first["opening_paise"] + first["credits_paise"] - first["debits_paise"] == first["computed_closing_paise"]
    assert first["closing_paise"] == first["computed_closing_paise"]

    truth_rows = list(csv.DictReader(io.StringIO(first["truth_csv"])))
    assert len(truth_rows) == len(first_rows)
    assert list(truth_rows[0].keys()) == ["line_no", "bank_reference", "correct_owner", "expected_amount_paise"]
    statement_refs = [r["bank_reference"] for r in first_rows]
    assert len(statement_refs) == len(set(statement_refs))
    assert {r["bank_reference"] for r in truth_rows} == set(statement_refs)
    # 45% of lines (by default) carry a reference in the narration.
    assert any("APP-2026-" in r["narration"] for r in first_rows)
    assert any(r["direction"] == "debit" for r in first_rows)

    # Repeat lines come from an earlier file; wrong_total breaks the closing by INR 1,200.
    second = generate_statement(
        lines=10, seed=11, today=date(2026, 12, 11), repeat_rows=first_rows, repeat_lines=3, wrong_total=True,
    )
    second_rows = list(csv.DictReader(io.StringIO(second["statement_csv"])))
    second_refs = {r["bank_reference"] for r in second_rows}
    assert set(statement_refs[:3]) <= second_refs
    assert second["closing_paise"] == second["computed_closing_paise"] - 120000
    second_truth = list(csv.DictReader(io.StringIO(second["truth_csv"])))
    assert len(second_truth) == len(second_rows)
