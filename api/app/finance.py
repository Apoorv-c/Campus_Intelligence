"""Campus Finance (PRD 3.3, 6.4 CI-M4, 9.3 CI-S3, 12.4, 16.1).

Path: fee structure -> fee plan -> instalment -> bank statement CSV import ->
match score with reasons -> allocate / split / not a fee -> receipt ->
student ledger -> reversal, refund and waiver approvals.

Rules kept here:
- Money is integer paise. Rupees on screen only.
- Import check: opening + credits - debits = closing. A mismatch refuses the
  whole file (422 TOTAL_MISMATCH with the difference).
- Unique (bank_account, bank_reference) stops a repeat import. Known lines are
  skipped and counted.
- Match score "match-1.2" (100 points): amount 40 (15 if equal to the total
  due), reference 30, name 20, date 10. Auto match only at 90 or more and no
  other candidate within 15 points.
- Allocation order: earliest due first, unless the payer stated otherwise.
  The sum of allocations never exceeds the payment: 422 OVER_ALLOCATED.
- Nothing is deleted. A wrong match gets a reversal entry; the old allocation
  stays visible and the instalment opens again.
- Payment more than due: the rest stays as credit in the student account.
- Refund needs two people: 403 SELF_APPROVAL for the requester, plus a
  database check constraint. The blocked try is written to the audit log.
- Paying instalment 1 in full makes the student record and the
  first_instalment_paid / student_enrolled outbox events in the same
  transaction.
"""

from __future__ import annotations

import csv
import difflib
import io
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response

from .admissions import scholarship_paise_for  # re-exported for the finance tests and ledger
from .auth import CurrentUser, require_permission
from .config import settings
from .db import app_connection, write_audit
from .errors import AppError
from .paging import decode_cursor, encode_cursor, page_params
from .pdf_tools import simple_pdf
from .permissions import has_permission

router = APIRouter()

STATEMENT_HEADER = ["value_date", "direction", "amount", "bank_reference", "narration"]
NARRATION_MODES = {"UPI", "NEFT", "IMPS", "RTGS", "CHQ", "CHEQUE", "ATM", "POS"}
PAYMENT_STATUS_LABELS = {
    "unmatched": "In queue",
    "partly_allocated": "Partly allocated",
    "matched": "Matched",
    "not_fee": "Not a fee",
}
ALLOCATION_KEY_SCOPE = "payment_allocation"


# ---------- small helpers ----------


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _iso(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _uuid_path(raw: str, label: str) -> str:
    try:
        return str(UUID(str(raw)))
    except ValueError as exc:
        raise AppError(404, "NOT_FOUND", f"{label} not found.") from exc


def _one(conn, sql: str, args: tuple = ()) -> dict | None:
    return conn.execute(sql, args).fetchone()


def _rupees(paise: int) -> str:
    paise = int(paise)
    sign = "-" if paise < 0 else ""
    value = abs(paise)
    if value % 100 == 0:
        return f"{sign}{value // 100:,}"
    return f"{sign}{value // 100:,}.{value % 100:02d}"


def _audit(
    conn,
    user: CurrentUser,
    request: Request,
    action: str,
    entity_type: str,
    entity_id: Any,
    summary: str,
    data: dict | None = None,
) -> None:
    write_audit(
        conn,
        organization_id=user.organization_id,
        actor_user_id=user.user_id,
        actor_role=user.role_code,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        summary=summary,
        data=data,
        request_id=_request_id(request),
        ip=_ip(request),
    )


def _outbox(conn, organization_id: str, event_type: str, entity_type: str, entity_id: str, payload: dict) -> None:
    conn.execute(
        "INSERT INTO outbox_event (organization_id, event_type, entity_type, entity_id, payload) "
        "VALUES (%s, %s, %s, %s, %s::jsonb)",
        (organization_id, event_type, entity_type, entity_id, json.dumps(payload, default=str)),
    )


def _parse_amount_paise(raw: Any, field: str, errors: dict[str, str]) -> int | None:
    if isinstance(raw, bool) or raw in (None, ""):
        errors[field] = "Send a whole number of paise, for example 2860000."
        return None
    try:
        value = int(str(raw).strip())
    except ValueError:
        errors[field] = "Send a whole number of paise, for example 2860000."
        return None
    if value <= 0:
        errors[field] = "The amount must be more than zero."
        return None
    if value > 10**13:
        errors[field] = "The amount is too large."
        return None
    return value


def _clean_note(raw: Any, max_len: int = 300) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    return text[:max_len]


# ---------- pure scoring function match-1.2 (PRD 6.4) ----------


def name_tokens(text: str | None) -> list[str]:
    return re.findall(r"[A-Za-z]+", (text or "").upper())


def name_similarity(payer_name: str | None, target_name: str | None) -> float:
    """Similarity of payer name and student or guardian name, from 0 to 1.

    Rule (documented in the decision note):
    - surname equal: 0.45
    - first name close (difflib ratio at least 0.7): up to 0.45
    Riya Verma / guardian Sanjay Kumar Verma with payer "SANJAY K VERMA": 0.90.
    Rahul Verma / guardian Suresh Verma: 0.45. Kavita Jain / guardian Mahesh Jain: 0.
    """
    payer = name_tokens(payer_name)
    target = name_tokens(target_name)
    if not payer or not target:
        return 0.0
    surname = 1.0 if payer[-1] == target[-1] else 0.0
    ratio = difflib.SequenceMatcher(None, payer[0], target[0]).ratio()
    first = ratio if ratio >= 0.7 else 0.0
    return round(0.45 * surname + 0.45 * first, 2)


def payer_name_from_narration(narration: str | None) -> str:
    """Payer name inside a bank narration: UPI-SANJAY K VERMA-COLLEGE FEE -> SANJAY K VERMA."""
    text = narration or ""
    parts = [p.strip() for p in re.split(r"[-|/]", text) if p.strip()]
    if len(parts) >= 2 and parts[0].upper() in NARRATION_MODES:
        return parts[1]
    return text


def _compact(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def reference_found(narration: str | None, application_no: str | None, student_no: str | None) -> str | None:
    haystack = _compact(narration)
    for token in (application_no, student_no):
        needle = _compact(token)
        if needle and needle in haystack:
            return token
    return None


def score_instalment(
    *,
    payment_amount_paise: int,
    narration: str | None,
    value_date: date,
    instalment: dict,
    total_due_paise: int,
    window_days: int | None = None,
) -> dict:
    """Score one open instalment for one bank line (pure function, no database).

    amount 40: equal to the open amount of this instalment (15 if equal to the
    total due on the fee plan). reference 30: application number or student
    number in the narration. name 20: name similarity x 20. date 10: within
    7 days of the due date.
    """
    if window_days is None:
        window_days = settings.match_date_window_days
    due = int(instalment["amount_paise"]) - int(instalment.get("paid_paise") or 0) - int(instalment.get("waived_paise") or 0)
    payer = payer_name_from_narration(narration)
    if payment_amount_paise == due:
        amount_points, amount_text = 40, f"Equal to the open amount ({_rupees(due)})"
    elif payment_amount_paise == total_due_paise:
        amount_points, amount_text = 15, f"Equal to the total due ({_rupees(total_due_paise)})"
    else:
        amount_points, amount_text = 0, f"Not equal to the open amount ({_rupees(due)})"

    ref_token = reference_found(narration, instalment.get("application_no"), instalment.get("student_no"))
    if ref_token:
        reference_points, reference_text = 30, f"{ref_token} found in the narration"
    else:
        reference_points, reference_text = 0, "No application or student number in the narration"

    sim = max(
        name_similarity(payer, instalment.get("student_name")),
        name_similarity(payer, instalment.get("guardian_name")),
    )
    name_points = int(round(20 * sim))
    name_text = f"Name similarity {sim:.2f} with the payer '{payer}'" if sim > 0 else f"Payer '{payer}' does not match a student or guardian name"

    due_on = instalment["due_on"]
    if isinstance(due_on, str):
        due_on = date.fromisoformat(due_on)
    day_gap = abs((value_date - due_on).days)
    if day_gap <= window_days:
        date_points, date_text = 10, f"Within {window_days} days of the due date ({due_on.isoformat()})"
    else:
        date_points, date_text = 0, f"{day_gap} days from the due date ({due_on.isoformat()})"

    return {
        "score": amount_points + reference_points + name_points + date_points,
        "reasons": {
            "amount": amount_points,
            "reference": reference_points,
            "name": name_points,
            "date": date_points,
        },
        "reason_text": {
            "amount": amount_text,
            "reference": reference_text,
            "name": name_text,
            "date": date_text,
        },
    }


def decide_auto(candidates: list[dict]) -> dict | None:
    """Auto match only at 90 points or more and no other candidate within 15 points."""
    if not candidates:
        return None
    top = candidates[0]
    if top["score"] < settings.auto_match_from:
        return None
    if len(candidates) > 1 and top["score"] - candidates[1]["score"] < settings.auto_match_margin:
        return None
    return top


def _installment_context(instalment, payment: dict) -> dict:
    return {
        "amount_paise": int(instalment["amount_paise"]),
        "paid_paise": int(instalment.get("paid_paise") or 0),
        "waived_paise": int(instalment.get("waived_paise") or 0),
        "due_on": instalment["due_on"],
        "application_no": instalment["application_no"],
        "student_no": instalment.get("student_no"),
        "student_name": instalment.get("student_name"),
        "guardian_name": instalment.get("guardian_name"),
    }


def build_candidates(conn, payment: dict) -> list[dict]:
    """Score every open instalment of every accepted or enrolled student."""
    if payment["direction"] != "credit":
        return []
    rows = conn.execute(
        """
        SELECT i.id AS instalment_id, i.sequence, i.label, i.amount_paise, i.paid_paise, i.waived_paise,
               i.due_on, f.id AS fee_plan_id, f.application_id, f.student_id AS plan_student_id,
               s.id AS student_id, s.student_no, s.full_name AS student_name, s.guardian_name,
               a.application_no, a.applicant_name, a.guardian_name AS app_guardian_name
        FROM fee_plan_instalment i
        JOIN fee_plan f ON f.id = i.fee_plan_id
        JOIN application a ON a.id = f.application_id
        LEFT JOIN student s ON s.id = f.student_id
        WHERE f.status = 'active'
          AND a.status IN ('accepted', 'enrolled')
          AND i.status <> 'paid'
          AND (i.amount_paise - i.paid_paise - i.waived_paise) > 0
        ORDER BY i.due_on, i.sequence, a.application_no
        """
    ).fetchall()
    plans: dict[str, dict] = {}
    for row in rows:
        item = {
            "instalment_id": row["instalment_id"],
            "sequence": row["sequence"],
            "label": row["label"],
            "amount_paise": int(row["amount_paise"]),
            "paid_paise": int(row["paid_paise"]),
            "waived_paise": int(row["waived_paise"]),
            "due_paise": int(row["amount_paise"]) - int(row["paid_paise"]) - int(row["waived_paise"]),
            "due_on": row["due_on"],
            "fee_plan_id": str(row["fee_plan_id"]),
            "application_id": str(row["application_id"]),
            "application_no": row["application_no"],
            "student_id": str(row["student_id"]) if row["student_id"] else None,
            "student_no": row["student_no"],
            "student_name": row["student_name"] or row["applicant_name"],
            "guardian_name": row["guardian_name"] or row["app_guardian_name"],
        }
        plan = plans.setdefault(
            item["fee_plan_id"],
            {
                "fee_plan_id": item["fee_plan_id"],
                "application_id": item["application_id"],
                "application_no": item["application_no"],
                "student_id": item["student_id"],
                "student_no": item["student_no"],
                "name": item["student_name"],
                "guardian_name": item["guardian_name"],
                "instalments": [],
            },
        )
        plan["instalments"].append(item)

    amount = int(payment["amount_paise"])
    value_date = payment["value_date"]
    if isinstance(value_date, str):
        value_date = date.fromisoformat(value_date)
    candidates: list[dict] = []
    for plan in plans.values():
        dues = [inst["due_paise"] for inst in plan["instalments"]]
        total_due = sum(dues)
        chosen = next((inst for inst in plan["instalments"] if inst["due_paise"] == amount), plan["instalments"][0])
        scored = score_instalment(
            payment_amount_paise=amount,
            narration=payment.get("narration"),
            value_date=value_date,
            instalment=_installment_context(chosen, payment),
            total_due_paise=total_due,
        )
        candidates.append(
            {
                "student_id": plan["student_id"],
                "student_no": plan["student_no"],
                "name": plan["name"],
                "application_id": plan["application_id"],
                "application_no": plan["application_no"],
                "fee_plan_id": plan["fee_plan_id"],
                "instalment_id": str(chosen["instalment_id"]),
                "instalment_label": f"Instalment {chosen['sequence']}: {chosen['label']}",
                "due_on": _iso(chosen["due_on"]),
                "amount_due_paise": chosen["due_paise"],
                "total_due_paise": total_due,
                "open_instalments": len(plan["instalments"]),
                "score": scored["score"],
                "reasons": scored["reasons"],
                "reason_text": scored["reason_text"],
            }
        )
    candidates.sort(key=lambda c: (-c["score"], c["due_on"] or "", c["application_no"]))
    return candidates


# ---------- serializers ----------


def _allocated_paise(conn, payment_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(sum(amount_paise), 0) AS n FROM payment_allocation "
        "WHERE payment_id = %s AND status = 'active'",
        (payment_id,),
    ).fetchone()
    return int(row["n"])


def _payment_out(row, allocated: int | None = None) -> dict:
    out = {
        "id": str(row["id"]),
        "bank_account_id": str(row["bank_account_id"]),
        "statement_id": str(row["statement_id"]) if row.get("statement_id") else None,
        "value_date": _iso(row["value_date"]),
        "direction": row["direction"],
        "amount_paise": int(row["amount_paise"]),
        "bank_reference": row["bank_reference"],
        "narration": row["narration"],
        "status": row["status"],
        "status_label": PAYMENT_STATUS_LABELS.get(row["status"], row["status"]),
        "not_fee_reason": row.get("not_fee_reason"),
        "match_formula": row.get("match_formula"),
        "match_score": row.get("match_score"),
        "version": row["version"],
        "created_at": _iso(row["created_at"]),
    }
    if allocated is not None:
        out["allocated_paise"] = int(allocated)
        out["unallocated_paise"] = int(row["amount_paise"]) - int(allocated)
    return out


def _statement_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "bank_account_id": str(row["bank_account_id"]),
        "file_name": row["file_name"],
        "opening_paise": int(row["opening_paise"]),
        "closing_paise": int(row["closing_paise"]),
        "credits_paise": int(row["credits_paise"]),
        "debits_paise": int(row["debits_paise"]),
        "lines": int(row["line_count"]),
        "new": int(row["new_count"]),
        "already_known": int(row["already_known_count"]),
        "matched": int(row["auto_matched_count"]),
        "in_queue": int(row["queued_count"]),
        "created_at": _iso(row["created_at"]),
    }


def _receipt_out(row) -> dict:
    out = {
        "id": str(row["id"]),
        "receipt_no": row["receipt_no"],
        "payment_id": str(row["payment_id"]),
        "student_id": str(row["student_id"]),
        "amount_paise": int(row["amount_paise"]),
        "issued_on": _iso(row["issued_on"]),
        "note": row["note"],
        "created_at": _iso(row["created_at"]),
    }
    if row.get("student_name") is not None:
        out["student_name"] = row["student_name"]
        out["student_no"] = row["student_no"]
        out["application_no"] = row.get("application_no")
    if row.get("bank_reference") is not None:
        out["bank_reference"] = row["bank_reference"]
        out["value_date"] = _iso(row["value_date"])
        out["narration"] = row["narration"]
    return out


def _approval_out(row) -> dict:
    out = {
        "id": str(row["id"]),
        "kind": row["kind"],
        "status": row["status"],
        "student_id": str(row["student_id"]),
        "instalment_id": str(row["instalment_id"]) if row["instalment_id"] else None,
        "amount_paise": int(row["amount_paise"]),
        "reason": row["reason"],
        "requested_by": str(row["requested_by"]),
        "decided_by": str(row["decided_by"]) if row["decided_by"] else None,
        "decided_at": _iso(row["decided_at"]),
        "decision_note": row["decision_note"],
        "version": row["version"],
        "created_at": _iso(row["created_at"]),
    }
    if row.get("student_name") is not None:
        out["student_name"] = row["student_name"]
        out["student_no"] = row["student_no"]
    if row.get("application_no") is not None:
        out["application_no"] = row["application_no"]
    if row.get("requested_by_name") is not None:
        out["requested_by_name"] = row["requested_by_name"]
    if row.get("decided_by_name") is not None:
        out["decided_by_name"] = row["decided_by_name"]
    if row.get("instalment_label") is not None:
        out["instalment_label"] = row["instalment_label"]
    return out


# ---------- students, fee plans and credit ----------


def _credit_balance(conn, student_id: str) -> int:
    kept = conn.execute(
        "SELECT COALESCE(sum(amount_paise), 0) AS n FROM payment_allocation "
        "WHERE student_id = %s AND kind = 'credit' AND status = 'active'",
        (student_id,),
    ).fetchone()["n"]
    refunds = conn.execute(
        "SELECT COALESCE(sum(amount_paise), 0) AS n FROM finance_approval "
        "WHERE student_id = %s AND kind = 'refund' AND status = 'approved'",
        (student_id,),
    ).fetchone()["n"]
    return int(kept) - int(refunds)


def _plan_due(conn, fee_plan_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(sum(amount_paise - paid_paise - waived_paise), 0) AS n "
        "FROM fee_plan_instalment WHERE fee_plan_id = %s",
        (fee_plan_id,),
    ).fetchone()
    return int(row["n"])


def _instalment_status(amount: int, paid: int, waived: int) -> str:
    if paid + waived >= amount:
        return "paid"
    if paid + waived > 0:
        return "partly_paid"
    return "due"


def _next_receipt_no(conn, org_id: str) -> str:
    year = date.today().year
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{org_id}:receipt_no",))
    count = conn.execute(
        "SELECT count(*) AS n FROM receipt WHERE organization_id = %s AND receipt_no LIKE %s",
        (org_id, f"RCT-{year}-%"),
    ).fetchone()["n"]
    return f"RCT-{year}-{count + 1:04d}"


def _create_student_for_plan(
    conn,
    user: CurrentUser,
    request: Request,
    plan_row: dict,
    app_row: dict,
    bank_reference: str,
) -> dict:
    """First instalment paid in full: make the one student record and the event (PRD AC: one student record)."""
    now = datetime.now(timezone.utc)
    existing = _one(conn, "SELECT * FROM student WHERE application_id = %s", (app_row["id"],))
    if existing is not None:
        conn.execute(
            "UPDATE fee_plan SET student_id = %s, version = version + 1, updated_by = %s WHERE id = %s",
            (existing["id"], user.user_id, plan_row["id"]),
        )
        return existing
    if app_row["status"] != "accepted":
        raise AppError(
            409,
            "INVALID_STATE",
            "Payments need an accepted offer. The application is " + str(app_row["status"]) + ".",
        )
    intake = _one(conn, "SELECT starts_on FROM intake WHERE id = %s", (app_row["intake_id"],))
    year = intake["starts_on"].year if intake and intake["starts_on"] else date.today().year
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{user.organization_id}:student_no",))
    count = conn.execute(
        "SELECT count(*) AS n FROM student WHERE organization_id = %s", (user.organization_id,)
    ).fetchone()["n"]
    student_no = f"STU-{year % 100:02d}-{count + 1:04d}"
    student = conn.execute(
        """
        INSERT INTO student
            (organization_id, student_no, application_id, full_name, date_of_birth, email, mobile,
             guardian_name, guardian_mobile, guardian_email, programme_id, intake_id, admitted_on,
             created_by, updated_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            user.organization_id,
            student_no,
            app_row["id"],
            app_row["applicant_name"],
            app_row["date_of_birth"],
            app_row["email"],
            app_row["mobile"],
            app_row["guardian_name"],
            app_row["guardian_mobile"],
            app_row["guardian_email"],
            app_row["programme_id"],
            app_row["intake_id"],
            date.today(),
            user.user_id,
            user.user_id,
        ),
    ).fetchone()
    conn.execute(
        "UPDATE fee_plan SET student_id = %s, version = version + 1, updated_by = %s WHERE id = %s",
        (student["id"], user.user_id, plan_row["id"]),
    )
    conn.execute(
        "UPDATE seat_hold SET status = 'converted', released_at = %s, release_reason = 'Student enrolled', "
        "version = version + 1 WHERE application_id = %s AND status = 'active'",
        (now, app_row["id"]),
    )
    conn.execute(
        "UPDATE application SET status = 'enrolled', enrolled_at = %s, version = version + 1, updated_by = %s "
        "WHERE id = %s",
        (now, user.user_id, app_row["id"]),
    )
    _outbox(
        conn,
        user.organization_id,
        "student_enrolled",
        "student",
        str(student["id"]),
        {
            "student_id": str(student["id"]),
            "student_no": student["student_no"],
            "application_id": str(app_row["id"]),
            "programme_id": str(app_row["programme_id"]),
            "intake_id": str(app_row["intake_id"]),
            "full_name": app_row["applicant_name"],
        },
    )
    _audit(
        conn,
        user,
        request,
        "admissions.application.enrolled",
        "application",
        app_row["id"],
        f"Enrolled {app_row['application_no']} as {student['student_no']} after the first instalment from bank reference {bank_reference}",
        {"student_id": str(student["id"]), "student_no": student["student_no"], "source": "finance", "bank_reference": bank_reference},
    )
    return student


# ---------- bank accounts and statements ----------


@router.get("/bank-accounts")
def list_bank_accounts(user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    with app_connection(user.organization_id) as conn:
        rows = conn.execute("SELECT * FROM bank_account ORDER BY name, id").fetchall()
    return {
        "items": [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "bank_name": r["bank_name"],
                "account_number": r["account_number"],
                "is_active": r["is_active"],
            }
            for r in rows
        ]
    }


@router.get("/bank-statements")
def list_statements(request: Request, user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    page_size, cursor = page_params(request, {"bank_account_id"})
    qp = request.query_params
    where, args = ["1=1"], []
    if qp.get("bank_account_id"):
        where.append("bank_account_id = %s")
        args.append(_uuid_path(qp["bank_account_id"], "Bank account"))
    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append("(created_at, id) < (%s::timestamptz, %s::uuid)")
        args.extend([str(key), last_id])
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(
            f"SELECT * FROM bank_statement WHERE {' AND '.join(where)} "
            "ORDER BY created_at DESC, id DESC LIMIT %s",
            (*args, page_size + 1),
        ).fetchall()
    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = encode_cursor(rows[-1]["created_at"].isoformat(), str(rows[-1]["id"])) if more and rows else None
    return {"items": [_statement_out(r) for r in rows], "next_cursor": next_cursor}


def _parse_statement_rows(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise AppError(422, "BAD_ROW", "The file is empty. Send a CSV with a header row.", fields={"row": "header missing"})
    header = [str(name).strip().lower() for name in reader.fieldnames]
    missing = [name for name in STATEMENT_HEADER if name not in header]
    if missing:
        raise AppError(
            422,
            "BAD_ROW",
            "Row 1: the header needs " + ", ".join(STATEMENT_HEADER) + ".",
            fields={"row_1": "missing header: " + ", ".join(missing)},
        )
    reader.fieldnames = header
    rows: list[dict] = []
    errors: dict[str, str] = {}
    seen_refs: set[str] = set()
    today = date.today()
    for row_no, raw in enumerate(reader, start=2):
        values = {k: (str(v).strip() if v is not None else "") for k, v in raw.items() if k}
        if not any(values.values()):
            continue
        line_errors: list[str] = []
        value_date_raw = values.get("value_date", "")
        try:
            value_date = date.fromisoformat(value_date_raw)
        except ValueError:
            value_date = None
            line_errors.append("value_date must look like 2026-12-10.")
        if value_date is not None and value_date > today:
            line_errors.append("value_date cannot be in the future.")
        direction = values.get("direction", "").lower()
        if direction not in ("credit", "debit"):
            line_errors.append("direction must be credit or debit.")
        amount_raw = values.get("amount", "").replace(",", "")
        amount_paise: int | None = None
        try:
            amount_dec = Decimal(amount_raw)
        except InvalidOperation:
            line_errors.append("amount must be a number like 28600.00.")
        else:
            paise = amount_dec * 100
            if paise <= 0:
                line_errors.append("amount must be more than zero.")
            elif paise != paise.to_integral_value():
                line_errors.append("amount can have at most 2 decimals.")
            else:
                amount_paise = int(paise)
        reference = values.get("bank_reference", "")
        if not reference:
            line_errors.append("bank_reference is required.")
        elif len(reference) > 60:
            line_errors.append("bank_reference is longer than 60 characters.")
        elif reference in seen_refs:
            line_errors.append("bank_reference repeats inside this file.")
        narration = values.get("narration", "")
        if len(narration) > 200:
            line_errors.append("narration is longer than 200 characters.")
        if line_errors:
            errors[f"row_{row_no}"] = " ".join(line_errors)
            continue
        seen_refs.add(reference)
        rows.append(
            {
                "row_no": row_no,
                "value_date": value_date,
                "direction": direction,
                "amount_paise": amount_paise,
                "bank_reference": reference,
                "narration": narration,
            }
        )
    if errors:
        first_key = next(iter(errors))
        first_no = first_key.split("_", 1)[1]
        raise AppError(
            422,
            "BAD_ROW",
            f"Row {first_no}: {errors[first_key]} Nothing was imported.",
            fields=errors,
        )
    if not rows:
        raise AppError(422, "BAD_ROW", "The file has no lines. Nothing was imported.", fields={"file": "no data rows"})
    return rows


@router.post("/bank-statements", status_code=201)
async def import_statement(
    request: Request,
    file: UploadFile = File(...),
    bank_account_id: str = Form(...),
    opening_balance_paise: int = Form(...),
    closing_balance_paise: int = Form(...),
    user: CurrentUser = Depends(require_permission("finance.import")),
) -> dict:
    account_uuid = _uuid_path(bank_account_id, "Bank account")
    if opening_balance_paise < 0 or closing_balance_paise < 0:
        raise AppError(
            422, "VALIDATION_ERROR", "Balances cannot be negative.",
            fields={"opening_balance_paise": "Use 0 or more."},
        )
    data = await file.read(settings.statement_max_bytes + 1)
    if not data:
        raise AppError(422, "BAD_ROW", "The file is empty. Nothing was imported.", fields={"file": "empty"})
    if len(data) > settings.statement_max_bytes:
        raise AppError(
            422, "BAD_ROW", "The file is too large. Nothing was imported.",
            fields={"file": f"Use up to {settings.statement_max_bytes // 1024} KB."},
        )
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AppError(422, "BAD_ROW", "The file is not text CSV. Nothing was imported.", fields={"file": "bad encoding"}) from exc
    rows = _parse_statement_rows(text)
    credits = sum(r["amount_paise"] for r in rows if r["direction"] == "credit")
    debits = sum(r["amount_paise"] for r in rows if r["direction"] == "debit")
    computed_closing = opening_balance_paise + credits - debits
    if computed_closing != closing_balance_paise:
        difference = computed_closing - closing_balance_paise
        raise AppError(
            422,
            "TOTAL_MISMATCH",
            f"Statement total differs by ₹{_rupees(abs(difference))}. Nothing was imported.",
            fields={
                "opening_balance_paise": str(opening_balance_paise),
                "credits_paise": str(credits),
                "debits_paise": str(debits),
                "computed_closing_paise": str(computed_closing),
                "closing_balance_paise": str(closing_balance_paise),
                "difference_paise": str(difference),
                "difference": f"₹{_rupees(abs(difference))}",
            },
        )

    with app_connection(user.organization_id) as conn:
        account = _one(conn, "SELECT * FROM bank_account WHERE id = %s", (account_uuid,))
        if account is None:
            raise AppError(404, "NOT_FOUND", "Bank account not found.")
        statement = conn.execute(
            """
            INSERT INTO bank_statement
                (organization_id, bank_account_id, file_name, opening_paise, closing_paise,
                 credits_paise, debits_paise, line_count, new_count, already_known_count,
                 auto_matched_count, queued_count, created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, 0, 0, 0, %s, %s)
            RETURNING *
            """,
            (
                user.organization_id, account_uuid, (file.filename or "statement.csv")[:120],
                opening_balance_paise, closing_balance_paise, credits, debits, len(rows),
                user.user_id, user.user_id,
            ),
        ).fetchone()
        new_count = known_count = matched_count = queued_count = 0
        for row in rows:
            existing = _one(
                conn,
                "SELECT id FROM payment WHERE bank_account_id = %s AND bank_reference = %s",
                (account_uuid, row["bank_reference"]),
            )
            if existing is not None:
                known_count += 1
                continue
            payment = conn.execute(
                """
                INSERT INTO payment
                    (organization_id, bank_account_id, statement_id, value_date, direction, amount_paise,
                     bank_reference, narration, status, not_fee_reason, match_formula, created_by, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    user.organization_id, account_uuid, statement["id"], row["value_date"], row["direction"],
                    row["amount_paise"], row["bank_reference"], row["narration"],
                    "not_fee" if row["direction"] == "debit" else "unmatched",
                    "Debit line, not a fee" if row["direction"] == "debit" else None,
                    settings.match_formula if row["direction"] == "credit" else None,
                    user.user_id, user.user_id,
                ),
            ).fetchone()
            new_count += 1
            if row["direction"] == "debit":
                continue
            candidates = build_candidates(conn, payment)
            top = candidates[0] if candidates else None
            auto = decide_auto(candidates)
            new_payment = conn.execute(
                "UPDATE payment SET match_score = %s, version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
                (top["score"] if top else None, user.user_id, payment["id"]),
            ).fetchone()
            if auto is not None:
                if auto["student_id"]:
                    _allocate_payment(
                        conn, user, request, new_payment,
                        student_id=auto["student_id"], note=f"Matched automatically (score {auto['score']})",
                        auto=True, candidates=candidates,
                    )
                else:
                    _allocate_payment(
                        conn, user, request, new_payment,
                        application_id=auto["application_id"], note=f"Matched automatically (score {auto['score']})",
                        auto=True, candidates=candidates,
                    )
                matched_count += 1
            else:
                queued_count += 1
        statement = conn.execute(
            """
            UPDATE bank_statement
            SET new_count = %s, already_known_count = %s, auto_matched_count = %s, queued_count = %s,
                version = version + 1, updated_by = %s
            WHERE id = %s RETURNING *
            """,
            (new_count, known_count, matched_count, queued_count, user.user_id, statement["id"]),
        ).fetchone()
        _audit(
            conn, user, request, "finance.statement.imported", "bank_statement", statement["id"],
            f"Imported {len(rows)} lines for {account['name']}: {new_count} new, {known_count} already known, "
            f"{matched_count} auto matched, {queued_count} in the queue",
            {"lines": len(rows), "new": new_count, "already_known": known_count, "matched": matched_count, "in_queue": queued_count},
        )
        out = _statement_out(statement)
    return out


# ---------- payments ----------


@router.get("/payments")
def list_payments(request: Request, user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    page_size, cursor = page_params(request, {"status", "q", "bank_account_id"})
    qp = request.query_params
    where, args = ["1=1"], []
    status = qp.get("status")
    if status:
        if status not in PAYMENT_STATUS_LABELS:
            raise AppError(400, "INVALID_FILTER", "status must be unmatched, partly_allocated, matched or not_fee.", fields={"status": "bad value"})
        where.append("p.status = %s")
        args.append(status)
    if qp.get("bank_account_id"):
        where.append("p.bank_account_id = %s")
        args.append(_uuid_path(qp["bank_account_id"], "Bank account"))
    q = (qp.get("q") or "").strip()
    if q:
        pattern = f"%{q}%"
        where.append("(p.narration ILIKE %s OR p.bank_reference ILIKE %s)")
        args.extend([pattern, pattern])
    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append("(p.value_date, p.id) < (%s::date, %s::uuid)")
        args.extend([str(key)[:10], last_id])
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(
            f"""
            SELECT p.*,
                   COALESCE((SELECT sum(a.amount_paise) FROM payment_allocation a
                             WHERE a.payment_id = p.id AND a.status = 'active'), 0) AS allocated_paise
            FROM payment p
            WHERE {' AND '.join(where)}
            ORDER BY p.value_date DESC, p.id DESC LIMIT %s
            """,
            (*args, page_size + 1),
        ).fetchall()
    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = encode_cursor(rows[-1]["value_date"].isoformat(), str(rows[-1]["id"])) if more and rows else None
    return {
        "items": [_payment_out(r, r["allocated_paise"]) for r in rows],
        "next_cursor": next_cursor,
    }


def _get_payment(conn, payment_id: str, *, for_update=False) -> dict:
    sql = "SELECT * FROM payment WHERE id = %s" + (" FOR UPDATE" if for_update else "")
    row = _one(conn, sql, (payment_id,))
    if row is None:
        raise AppError(404, "NOT_FOUND", "Payment not found.")
    return row


@router.get("/payments/{payment_id}")
def get_payment(payment_id: str, user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    target = _uuid_path(payment_id, "Payment")
    with app_connection(user.organization_id) as conn:
        payment = _get_payment(conn, target)
        allocated = _allocated_paise(conn, target)
        allocations = conn.execute(
            """
            SELECT a.*, r.receipt_no, s.student_no, s.full_name AS student_name,
                   i.sequence, i.label AS instalment_label
            FROM payment_allocation a
            JOIN receipt r ON r.id = a.receipt_id
            JOIN student s ON s.id = a.student_id
            LEFT JOIN fee_plan_instalment i ON i.id = a.instalment_id
            WHERE a.payment_id = %s
            ORDER BY a.created_at, a.id
            """,
            (target,),
        ).fetchall()
    items = []
    for a in allocations:
        items.append(
            {
                "id": str(a["id"]),
                "instalment_id": str(a["instalment_id"]) if a["instalment_id"] else None,
                "instalment_label": f"Instalment {a['sequence']}: {a['instalment_label']}" if a["sequence"] else None,
                "student_id": str(a["student_id"]),
                "student_no": a["student_no"],
                "student_name": a["student_name"],
                "kind": a["kind"],
                "amount_paise": int(a["amount_paise"]),
                "note": a["note"],
                "formula_version": a["formula_version"],
                "status": a["status"],
                "reversal_reason": a["reversal_reason"],
                "reversed_at": _iso(a["reversed_at"]),
                "receipt_id": str(a["receipt_id"]),
                "receipt_no": a["receipt_no"],
                "created_at": _iso(a["created_at"]),
            }
        )
    return {"payment": _payment_out(payment, allocated), "allocations": items}


@router.get("/payments/{payment_id}/candidates")
def payment_candidates(payment_id: str, user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    target = _uuid_path(payment_id, "Payment")
    with app_connection(user.organization_id) as conn:
        payment = _get_payment(conn, target)
        allocated = _allocated_paise(conn, target)
        if payment["status"] == "not_fee":
            raise AppError(409, "ALREADY_MATCHED", "This line is marked not a fee.")
        if int(payment["amount_paise"]) - allocated <= 0:
            raise AppError(409, "ALREADY_MATCHED", "This payment is already matched. Reverse the allocation to change it.")
        candidates = build_candidates(conn, payment)
    auto = decide_auto(candidates)
    return {
        "payment": _payment_out(payment, allocated),
        "formula": settings.match_formula,
        "automatic_from": settings.auto_match_from,
        "automatic_margin": settings.auto_match_margin,
        "auto": {
            "matched": auto is not None,
            "score": auto["score"] if auto else None,
            "student_id": auto["student_id"] if auto else None,
            "application_no": auto["application_no"] if auto else None,
            "rule": "90 or more, and no other candidate within 15",
        },
        "candidates": candidates[:25],
    }


# ---------- allocation, receipts and events ----------


def _idempotency_lookup(conn, org_id: str, key: str) -> dict | None:
    row = _one(
        conn,
        "SELECT response FROM finance_idempotency WHERE organization_id = %s AND scope = %s AND idem_key = %s",
        (org_id, ALLOCATION_KEY_SCOPE, key),
    )
    return row["response"] if row else None


def _idempotency_save(conn, org_id: str, key: str, response: dict, user_id: str) -> None:
    conn.execute(
        "INSERT INTO finance_idempotency (organization_id, scope, idem_key, response, created_by, updated_by) "
        "VALUES (%s, %s, %s, %s::jsonb, %s, %s)",
        (org_id, ALLOCATION_KEY_SCOPE, key, json.dumps(response, default=str), user_id, user_id),
    )


def _allocate_payment(
    conn,
    user: CurrentUser,
    request: Request,
    payment: dict,
    *,
    explicit: list[dict] | None = None,
    credit: list[dict] | None = None,
    student_id: str | None = None,
    application_id: str | None = None,
    note: str | None = None,
    auto: bool = False,
    candidates: list[dict] | None = None,
) -> dict:
    """Match, split or keep credit. One transaction; never deletes anything."""
    if payment["direction"] != "credit":
        raise AppError(409, "INVALID_STATE", "Debit lines cannot take an allocation.")
    if payment["status"] == "not_fee":
        raise AppError(409, "INVALID_STATE", "This line is marked not a fee.")
    already = _allocated_paise(conn, str(payment["id"]))
    payment_amount = int(payment["amount_paise"])
    remaining = payment_amount - already
    if remaining <= 0:
        raise AppError(409, "ALREADY_MATCHED", "This payment is already matched. Reverse the allocation to change it.")

    if candidates is None:
        candidates = build_candidates(conn, payment)

    # --- build intents ---
    intents: list[dict] = []
    if explicit or credit:
        errors: dict[str, str] = {}
        for index, item in enumerate(explicit or []):
            if not isinstance(item, dict):
                errors[f"allocations.{index}"] = "Send an object with instalment_id and amount_paise."
                continue
            try:
                instalment_uuid = str(UUID(str(item.get("instalment_id") or "")))
            except ValueError:
                errors[f"allocations.{index}.instalment_id"] = "Not a valid id."
                continue
            amount = _parse_amount_paise(item.get("amount_paise"), f"allocations.{index}.amount_paise", errors)
            if amount is None:
                continue
            intents.append({"kind": "instalment", "instalment_id": instalment_uuid, "amount_paise": amount})
        for index, item in enumerate(credit or []):
            if not isinstance(item, dict):
                errors[f"credit.{index}"] = "Send an object with student_id and amount_paise."
                continue
            try:
                credit_student = str(UUID(str(item.get("student_id") or "")))
            except ValueError:
                errors[f"credit.{index}.student_id"] = "Not a valid id."
                continue
            amount = _parse_amount_paise(item.get("amount_paise"), f"credit.{index}.amount_paise", errors)
            if amount is None:
                continue
            if _one(conn, "SELECT 1 FROM student WHERE id = %s", (credit_student,)) is None:
                errors[f"credit.{index}.student_id"] = "Student not found."
                continue
            intents.append({"kind": "credit", "student_id": credit_student, "amount_paise": amount})
        if errors:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    elif student_id or application_id:
        if application_id and not student_id:
            plan = _one(conn, "SELECT * FROM fee_plan WHERE application_id = %s AND status = 'active'", (application_id,))
            target_student = str(plan["student_id"]) if plan and plan["student_id"] else None
            applicant = _one(conn, "SELECT applicant_name FROM application WHERE id = %s", (application_id,))
            if plan is None:
                raise AppError(422, "NO_FEE_PLAN", "This application has no fee plan. Approve the application first.")
            target_label = applicant["applicant_name"] if applicant else "applicant"
        else:
            student = _one(conn, "SELECT * FROM student WHERE id = %s", (student_id,))
            if student is None:
                raise AppError(404, "NOT_FOUND", "Student not found.")
            plan = _one(conn, "SELECT * FROM fee_plan WHERE student_id = %s AND status = 'active'", (student_id,))
            if plan is None:
                raise AppError(422, "NO_FEE_PLAN", "This student has no active fee plan.")
            target_student = student_id
            target_label = student["full_name"]
        open_rows = conn.execute(
            "SELECT * FROM fee_plan_instalment WHERE fee_plan_id = %s ORDER BY due_on, sequence FOR UPDATE",
            (plan["id"],),
        ).fetchall()
        to_apply = remaining
        for inst in open_rows:
            if to_apply <= 0:
                break
            due = int(inst["amount_paise"]) - int(inst["paid_paise"]) - int(inst["waived_paise"])
            if due <= 0:
                continue
            take = min(due, to_apply)
            intents.append({"kind": "instalment", "instalment_id": str(inst["id"]), "amount_paise": int(take)})
            to_apply -= take
        if to_apply > 0:
            intents.append(
                {
                    "kind": "credit",
                    "student_id": target_student,
                    "from_plan": str(plan["id"]),
                    "amount_paise": int(to_apply),
                    "student_label": target_label,
                }
            )
        if not intents:
            raise AppError(422, "NO_DUE", "Nothing is due on this fee plan.")
    else:
        raise AppError(
            422, "VALIDATION_ERROR", "Choose a student, or send allocations.",
            fields={"student_id": "Send student_id, or send allocations."},
        )
    if not intents:
        raise AppError(422, "VALIDATION_ERROR", "Send at least one allocation.", fields={"allocations": "empty"})

    total_intended = sum(i["amount_paise"] for i in intents)
    if total_intended > remaining:
        raise AppError(
            422,
            "OVER_ALLOCATED",
            f"The allocations are more than the payment. Payment ₹{_rupees(payment_amount)}, "
            f"left ₹{_rupees(remaining)}, requested ₹{_rupees(total_intended)}.",
            fields={
                "payment_amount_paise": str(payment_amount),
                "remaining_paise": str(remaining),
                "requested_paise": str(total_intended),
                "over_paise": str(total_intended - remaining),
            },
        )

    # --- merge repeated instalment lines ---
    instalment_totals: dict[str, int] = {}
    for intent in intents:
        if intent["kind"] == "instalment":
            instalment_totals[intent["instalment_id"]] = instalment_totals.get(intent["instalment_id"], 0) + intent["amount_paise"]

    # --- lock and check instalments ---
    locked: dict[str, dict] = {}
    for instalment_uuid in sorted(instalment_totals):
        row = conn.execute(
            """
            SELECT i.*, f.id AS fee_plan_id, f.application_id, f.student_id AS plan_student_id,
                   f.status AS plan_status, f.total_paise AS plan_total
            FROM fee_plan_instalment i
            JOIN fee_plan f ON f.id = i.fee_plan_id
            WHERE i.id = %s
            FOR UPDATE OF i
            """,
            (instalment_uuid,),
        ).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Instalment not found.")
        if row["plan_status"] != "active":
            raise AppError(409, "INVALID_STATE", "This fee plan is closed.")
        app_row = _one(conn, "SELECT * FROM application WHERE id = %s", (row["application_id"],))
        if app_row is None or app_row["status"] not in ("accepted", "enrolled"):
            raise AppError(
                409, "INVALID_STATE",
                "Match payments after the applicant accepts the offer. This application is "
                + (app_row["status"] if app_row else "missing") + ".",
            )
        due = int(row["amount_paise"]) - int(row["paid_paise"]) - int(row["waived_paise"])
        if due <= 0:
            raise AppError(409, "INSTALMENT_PAID", f"Instalment {row['sequence']} is already paid.")
        requested = instalment_totals[instalment_uuid]
        if requested > due:
            raise AppError(
                422,
                "OVER_ALLOCATED",
                f"₹{_rupees(requested)} is more than the amount due on instalment {row['sequence']} (₹{_rupees(due)}).",
                fields={
                    "instalment_id": instalment_uuid,
                    "amount_due_paise": str(due),
                    "requested_paise": str(requested),
                    "over_paise": str(requested - due),
                },
            )
        locked[instalment_uuid] = row

    # --- apply instalments and find paid transitions ---
    plans_touched: dict[str, dict] = {}
    first_paid_now: dict[str, dict] = {}
    now = datetime.now(timezone.utc)
    for instalment_uuid, requested in instalment_totals.items():
        row = locked[instalment_uuid]
        was_paid = row["status"] == "paid"
        amount = int(row["amount_paise"])
        new_paid = int(row["paid_paise"]) + requested
        waived = int(row["waived_paise"])
        status = _instalment_status(amount, new_paid, waived)
        became_paid = status == "paid" and not was_paid
        updated = conn.execute(
            """
            UPDATE fee_plan_instalment
            SET paid_paise = %s, status = %s,
                paid_at = CASE WHEN %s THEN now() ELSE paid_at END,
                payment_reference = CASE WHEN %s THEN %s ELSE payment_reference END,
                version = version + 1, updated_by = %s
            WHERE id = %s RETURNING *
            """,
            (new_paid, status, became_paid, became_paid, payment["bank_reference"], user.user_id, instalment_uuid),
        ).fetchone()
        plans_touched.setdefault(
            str(row["fee_plan_id"]),
            {
                "fee_plan_id": str(row["fee_plan_id"]),
                "application_id": str(row["application_id"]),
                "plan_student_id": str(row["plan_student_id"]) if row["plan_student_id"] else None,
            },
        )
        if became_paid and updated["sequence"] == 1:
            first_paid_now[str(row["fee_plan_id"])] = {**updated, "application_id": row["application_id"]}

    # --- resolve students (enrol on a fully paid first instalment) ---
    plan_students: dict[str, dict] = {}
    events: list[str] = []
    for plan_id, info in plans_touched.items():
        plan_row = _one(conn, "SELECT * FROM fee_plan WHERE id = %s FOR UPDATE", (plan_id,))
        if plan_row["student_id"] is not None:
            student = _one(conn, "SELECT * FROM student WHERE id = %s", (plan_row["student_id"],))
        else:
            first = _one(
                conn,
                "SELECT * FROM fee_plan_instalment WHERE fee_plan_id = %s AND sequence = 1",
                (plan_id,),
            )
            if first is None or first["status"] != "paid":
                raise AppError(
                    409, "INVALID_STATE",
                    "Pay the first instalment in full to make the student record. Do not allocate a part now.",
                )
            app_row = conn.execute(
                "SELECT * FROM application WHERE id = %s FOR UPDATE", (plan_row["application_id"],)
            ).fetchone()
            if app_row is None:
                raise AppError(404, "NOT_FOUND", "Application not found.")
            student = _create_student_for_plan(conn, user, request, plan_row, app_row, str(payment["bank_reference"]))
            conn.execute("UPDATE fee_plan SET student_id = %s WHERE id = %s", (student["id"], plan_id))
            events.append("student_enrolled")
        plan_students[plan_id] = student

    # --- resolve credit intents that point at a plan ---
    for intent in intents:
        if intent["kind"] == "credit" and not intent.get("student_id"):
            plan_id = intent.get("from_plan")
            student = plan_students.get(str(plan_id))
            if student is None:
                raise AppError(409, "INVALID_STATE", "The student record is not ready for a credit.")
            intent["student_id"] = str(student["id"])

    # --- receipts per student, then allocation rows ---
    by_student: dict[str, dict[str, Any]] = {}
    for intent in intents:
        if intent["kind"] == "instalment":
            row = locked[intent["instalment_id"]]
            student = plan_students[str(row["fee_plan_id"])]
        else:
            student = _one(conn, "SELECT * FROM student WHERE id = %s", (intent["student_id"],))
        entry = by_student.setdefault(str(student["id"]), {"student": student, "amount": 0})
        entry["amount"] += intent["amount_paise"]

    receipts: list[dict] = []
    receipt_by_student: dict[str, dict] = {}
    for student_key, data in by_student.items():
        receipt_no = _next_receipt_no(conn, user.organization_id)
        receipt = conn.execute(
            """
            INSERT INTO receipt
                (organization_id, receipt_no, payment_id, student_id, amount_paise, issued_on, note,
                 created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                user.organization_id, receipt_no, payment["id"], student_key, data["amount"], date.today(),
                note, user.user_id, user.user_id,
            ),
        ).fetchone()
        receipt["student_name"] = data["student"]["full_name"]
        receipt["student_no"] = data["student"]["student_no"]
        app_no_row = _one(
            conn,
            "SELECT a.application_no FROM fee_plan f JOIN application a ON a.id = f.application_id "
            "WHERE f.student_id = %s ORDER BY f.created_at DESC LIMIT 1",
            (student_key,),
        )
        receipt["application_no"] = app_no_row["application_no"] if app_no_row else None
        receipt["bank_reference"] = payment["bank_reference"]
        receipt["value_date"] = payment["value_date"]
        receipt["narration"] = payment["narration"]
        receipts.append(receipt)
        receipt_by_student[student_key] = receipt

    allocation_rows: list[dict] = []
    for intent in intents:
        if intent["kind"] == "instalment":
            row = locked[intent["instalment_id"]]
            student_id = str(plan_students[str(row["fee_plan_id"])]["id"])
            instalment_id = intent["instalment_id"]
        else:
            student_id = intent["student_id"]
            instalment_id = None
        receipt = receipt_by_student[student_id]
        allocation = conn.execute(
            """
            INSERT INTO payment_allocation
                (organization_id, payment_id, instalment_id, student_id, receipt_id, kind, amount_paise,
                 note, formula_version, created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                user.organization_id, payment["id"], instalment_id, student_id, receipt["id"], intent["kind"],
                intent["amount_paise"], note, settings.match_formula, user.user_id, user.user_id,
            ),
        ).fetchone()
        allocation_rows.append(allocation)

    # --- first instalment event ---
    for plan_id, instalment in first_paid_now.items():
        student = plan_students.get(plan_id)
        if student is None:
            continue
        receipt = receipt_by_student.get(str(student["id"]))
        app_row = _one(conn, "SELECT application_no FROM application WHERE id = %s", (instalment["application_id"],))
        _outbox(
            conn,
            user.organization_id,
            "first_instalment_paid",
            "student",
            str(student["id"]),
            {
                "student_id": str(student["id"]),
                "student_no": student["student_no"],
                "application_id": str(instalment["application_id"]),
                "application_no": app_row["application_no"] if app_row else None,
                "fee_plan_id": plan_id,
                "instalment_id": str(instalment["id"]),
                "amount_paise": int(instalment["amount_paise"]),
                "payment_id": str(payment["id"]),
                "bank_reference": payment["bank_reference"],
                "receipt_no": receipt["receipt_no"] if receipt else None,
            },
        )
        events.insert(0, "first_instalment_paid")

    # --- payment status and match info ---
    allocated_now = _allocated_paise(conn, str(payment["id"]))
    status = "matched" if allocated_now >= payment_amount else "partly_allocated"
    match_candidate = None
    touched_plans = set(plans_touched)
    for candidate in candidates:
        if candidate["fee_plan_id"] in touched_plans:
            match_candidate = candidate
            break
    updated_payment = conn.execute(
        """
        UPDATE payment
        SET status = %s, match_formula = %s, match_score = COALESCE(%s, match_score),
            version = version + 1, updated_by = %s
        WHERE id = %s RETURNING *
        """,
        (
            status, settings.match_formula,
            match_candidate["score"] if match_candidate else None,
            user.user_id, payment["id"],
        ),
    ).fetchone()

    single_student = receipts[0] if len(receipts) == 1 else None
    response = {
        "status": "receipted" if status == "matched" else status,
        "auto": auto,
        "match_formula": settings.match_formula,
        "match_score": match_candidate["score"] if match_candidate else None,
        "payment": _payment_out(updated_payment, allocated_now),
        "receipt_no": receipts[0]["receipt_no"] if len(receipts) == 1 else None,
        "receipts": [_receipt_out(r) for r in receipts],
        "student": (
            {
                "id": str(single_student["student_id"]),
                "student_no": single_student["student_no"],
                "name": single_student["student_name"],
            }
            if single_student
            else None
        ),
        "allocations": [
            {
                "id": str(a["id"]),
                "instalment_id": str(a["instalment_id"]) if a["instalment_id"] else None,
                "student_id": str(a["student_id"]),
                "kind": a["kind"],
                "amount_paise": int(a["amount_paise"]),
                "receipt_id": str(a["receipt_id"]),
            }
            for a in allocation_rows
        ],
        "events": events,
        "note": note,
    }
    names = ", ".join(f"{r['student_no']} ({r['student_name']})" for r in receipts)
    _audit(
        conn, user, request, "finance.payment.allocated", "payment", payment["id"],
        f"{'Auto matched' if auto else 'Matched'} bank reference {payment['bank_reference']} "
        f"(₹{_rupees(payment_amount)}) to {names} · receipt {', '.join(r['receipt_no'] for r in receipts)}",
        {
            "payment_id": str(payment["id"]),
            "auto": auto,
            "formula": settings.match_formula,
            "score": response["match_score"],
            "receipts": [r["receipt_no"] for r in receipts],
            "allocations": response["allocations"],
            "events": events,
        },
    )
    return response


@router.post("/payments/{payment_id}/allocations")
def allocate_payment(
    payment_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("finance.allocate")),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    allowed = {"allocations", "credit", "student_id", "application_id", "note"}
    errors = {k: "Unknown field." for k in payload if k not in allowed}
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    idem_key = (request.headers.get("idempotency-key") or "").strip()
    if not idem_key or len(idem_key) > 100:
        raise AppError(
            422, "VALIDATION_ERROR", "Send an Idempotency-Key header (a short unique text).",
            fields={"Idempotency-Key": "Required, up to 100 characters."},
        )
    target = _uuid_path(payment_id, "Payment")
    note = _clean_note(payload.get("note"))
    allocations = payload.get("allocations")
    credit = payload.get("credit")
    if allocations is not None and not isinstance(allocations, list):
        raise AppError(422, "VALIDATION_ERROR", "allocations must be a list.", fields={"allocations": "must be a list"})
    if credit is not None and not isinstance(credit, list):
        raise AppError(422, "VALIDATION_ERROR", "credit must be a list.", fields={"credit": "must be a list"})

    def uuid_or_422(raw: Any, field: str) -> str | None:
        if raw in (None, ""):
            return None
        try:
            return str(UUID(str(raw)))
        except ValueError:
            errors[field] = "Not a valid id."
            return None

    student_uuid = uuid_or_422(payload.get("student_id"), "student_id")
    application_uuid = uuid_or_422(payload.get("application_id"), "application_id")
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    with app_connection(user.organization_id) as conn:
        cached = _idempotency_lookup(conn, user.organization_id, idem_key)
        if cached is not None:
            return cached
        payment = _get_payment(conn, target, for_update=True)
        response = _allocate_payment(
            conn, user, request, payment,
            explicit=allocations, credit=credit,
            student_id=student_uuid, application_id=application_uuid,
            note=note, auto=False,
        )
        _idempotency_save(conn, user.organization_id, idem_key, response, user.user_id)
    return response


@router.post("/payments/{payment_id}/not-a-fee")
def mark_not_a_fee(
    payment_id: str,
    request: Request,
    payload: dict | None = Body(default=None),
    user: CurrentUser = Depends(require_permission("finance.allocate")),
) -> dict:
    target = _uuid_path(payment_id, "Payment")
    body = payload if isinstance(payload, dict) else {}
    reason = str(body.get("reason") or "").strip()
    if len(reason) < 3 or len(reason) > 200:
        raise AppError(422, "VALIDATION_ERROR", "Add a reason of 3 to 200 characters.", fields={"reason": "Use 3 to 200 characters."})
    with app_connection(user.organization_id) as conn:
        payment = _get_payment(conn, target, for_update=True)
        if payment["direction"] != "credit":
            raise AppError(409, "INVALID_STATE", "This is already a debit line.")
        allocated = _allocated_paise(conn, target)
        if allocated > 0:
            raise AppError(409, "ALREADY_MATCHED", "This payment has allocations. Reverse them first.")
        updated = conn.execute(
            "UPDATE payment SET status = 'not_fee', not_fee_reason = %s, version = version + 1, updated_by = %s "
            "WHERE id = %s RETURNING *",
            (reason, user.user_id, target),
        ).fetchone()
        _audit(
            conn, user, request, "finance.payment.not_a_fee", "payment", target,
            f"Marked bank reference {payment['bank_reference']} as not a fee: {reason}",
            {"reason": reason, "amount_paise": int(payment["amount_paise"])},
        )
    return {"payment": _payment_out(updated, 0)}


@router.post("/payment-allocations/{allocation_id}/reversal")
def reverse_allocation(
    allocation_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("finance.allocate")),
) -> dict:
    """Nothing is deleted: the allocation stays, a reversal row is added and the instalment opens again."""
    target = _uuid_path(allocation_id, "Allocation")
    body = payload if isinstance(payload, dict) else {}
    reason = str(body.get("reason") or "").strip()
    if len(reason) < 3 or len(reason) > 300:
        raise AppError(422, "VALIDATION_ERROR", "Add a reason of 3 to 300 characters.", fields={"reason": "Use 3 to 300 characters."})
    now = datetime.now(timezone.utc)
    with app_connection(user.organization_id) as conn:
        allocation = conn.execute(
            """
            SELECT a.*, p.bank_reference, p.amount_paise AS payment_amount
            FROM payment_allocation a JOIN payment p ON p.id = a.payment_id
            WHERE a.id = %s FOR UPDATE OF a
            """,
            (target,),
        ).fetchone()
        if allocation is None:
            raise AppError(404, "NOT_FOUND", "Allocation not found.")
        if allocation["status"] != "active":
            raise AppError(409, "INVALID_STATE", "This allocation is already reversed.")
        payment = _get_payment(conn, str(allocation["payment_id"]), for_update=True)
        conn.execute(
            """
            UPDATE payment_allocation
            SET status = 'reversed', reversed_at = %s, reversed_by = %s, reversal_reason = %s,
                version = version + 1, updated_by = %s
            WHERE id = %s
            """,
            (now, user.user_id, reason, user.user_id, target),
        )
        reversal = conn.execute(
            """
            INSERT INTO reversal
                (organization_id, payment_id, allocation_id, receipt_id, student_id, amount_paise, reason,
                 created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                user.organization_id, allocation["payment_id"], target, allocation["receipt_id"],
                allocation["student_id"], allocation["amount_paise"], reason, user.user_id, user.user_id,
            ),
        ).fetchone()
        reopened = None
        if allocation["kind"] == "instalment" and allocation["instalment_id"]:
            inst = conn.execute(
                "SELECT * FROM fee_plan_instalment WHERE id = %s FOR UPDATE", (allocation["instalment_id"],)
            ).fetchone()
            if inst is not None:
                amount = int(inst["amount_paise"])
                new_paid = max(0, int(inst["paid_paise"]) - int(allocation["amount_paise"]))
                status = _instalment_status(amount, new_paid, int(inst["waived_paise"]))
                reopened = conn.execute(
                    """
                    UPDATE fee_plan_instalment
                    SET paid_paise = %s, status = %s,
                        paid_at = CASE WHEN %s = 'paid' THEN paid_at ELSE NULL END,
                        payment_reference = CASE WHEN %s = 'paid' THEN payment_reference ELSE NULL END,
                        version = version + 1, updated_by = %s
                    WHERE id = %s RETURNING *
                    """,
                    (new_paid, status, status, status, user.user_id, inst["id"]),
                ).fetchone()
        allocated = _allocated_paise(conn, str(payment["id"]))
        payment_status = "matched" if allocated >= int(payment["amount_paise"]) else ("partly_allocated" if allocated > 0 else "unmatched")
        updated_payment = conn.execute(
            "UPDATE payment SET status = %s, version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
            (payment_status, user.user_id, payment["id"]),
        ).fetchone()
        _outbox(
            conn, user.organization_id, "payment_reversed", "payment", str(payment["id"]),
            {
                "payment_id": str(payment["id"]),
                "allocation_id": target,
                "student_id": str(allocation["student_id"]),
                "amount_paise": int(allocation["amount_paise"]),
                "reason": reason,
            },
        )
        _audit(
            conn, user, request, "finance.payment.reversed", "payment", payment["id"],
            f"Reversed allocation of ₹{_rupees(allocation['amount_paise'])} from bank reference "
            f"{payment['bank_reference']}: {reason}",
            {
                "allocation_id": target,
                "reversal_id": str(reversal["id"]),
                "amount_paise": int(allocation["amount_paise"]),
                "reason": reason,
                "instalment_reopened": str(reopened["id"]) if reopened else None,
            },
        )
    return {
        "reversal": {
            "id": str(reversal["id"]),
            "allocation_id": target,
            "receipt_id": str(reversal["receipt_id"]),
            "amount_paise": int(reversal["amount_paise"]),
            "reason": reversal["reason"],
            "created_at": _iso(reversal["created_at"]),
        },
        "instalment": (
            {
                "id": str(reopened["id"]),
                "sequence": reopened["sequence"],
                "paid_paise": int(reopened["paid_paise"]),
                "waived_paise": int(reopened["waived_paise"]),
                "status": reopened["status"],
            }
            if reopened
            else None
        ),
        "payment": _payment_out(updated_payment, allocated),
    }


# ---------- approvals: refunds and waivers (CI-S13) ----------


def _get_approval(conn, approval_id: str, *, for_update=False) -> dict:
    sql = "SELECT * FROM finance_approval WHERE id = %s" + (" FOR UPDATE" if for_update else "")
    row = _one(conn, sql, (approval_id,))
    if row is None:
        raise AppError(404, "NOT_FOUND", "Approval request not found.")
    return row


def _approval_view(conn, approval_id: str) -> dict:
    row = conn.execute(
        """
        SELECT f.*, s.full_name AS student_name, s.student_no, a.application_no,
               ru.full_name AS requested_by_name, du.full_name AS decided_by_name,
               i.sequence, i.label AS installment_label
        FROM finance_approval f
        JOIN student s ON s.id = f.student_id
        LEFT JOIN fee_plan fp ON fp.student_id = s.id
        LEFT JOIN application a ON a.id = fp.application_id
        LEFT JOIN fee_plan_instalment i ON i.id = f.instalment_id
        LEFT JOIN app_user ru ON ru.id = f.requested_by
        LEFT JOIN app_user du ON du.id = f.decided_by
        WHERE f.id = %s
        LIMIT 1
        """,
        (approval_id,),
    ).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Approval request not found.")
    out = _approval_out(row)
    if row["sequence"]:
        out["instalment_label"] = f"Instalment {row['sequence']}: {row['installment_label']}"
    return out


@router.get("/approvals")
def list_approvals(request: Request, user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    page_size, cursor = page_params(request, {"status"})
    qp = request.query_params
    where, args = ["1=1"], []
    status = (qp.get("status") or "pending").strip()
    if status != "all":
        if status not in ("pending", "approved", "rejected"):
            raise AppError(400, "INVALID_FILTER", "status must be pending, approved, rejected or all.", fields={"status": "bad value"})
        where.append("f.status = %s")
        args.append(status)
    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append("(f.created_at, f.id) < (%s::timestamptz, %s::uuid)")
        args.extend([str(key), last_id])
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(
            f"""
            SELECT f.*, s.full_name AS student_name, s.student_no, a.application_no,
                   ru.full_name AS requested_by_name, du.full_name AS decided_by_name,
                   i.sequence, i.label AS instalment_label
            FROM finance_approval f
            JOIN student s ON s.id = f.student_id
            LEFT JOIN fee_plan fp ON fp.student_id = s.id
            LEFT JOIN application a ON a.id = fp.application_id
            LEFT JOIN fee_plan_instalment i ON i.id = f.instalment_id
            LEFT JOIN app_user ru ON ru.id = f.requested_by
            LEFT JOIN app_user du ON du.id = f.decided_by
            WHERE {' AND '.join(where)}
            ORDER BY f.created_at DESC, f.id DESC LIMIT %s
            """,
            (*args, page_size + 1),
        ).fetchall()
    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = encode_cursor(rows[-1]["created_at"].isoformat(), str(rows[-1]["id"])) if more and rows else None
    items: list[dict] = []
    for row in rows:
        out = _approval_out(row)
        if row["sequence"]:
            out["instalment_label"] = f"Instalment {row['sequence']}: {row['instalment_label']}"
        items.append(out)
    return {"items": items, "next_cursor": next_cursor}


@router.post("/approvals", status_code=201)
def create_approval(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("finance.allocate")),
) -> dict:
    """Accounts officer asks for a refund or a waiver. The finance head decides later."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    allowed = {"kind", "student_id", "instalment_id", "amount_paise", "reason"}
    errors: dict[str, str] = {k: "Unknown field." for k in payload if k not in allowed}
    kind = str(payload.get("kind") or "").strip()
    if kind not in ("refund", "waiver"):
        errors["kind"] = "Choose refund or waiver."
    amount = _parse_amount_paise(payload.get("amount_paise"), "amount_paise", errors)
    reason = str(payload.get("reason") or "").strip()
    if len(reason) < 3 or len(reason) > 300:
        errors["reason"] = "Use 3 to 300 characters."
    try:
        student_uuid = str(UUID(str(payload.get("student_id") or "")))
    except ValueError:
        errors["student_id"] = "Not a valid id."
        student_uuid = None
    instalment_uuid = None
    if kind == "waiver":
        try:
            instalment_uuid = str(UUID(str(payload.get("instalment_id") or "")))
        except ValueError:
            errors["instalment_id"] = "A waiver needs the instalment id."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    with app_connection(user.organization_id) as conn:
        student = _one(conn, "SELECT * FROM student WHERE id = %s", (student_uuid,))
        if student is None:
            raise AppError(404, "NOT_FOUND", "Student not found.")
        if kind == "refund":
            credit = _credit_balance(conn, student_uuid)
            if amount > credit:
                raise AppError(
                    422, "OVER_REFUND",
                    f"The refund is more than the credit balance (₹{_rupees(credit)}).",
                    fields={"credit_paise": str(credit), "requested_paise": str(amount)},
                )
        else:
            inst = conn.execute(
                """
                SELECT i.* FROM fee_plan_instalment i JOIN fee_plan f ON f.id = i.fee_plan_id
                WHERE i.id = %s AND f.student_id = %s
                """,
                (instalment_uuid, student_uuid),
            ).fetchone()
            if inst is None:
                raise AppError(404, "NOT_FOUND", "Instalment not found for this student.")
            due = int(inst["amount_paise"]) - int(inst["paid_paise"]) - int(inst["waived_paise"])
            if amount > due:
                raise AppError(
                    422, "OVER_WAIVER",
                    f"The waiver is more than the amount due on instalment {inst['sequence']} (₹{_rupees(due)}).",
                    fields={"due_paise": str(due), "requested_paise": str(amount)},
                )
        row = conn.execute(
            """
            INSERT INTO finance_approval
                (organization_id, kind, student_id, instalment_id, amount_paise, reason, requested_by,
                 created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                user.organization_id, kind, student_uuid, instalment_uuid, amount, reason, user.user_id,
                user.user_id, user.user_id,
            ),
        ).fetchone()
        _audit(
            conn, user, request, f"finance.{kind}.requested", "finance_approval", row["id"],
            f"Asked for a {kind} of ₹{_rupees(amount)} for {student['full_name']} ({student['student_no']}): {reason}",
            {"kind": kind, "student_id": student_uuid, "amount_paise": amount, "reason": reason},
        )
        out = _approval_view(conn, str(row["id"]))
    return {"item": out}


@router.post("/approvals/{approval_id}/decision")
def decide_approval(
    approval_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("finance.read")),
) -> dict:
    """Finance head approves or rejects a refund or waiver. Two people are needed (AC5)."""
    target = _uuid_path(approval_id, "Approval request")
    body = payload if isinstance(payload, dict) else {}
    decision = str(body.get("decision") or "").strip().lower()
    if decision not in ("approve", "reject"):
        raise AppError(422, "VALIDATION_ERROR", "Choose approve or reject.", fields={"decision": "Use approve or reject."})
    note = _clean_note(body.get("note"))
    blocked = False
    result: dict | None = None
    with app_connection(user.organization_id) as conn:
        row = _get_approval(conn, target, for_update=True)
        if row["status"] != "pending":
            raise AppError(409, "INVALID_STATE", "This request is already decided.")
        needed = "finance.approve_refund" if row["kind"] == "refund" else "finance.approve_waiver"
        if str(row["requested_by"]) == user.user_id:
            # PRD AC5: the same person cannot approve. Keep an audit row, then stop.
            _audit(
                conn, user, request, "finance.approval.self_approval_blocked", "finance_approval", target,
                f"Blocked self approval of {row['kind']} request of ₹{_rupees(row['amount_paise'])} (403 SELF_APPROVAL)",
                {"kind": row["kind"], "decision": decision, "amount_paise": int(row["amount_paise"])},
            )
            blocked = True
        elif not has_permission(user.role_code, needed):
            raise AppError(403, "FORBIDDEN", f"Your role cannot decide a {row['kind']} request.")
        elif decision == "reject":
            conn.execute(
                "UPDATE finance_approval SET status = 'rejected', decided_by = %s, decided_at = now(), "
                "decision_note = %s, version = version + 1, updated_by = %s WHERE id = %s",
                (user.user_id, note, user.user_id, target),
            )
            _audit(
                conn, user, request, f"finance.{row['kind']}.rejected", "finance_approval", target,
                f"Rejected {row['kind']} request of ₹{_rupees(row['amount_paise'])}",
                {"kind": row["kind"], "amount_paise": int(row["amount_paise"]), "note": note},
            )
            result = _approval_view(conn, target)
        else:
            if row["kind"] == "refund":
                credit = _credit_balance(conn, str(row["student_id"]))
                if int(row["amount_paise"]) > credit:
                    raise AppError(
                        422, "OVER_REFUND",
                        f"The refund is more than the credit balance (₹{_rupees(credit)}).",
                        fields={"credit_paise": str(credit), "requested_paise": str(int(row["amount_paise"]))},
                    )
                _outbox(
                    conn, user.organization_id, "refund_approved", "finance_approval", target,
                    {
                        "approval_id": target,
                        "student_id": str(row["student_id"]),
                        "amount_paise": int(row["amount_paise"]),
                        "requested_by": str(row["requested_by"]),
                        "approved_by": user.user_id,
                    },
                )
            else:
                inst = conn.execute(
                    "SELECT * FROM fee_plan_instalment WHERE id = %s FOR UPDATE", (row["instalment_id"],)
                ).fetchone()
                if inst is None:
                    raise AppError(404, "NOT_FOUND", "Instalment not found.")
                amount_paise = int(inst["amount_paise"])
                paid = int(inst["paid_paise"])
                new_waived = int(inst["waived_paise"]) + int(row["amount_paise"])
                if paid + new_waived > amount_paise:
                    due = amount_paise - paid - int(inst["waived_paise"])
                    raise AppError(
                        422, "OVER_WAIVER",
                        f"The waiver is more than the amount due on instalment {inst['sequence']} (₹{_rupees(due)}).",
                        fields={"due_paise": str(due), "requested_paise": str(int(row["amount_paise"]))},
                    )
                status = _instalment_status(amount_paise, paid, new_waived)
                conn.execute(
                    "UPDATE fee_plan_instalment SET waived_paise = %s, status = %s, version = version + 1, "
                    "updated_by = %s WHERE id = %s",
                    (new_waived, status, user.user_id, inst["id"]),
                )
            conn.execute(
                "UPDATE finance_approval SET status = 'approved', decided_by = %s, decided_at = now(), "
                "decision_note = %s, version = version + 1, updated_by = %s WHERE id = %s",
                (user.user_id, note, user.user_id, target),
            )
            _audit(
                conn, user, request, f"finance.{row['kind']}.approved", "finance_approval", target,
                f"Approved {row['kind']} of ₹{_rupees(row['amount_paise'])} after a second person checked it",
                {"kind": row["kind"], "amount_paise": int(row["amount_paise"]), "note": note},
            )
            result = _approval_view(conn, target)
    if blocked:
        raise AppError(
            403,
            "SELF_APPROVAL",
            "Two people are needed. Another approver must decide the request you created.",
        )
    if result is None:
        raise AppError(404, "NOT_FOUND", "Approval request not found.")
    return {"item": result}


# ---------- receipts, journal and ledger ----------


@router.get("/receipts")
def list_receipts(request: Request, user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    page_size, cursor = page_params(request, {"student_id", "q"})
    qp = request.query_params
    where, args = ["1=1"], []
    if qp.get("student_id"):
        where.append("r.student_id = %s")
        args.append(_uuid_path(qp["student_id"], "Student"))
    q = (qp.get("q") or "").strip()
    if q:
        pattern = f"%{q}%"
        where.append("(r.receipt_no ILIKE %s OR s.full_name ILIKE %s OR s.student_no ILIKE %s)")
        args.extend([pattern, pattern, pattern])
    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append("(r.created_at, r.id) < (%s::timestamptz, %s::uuid)")
        args.extend([str(key), last_id])
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(
            f"""
            SELECT r.*, s.full_name AS student_name, s.student_no, a.application_no, p.bank_reference,
                   p.value_date, p.narration
            FROM receipt r
            JOIN student s ON s.id = r.student_id
            JOIN fee_plan f ON f.student_id = s.id
            JOIN application a ON a.id = f.application_id
            JOIN payment p ON p.id = r.payment_id
            WHERE {' AND '.join(where)}
            ORDER BY r.created_at DESC, r.id DESC LIMIT %s
            """,
            (*args, page_size + 1),
        ).fetchall()
    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = encode_cursor(rows[-1]["created_at"].isoformat(), str(rows[-1]["id"])) if more and rows else None
    return {"items": [_receipt_out(r) for r in rows], "next_cursor": next_cursor}


@router.get("/receipts/{receipt_id}/pdf")
def receipt_pdf(
    receipt_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("finance.read")),
) -> Response:
    target = _uuid_path(receipt_id, "Receipt")
    with app_connection(user.organization_id) as conn:
        row = _one(
            conn,
            """
            SELECT r.*, s.full_name AS student_name, s.student_no, a.application_no, p.bank_reference,
                   p.value_date, p.narration
            FROM receipt r
            JOIN student s ON s.id = r.student_id
            JOIN fee_plan f ON f.student_id = s.id
            JOIN application a ON a.id = f.application_id
            JOIN payment p ON p.id = r.payment_id
            WHERE r.id = %s
            """,
            (target,),
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "Receipt not found.")
        org = _one(conn, "SELECT name FROM organization WHERE id = %s", (user.organization_id,))
        allocation_rows = conn.execute(
            """
            SELECT a.*, i.sequence, i.label AS instalment_label
            FROM payment_allocation a LEFT JOIN fee_plan_instalment i ON i.id = a.instalment_id
            WHERE a.receipt_id = %s ORDER BY a.created_at, a.id
            """,
            (target,),
        ).fetchall()
    lines: list[str] = []
    if org:
        lines.append(str(org["name"]))
    lines += [
        f"Receipt number: {row['receipt_no']}",
        f"Date: {row['issued_on'].isoformat()}",
        f"Student: {row['student_name']} ({row['student_no']})",
        f"Application: {row['application_no']}",
        f"Amount received: INR {_rupees(int(row['amount_paise']))}",
        f"Bank reference: {row['bank_reference']}",
        f"Value date: {row['value_date'].isoformat()}",
    ]
    if row["narration"]:
        lines.append(f"Narration: {row['narration']}")
    for a in allocation_rows:
        if a["kind"] == "instalment" and a["sequence"]:
            label = f"Instalment {a['sequence']}: {a['instalment_label']}"
        elif a["kind"] == "credit":
            label = "Credit kept in the student account"
        else:
            label = "Allocation"
        status = "" if a["status"] == "active" else " (reversed)"
        lines.append(f"  {label}: INR {_rupees(int(a['amount_paise']))}{status}")
    lines.append("This receipt was issued by the accounts office.")
    pdf = simple_pdf("Fee Receipt", lines)
    with app_connection(user.organization_id) as audit_conn:
        _audit(audit_conn, user, request, "finance.receipt.pdf", "receipt", target, f"Opened receipt {row['receipt_no']} as PDF")
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{row["receipt_no"]}.pdf"'},
    )


def _csv_response(filename: str, lines: list[list[Any]]) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for line in lines:
        writer.writerow(line)
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/finance/journal.csv")
def journal_csv(request: Request, user: CurrentUser = Depends(require_permission("finance.read"))) -> Response:
    """Journal file for accounting: allocations, reversals, refunds and waivers."""
    rows: list[list[Any]] = [[
        "entry_date", "entry_type", "receipt_no", "student_no", "application_no", "description",
        "amount_paise", "status", "payment_reference", "narration",
    ]]
    with app_connection(user.organization_id) as conn:
        allocations = conn.execute(
            """
            SELECT a.*, r.receipt_no, r.issued_on, s.student_no, s.full_name AS student_name,
                   a2.application_no, p.bank_reference, p.narration, i.sequence, i.label AS instalment_label
            FROM payment_allocation a
            JOIN receipt r ON r.id = a.receipt_id
            JOIN student s ON s.id = a.student_id
            JOIN fee_plan f ON f.student_id = s.id
            JOIN application a2 ON a2.id = f.application_id
            JOIN payment p ON p.id = a.payment_id
            LEFT JOIN fee_plan_instalment i ON i.id = a.instalment_id
            ORDER BY r.created_at, a.created_at, a.id
            """
        ).fetchall()
        approvals = conn.execute(
            """
            SELECT fa.*, s.student_no, s.full_name AS student_name, a.application_no, p.bank_reference
            FROM finance_approval fa
            JOIN student s ON s.id = fa.student_id
            JOIN fee_plan f ON f.student_id = s.id
            JOIN application a ON a.id = f.application_id
            LEFT JOIN payment p ON p.id = (SELECT a2.payment_id FROM reversal a2 WHERE a2.student_id = s.id LIMIT 1)
            WHERE fa.status = 'approved'
            ORDER BY fa.decided_at
            """
        ).fetchall()
    for a in allocations:
        if a["kind"] == "instalment" and a["sequence"]:
            description = f"Instalment {a['sequence']}: {a['instalment_label']}"
        elif a["kind"] == "credit":
            description = "Credit kept"
        else:
            description = "Allocation"
        active = a["status"] == "active"
        rows.append([
            a["issued_on"].isoformat(), "receipt" if active else "reversal", a["receipt_no"], a["student_no"],
            a["application_no"], description, int(a["amount_paise"]) if active else -int(a["amount_paise"]),
            a["status"], a["bank_reference"], a["narration"] or "",
        ])
    for fa in approvals:
        rows.append([
            (fa["decided_at"].date() if fa["decided_at"] else fa["created_at"].date()).isoformat(),
            fa["kind"], "", fa["student_no"], fa["application_no"], fa["reason"],
            -int(fa["amount_paise"]), fa["status"], fa["bank_reference"] or "", "",
        ])
    with app_connection(user.organization_id) as conn:
        _audit(
            conn, user, request, "finance.journal.exported", "journal", None,
            f"Exported the journal CSV ({len(rows) - 1} rows) for accounting",
            {"rows": len(rows) - 1},
        )
    return _csv_response("journal.csv", rows)


def _student_summary(conn, student_id: str) -> dict:
    row = conn.execute(
        """
        SELECT s.*, a.application_no, p.code AS programme_code, f.id AS fee_plan_id,
               f.total_paise, f.scholarship_paise, f.name AS plan_name
        FROM student s
        JOIN fee_plan f ON f.student_id = s.id
        JOIN application a ON a.id = f.application_id
        JOIN programme p ON p.id = s.programme_id
        WHERE s.id = %s
        ORDER BY f.created_at DESC LIMIT 1
        """,
        (student_id,),
    ).fetchone()
    if row is None:
        return {}
    due = _plan_due(conn, str(row["fee_plan_id"]))
    credit = _credit_balance(conn, student_id)
    return {
        "student_id": student_id,
        "student_no": row["student_no"],
        "full_name": row["full_name"],
        "application_no": row["application_no"],
        "programme_code": row["programme_code"],
        "fee_plan_id": str(row["fee_plan_id"]),
        "plan_name": row["plan_name"],
        "total_paise": int(row["total_paise"]),
        "scholarship_paise": int(row["scholarship_paise"]),
        "due_paise": due,
        "credit_paise": credit,
    }


@router.get("/finance/students")
def search_students(request: Request, user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    """Search students with a fee plan. Enrolled students first, then accepted applicants."""
    page_size, _ = page_params(request, {"q"})
    q = (request.query_params.get("q") or "").strip()
    with app_connection(user.organization_id) as conn:
        enrolled_rows = conn.execute(
            """
            SELECT s.id, s.student_no, s.full_name, a.application_no, p.code AS programme_code,
                   f.id AS fee_plan_id, f.total_paise, f.scholarship_paise, pr.name AS programme_name
            FROM student s
            JOIN fee_plan f ON f.student_id = s.id AND f.status = 'active'
            JOIN application a ON a.id = f.application_id
            JOIN programme p ON p.id = s.programme_id
            JOIN programme pr ON pr.id = s.programme_id
            WHERE (%s = '' OR s.full_name ILIKE %s OR s.student_no ILIKE %s OR a.application_no ILIKE %s)
            ORDER BY s.full_name LIMIT %s
            """,
            (q, f"%{q}%", f"%{q}%", f"%{q}%", page_size),
        ).fetchall()
        pending_rows = conn.execute(
            """
            SELECT a.id AS application_id, a.applicant_name, a.application_no, p.code AS programme_code,
                   p.name AS programme_name, f.id AS fee_plan_id, f.total_paise, f.scholarship_paise
            FROM application a
            JOIN fee_plan f ON f.application_id = a.id AND f.status = 'active'
            JOIN programme p ON p.id = a.programme_id
            WHERE a.status = 'accepted' AND f.student_id IS NULL
              AND (%s = '' OR a.applicant_name ILIKE %s OR a.application_no ILIKE %s)
            ORDER BY a.applicant_name LIMIT %s
            """,
            (q, f"%{q}%", f"%{q}%", page_size),
        ).fetchall()
        items = []
        for row in enrolled_rows:
            due = _plan_due(conn, str(row["fee_plan_id"]))
            items.append(
                {
                    "student_id": str(row["id"]),
                    "student_no": row["student_no"],
                    "full_name": row["full_name"],
                    "application_id": None,
                    "application_no": row["application_no"],
                    "programme_code": row["programme_code"],
                    "programme_name": row["programme_name"],
                    "fee_plan_id": str(row["fee_plan_id"]),
                    "total_paise": int(row["total_paise"]),
                    "scholarship_paise": int(row["scholarship_paise"]),
                    "due_paise": due,
                    "credit_paise": _credit_balance(conn, str(row["id"])),
                    "enrolled": True,
                }
            )
        for row in pending_rows:
            due = _plan_due(conn, str(row["fee_plan_id"]))
            items.append(
                {
                    "student_id": None,
                    "student_no": None,
                    "full_name": row["applicant_name"],
                    "application_id": str(row["application_id"]),
                    "application_no": row["application_no"],
                    "programme_code": row["programme_code"],
                    "programme_name": row["programme_name"],
                    "fee_plan_id": str(row["fee_plan_id"]),
                    "total_paise": int(row["total_paise"]),
                    "scholarship_paise": int(row["scholarship_paise"]),
                    "due_paise": due,
                    "credit_paise": 0,
                    "enrolled": False,
                }
            )
    return {"items": items}


def build_ledger(conn, student_row: dict) -> dict:
    """Student ledger with a running balance: charges + reversals + refunds - payments - waivers - credits."""
    plan = _one(
        conn,
        "SELECT * FROM fee_plan WHERE student_id = %s ORDER BY created_at DESC LIMIT 1",
        (student_row["id"],),
    )
    if plan is None:
        raise AppError(404, "NOT_FOUND", "No fee plan for this student yet.")
    instalments = conn.execute(
        "SELECT * FROM fee_plan_instalment WHERE fee_plan_id = %s ORDER BY sequence", (plan["id"],)
    ).fetchall()
    allocations = conn.execute(
        """
        SELECT a.*, r.receipt_no, r.issued_on, p.bank_reference, i.sequence, i.label AS instalment_label
        FROM payment_allocation a
        JOIN receipt r ON r.id = a.receipt_id
        JOIN payment p ON p.id = a.payment_id
        LEFT JOIN fee_plan_instalment i ON i.id = a.instalment_id
        WHERE a.student_id = %s
        ORDER BY a.created_at, a.id
        """,
        (student_row["id"],),
    ).fetchall()
    approvals = conn.execute(
        "SELECT * FROM finance_approval WHERE student_id = %s AND status = 'approved' ORDER BY decided_at, id",
        (student_row["id"],),
    ).fetchall()

    entries: list[dict] = []
    kind_rank = {"charge": 0, "payment": 1, "credit": 2, "reversal": 3, "waiver": 4, "refund": 5}

    def add(entry_date, sort_ts, row_id, kind: str, description: str, reference: str, debit: int, credit: int) -> None:
        entries.append(
            {
                "_sort": (entry_date, kind_rank.get(kind, 9), sort_ts.isoformat() if sort_ts else "", row_id),
                "date": entry_date,
                "kind": kind,
                "description": description,
                "reference": reference,
                "debit_paise": debit,
                "credit_paise": credit,
            }
        )

    plan_date = plan["created_at"].date().isoformat()
    for inst in instalments:
        add(
            plan_date, plan["created_at"], f"charge-{int(inst['sequence']):02d}", "charge",
            f"Instalment {inst['sequence']}: {inst['label']}",
            f"due {inst['due_on'].isoformat()}", int(inst["amount_paise"]), 0,
        )
    for a in allocations:
        reversed_flag = a["status"] == "reversed"
        if a["kind"] == "instalment" and a["sequence"]:
            desc = f"Payment received · instalment {a['sequence']}: {a['instalment_label']}"
        else:
            desc = "Extra payment kept as credit"
        # The original payment stays visible, also after a reversal (nothing is deleted).
        add(
            a["issued_on"].isoformat(), a["created_at"], str(a["id"]),
            "payment" if a["kind"] == "instalment" else "credit",
            desc + (" (reversed)" if reversed_flag else ""),
            f"receipt {a['receipt_no']} · {a['bank_reference']}", 0, int(a["amount_paise"]),
        )
        if reversed_flag:
            if a["kind"] == "instalment" and a["sequence"]:
                what = f"instalment {a['sequence']}: {a['instalment_label']}"
            else:
                what = "credit kept"
            reversed_at = a["reversed_at"] or a["created_at"]
            add(
                reversed_at.date().isoformat(), reversed_at, f"rev-{a['id']}", "reversal",
                f"Payment reversed · {what} · {a['reversal_reason'] or ''}".rstrip(" ·"),
                f"receipt {a['receipt_no']} · {a['bank_reference']}", int(a["amount_paise"]), 0,
            )
    for ap in approvals:
        when = ap["decided_at"] or ap["created_at"]
        if ap["kind"] == "waiver":
            add(
                when.date().isoformat(), when, str(ap["id"]), "waiver",
                f"Waiver approved: {ap['reason']}", "approval", 0, int(ap["amount_paise"]),
            )
        else:
            add(
                when.date().isoformat(), when, str(ap["id"]), "refund",
                f"Refund approved: {ap['reason']}", "approval", int(ap["amount_paise"]), 0,
            )
    entries.sort(key=lambda e: e["_sort"])
    balance = 0
    out_entries: list[dict] = []
    for entry in entries:
        balance += entry["debit_paise"] - entry["credit_paise"]
        out_entries.append(
            {
                "date": entry["date"],
                "kind": entry["kind"],
                "description": entry["description"],
                "reference": entry["reference"],
                "debit_paise": entry["debit_paise"],
                "credit_paise": entry["credit_paise"],
                "balance_paise": balance,
            }
        )
    charged = sum(int(i["amount_paise"]) for i in instalments)
    paid = sum(int(a["amount_paise"]) for a in allocations if a["status"] == "active" and a["kind"] == "instalment")
    credited = sum(int(a["amount_paise"]) for a in allocations if a["status"] == "active" and a["kind"] == "credit")
    reversed_total = sum(int(a["amount_paise"]) for a in allocations if a["status"] == "reversed")
    waived = sum(int(ap["amount_paise"]) for ap in approvals if ap["kind"] == "waiver")
    refunded = sum(int(ap["amount_paise"]) for ap in approvals if ap["kind"] == "refund")
    due = sum(int(i["amount_paise"]) - int(i["paid_paise"]) - int(i["waived_paise"]) for i in instalments)
    fee_heads = plan.get("fee_heads") or []
    gross = sum(int(h.get("amount_paise", 0)) for h in fee_heads) or int(plan["total_paise"]) + int(plan["scholarship_paise"])
    return {
        "student": {
            "id": str(student_row["id"]),
            "student_no": student_row["student_no"],
            "full_name": student_row["full_name"],
        },
        "plan": {
            "id": str(plan["id"]),
            "name": plan["name"],
            "currency": plan["currency"],
            "total_paise": int(plan["total_paise"]),
            "gross_paise": gross,
            "scholarship_paise": int(plan["scholarship_paise"]),
            "fee_heads": fee_heads,
            "status": plan["status"],
            "instalments": [
                {
                    "id": str(i["id"]),
                    "sequence": i["sequence"],
                    "label": i["label"],
                    "amount_paise": int(i["amount_paise"]),
                    "due_on": _iso(i["due_on"]),
                    "paid_paise": int(i["paid_paise"]),
                    "waived_paise": int(i["waived_paise"]),
                    "due_paise": int(i["amount_paise"]) - int(i["paid_paise"]) - int(i["waived_paise"]),
                    "status": i["status"],
                    "payment_reference": i["payment_reference"],
                    "paid_at": _iso(i["paid_at"]),
                }
                for i in instalments
            ],
        },
        "entries": out_entries,
        "summary": {
            "charged_paise": charged,
            "paid_paise": paid,
            "credited_paise": credited,
            "reversed_paise": reversed_total,
            "waived_paise": waived,
            "refunded_paise": refunded,
            "due_paise": due,
            "credit_paise": _credit_balance(conn, str(student_row["id"])),
            "total_paise": int(plan["total_paise"]),
            "scholarship_paise": int(plan["scholarship_paise"]),
            "gross_paise": gross,
        },
    }


@router.get("/finance/students/{student_id}/ledger")
def student_ledger(student_id: str, user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    target = _uuid_path(student_id, "Student")
    with app_connection(user.organization_id) as conn:
        student = _one(conn, "SELECT * FROM student WHERE id = %s", (target,))
        if student is None:
            raise AppError(404, "NOT_FOUND", "Student not found.")
        return build_ledger(conn, student)


@router.get("/finance/overview")
def finance_overview(user: CurrentUser = Depends(require_permission("finance.read"))) -> dict:
    """Small summary for the matching screen: queue counts and collection numbers."""
    with app_connection(user.organization_id) as conn:
        counts = {
            row["status"]: int(row["n"])
            for row in conn.execute("SELECT status, count(*) AS n FROM payment GROUP BY status").fetchall()
        }
        unmatched_paise = conn.execute(
            "SELECT COALESCE(sum(p.amount_paise - COALESCE((SELECT sum(a.amount_paise) FROM payment_allocation a "
            "WHERE a.payment_id = p.id AND a.status = 'active'), 0)), 0) AS n "
            "FROM payment p WHERE p.status IN ('unmatched', 'partly_allocated')"
        ).fetchone()["n"]
        received_paise = conn.execute(
            "SELECT COALESCE(sum(amount_paise), 0) AS n FROM payment_allocation WHERE status = 'active' AND kind = 'instalment'"
        ).fetchone()["n"]
        credit_paise = conn.execute(
            "SELECT COALESCE(sum(amount_paise), 0) AS n FROM payment_allocation WHERE status = 'active' AND kind = 'credit'"
        ).fetchone()["n"]
        pending_approvals = conn.execute(
            "SELECT count(*) AS n FROM finance_approval WHERE status = 'pending'"
        ).fetchone()["n"]
        last_statement = _one(conn, "SELECT * FROM bank_statement ORDER BY created_at DESC, id DESC LIMIT 1")
    return {
        "queue": counts.get("unmatched", 0) + counts.get("partly_allocated", 0),
        "matched": counts.get("matched", 0),
        "not_fee": counts.get("not_fee", 0),
        "unmatched_paise": int(unmatched_paise),
        "received_paise": int(received_paise),
        "credit_paise": int(credit_paise),
        "pending_approvals": int(pending_approvals),
        "last_statement": _statement_out(last_statement) if last_statement else None,
        "match_formula": settings.match_formula,
        "auto_match_from": settings.auto_match_from,
        "auto_match_margin": settings.auto_match_margin,
    }
