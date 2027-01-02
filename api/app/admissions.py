"""Admissions Desk (PRD 3, 6.1, 9.2 CI-S2, 9.9 CI-S9, 12.3).

Path: enquiry -> application -> checklist -> document upload and check ->
eligibility -> recommend -> registrar approves (offer + seat hold in one
transaction with a row lock) -> fee plan -> acceptance + first instalment ->
enrolled + outbox event.

Permissions:
- admissions.read         list and view records (Admissions Officer, Registrar)
- admissions.write        enquiry, application, convert, upload, accept, reject, merge
- document.read           open a document file and ask the AI helper for a suggestion
- document.verify         verify a document or return it with a reason
- application.recommend   recommend when the checks pass
- application.approve     approve: offer + seat hold + fee plan
- admissions.rules        add or change eligibility rules (Registrar)

Rules kept here:
- Free seats = capacity - enrolled - active holds (holds past reply time do not count).
- One active seat hold per application (database unique index).
- An applicant under 18 needs a guardian name and mobile (PRD AC4).
- Recommend needs every checklist document verified (PRD AC2, 422 DOCUMENT_MISSING).
- Approve with no free seat returns 409 NO_SEAT plus a waiting list suggestion (PRD AC1).
- Acceptance and the first instalment make the student record and the student_enrolled event.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from uuid import UUID

import psycopg
from fastapi import APIRouter, Body, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse, Response

from . import storage
from .ai import gateway
from .auth import CurrentUser, require_permission
from .config import settings
from .db import app_connection, audit_denied, write_audit
from .errors import AppError
from .paging import decode_cursor, encode_cursor, page_params
from .permissions import has_permission

router = APIRouter(prefix="/admissions")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

DOC_KINDS: dict[str, str] = {
    "photo": "Passport photo",
    "marksheet_10": "Class 10 marksheet",
    "marksheet_12": "Class 12 marksheet",
    "id_proof": "Identity proof",
    "transfer_certificate": "Transfer certificate",
    "category_certificate": "Category certificate",
}
DEFAULT_CHECKLIST = ["photo", "marksheet_10", "marksheet_12", "id_proof"]
DOC_STATUSES = ("missing", "uploaded", "verified", "returned")
RULE_TYPES = ("min_age_years", "min_percentage", "required_documents", "guardian_under_age")
MINOR_AGE = 18

STATUS_LABELS = {
    "draft": "Draft",
    "submitted": "Submitted",
    "recommended": "Recommended",
    "waiting_list": "Waiting list",
    "offered": "Offer sent",
    "accepted": "Accepted",
    "enrolled": "Enrolled",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
    "offer_expired": "Offer expired",
    "merged": "Merged",
}
STAGES = [
    ("submitted", "Submitted"),
    ("recommended", "Recommended"),
    ("waiting_list", "Waiting list"),
    ("offered", "Offer sent"),
    ("accepted", "Accepted"),
    ("enrolled", "Enrolled"),
]


# ---------- small helpers ----------


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _out(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _out(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_out(v) for v in value]
    return _iso(value)


def _uuid_path(raw: str, label: str) -> str:
    try:
        return str(UUID(raw))
    except ValueError as exc:
        raise AppError(404, "NOT_FOUND", f"{label} not found.") from exc


def _one(conn, sql: str, args: tuple = ()) -> dict | None:
    return conn.execute(sql, args).fetchone()


def normalize_mobile(raw: Any) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def age_on(dob: date, on_date: date) -> int:
    return on_date.year - dob.year - ((on_date.month, on_date.day) < (dob.month, dob.day))


def _next_no(conn, org_id: str, table: str, column: str, prefix: str, *, year: int | None = None) -> str:
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{org_id}:{column}",))
    count = conn.execute(
        f"SELECT count(*) AS n FROM {table} WHERE organization_id = %s", (org_id,)
    ).fetchone()["n"]
    if year is not None:
        return f"{prefix}-{year % 100:02d}-{count + 1:04d}"
    return f"{prefix}-{date.today().year}-{count + 1:04d}"


# ---------- validation ----------


def _required_text(payload: dict, name: str, errors: dict, *, min_len=1, max_len=120) -> str | None:
    raw = payload.get(name)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        errors[name] = "This field is required."
        return None
    value = str(raw).strip()
    if len(value) < min_len:
        errors[name] = f"Use at least {min_len} characters."
        return None
    if len(value) > max_len:
        errors[name] = f"Use at most {max_len} characters."
        return None
    return value


def _optional_text(payload: dict, name: str, errors: dict, *, max_len=120, lower=False) -> str | None:
    if name not in payload:
        return None
    raw = payload.get(name)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    value = str(raw).strip()
    if lower:
        value = value.lower()
    if len(value) > max_len:
        errors[name] = f"Use at most {max_len} characters."
        return None
    return value


def _mobile_field(payload: dict, name: str, errors: dict, *, required=True) -> str | None:
    raw = payload.get(name)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if required:
            errors[name] = "This field is required."
        return None
    digits = normalize_mobile(raw)
    if len(digits) != 10:
        errors[name] = "Use a 10 digit mobile number."
        return None
    return digits


def _email_field(payload: dict, name: str, errors: dict) -> str | None:
    raw = payload.get(name)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    value = str(raw).strip().lower()
    if len(value) > 254 or not EMAIL_RE.match(value):
        errors[name] = "Use an email like name@example.edu."
        return None
    return value


def _date_field(payload: dict, name: str, errors: dict, *, required=True) -> date | None:
    raw = payload.get(name)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if required:
            errors[name] = "This field is required."
        return None
    try:
        value = date.fromisoformat(str(raw).strip())
    except ValueError:
        errors[name] = "Use a date like 2008-04-12."
        return None
    if value > date.today():
        errors[name] = "The date cannot be in the future."
        return None
    return value


def _ref_fields(payload: dict, conn, errors: dict, *, programme_present: bool = True, intake_required: bool = True):
    programme_id = payload.get("programme_id")
    if programme_id in (None, ""):
        if programme_present:
            errors["programme_id"] = "This field is required."
        programme_id = None
    else:
        try:
            programme_id = str(UUID(str(programme_id)))
        except ValueError:
            errors["programme_id"] = "Not a valid id."
            programme_id = None
        else:
            if conn.execute("SELECT 1 FROM programme WHERE id = %s", (programme_id,)).fetchone() is None:
                errors["programme_id"] = "Programme not found."
                programme_id = None

    intake_id = payload.get("intake_id")
    if intake_id in (None, ""):
        if intake_required:
            errors["intake_id"] = "This field is required."
        intake_id = None
    else:
        try:
            intake_id = str(UUID(str(intake_id)))
        except ValueError:
            errors["intake_id"] = "Not a valid id."
            intake_id = None
        else:
            row = conn.execute("SELECT programme_id FROM intake WHERE id = %s", (intake_id,)).fetchone()
            if row is None:
                errors["intake_id"] = "Intake not found."
                intake_id = None
            elif programme_id is not None and str(row["programme_id"]) != programme_id:
                errors["intake_id"] = "This intake belongs to another programme."
                intake_id = None
    return programme_id, intake_id


def _clean_enquiry(payload: dict, conn) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    allowed = {"full_name", "mobile", "email", "date_of_birth", "programme_id", "intake_id", "notes", "source", "confirm_duplicate"}
    errors: dict[str, str] = {k: "Unknown field." for k in payload if k not in allowed}
    clean = {
        "full_name": _required_text(payload, "full_name", errors, min_len=2, max_len=120),
        "mobile": _mobile_field(payload, "mobile", errors),
        "email": _email_field(payload, "email", errors),
        "date_of_birth": _date_field(payload, "date_of_birth", errors, required=False),
        "notes": _optional_text(payload, "notes", errors, max_len=500),
    }
    programme_id, intake_id = _ref_fields(payload, conn, errors, intake_required=False)
    clean["programme_id"] = programme_id
    clean["intake_id"] = intake_id
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    return clean


def _clean_application(payload: dict, conn, *, partial=False, existing: dict | None = None) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    allowed = {
        "applicant_name", "mobile", "email", "date_of_birth", "programme_id", "intake_id",
        "guardian_name", "guardian_mobile", "guardian_email", "previous_school",
        "board_or_university", "marks_percentage", "confirm_duplicate", "draft",
    }
    errors: dict[str, str] = {k: "Unknown field." for k in payload if k not in allowed}
    clean: dict[str, Any] = {}
    if "applicant_name" in payload or not partial:
        clean["applicant_name"] = _required_text(payload, "applicant_name", errors, min_len=2, max_len=120)
    if "mobile" in payload or not partial:
        clean["mobile"] = _mobile_field(payload, "mobile", errors)
    if "email" in payload or not partial:
        clean["email"] = _email_field(payload, "email", errors)
    if "date_of_birth" in payload or not partial:
        clean["date_of_birth"] = _date_field(payload, "date_of_birth", errors)
    if "guardian_name" in payload or not partial:
        clean["guardian_name"] = _optional_text(payload, "guardian_name", errors, max_len=120)
    if "guardian_mobile" in payload or not partial:
        raw_guardian = payload.get("guardian_mobile")
        if raw_guardian in (None, ""):
            clean["guardian_mobile"] = None
        else:
            clean["guardian_mobile"] = _mobile_field(payload, "guardian_mobile", errors)
    if "guardian_email" in payload or not partial:
        clean["guardian_email"] = _email_field(payload, "guardian_email", errors)
    if "previous_school" in payload or not partial:
        clean["previous_school"] = _optional_text(payload, "previous_school", errors, max_len=160)
    if "board_or_university" in payload or not partial:
        clean["board_or_university"] = _optional_text(payload, "board_or_university", errors, max_len=160)
    if "marks_percentage" in payload or not partial:
        raw_marks = payload.get("marks_percentage")
        if raw_marks in (None, ""):
            clean["marks_percentage"] = None
        else:
            if isinstance(raw_marks, bool):
                errors["marks_percentage"] = "Use a number between 0 and 100."
            else:
                try:
                    marks = Decimal(str(raw_marks))
                except Exception:  # noqa: BLE001 - any parse error is the same message
                    errors["marks_percentage"] = "Use a number between 0 and 100."
                else:
                    if marks < 0 or marks > 100:
                        errors["marks_percentage"] = "Use a number between 0 and 100."
                    else:
                        clean["marks_percentage"] = marks

    if "programme_id" in payload or "intake_id" in payload or not partial:
        sub = {
            "programme_id": payload.get("programme_id", str(existing["programme_id"]) if existing else None),
            "intake_id": payload.get("intake_id", str(existing["intake_id"]) if existing else None),
        }
        programme_id, intake_id = _ref_fields(sub, conn, errors, intake_required=True)
        if "programme_id" in payload or not partial:
            clean["programme_id"] = programme_id
        if "intake_id" in payload or not partial:
            clean["intake_id"] = intake_id

    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    return clean


# ---------- checklist and rules ----------


def _active_rules(conn, programme_id: str) -> list[dict]:
    return conn.execute(
        "SELECT * FROM eligibility_rule WHERE programme_id = %s AND is_active = true ORDER BY rule_type, code",
        (programme_id,),
    ).fetchall()


def checklist_kinds(conn, programme_id: str) -> list[str]:
    row = _one(
        conn,
        "SELECT value FROM eligibility_rule WHERE programme_id = %s AND code = %s AND is_active = true",
        (programme_id, "required_documents"),
    )
    if row is not None:
        value = row["value"] or {}
        kinds = value.get("kinds") if isinstance(value, dict) else value
        if isinstance(kinds, list):
            clean = [k for k in kinds if k in DOC_KINDS]
            if clean:
                return clean
    return list(DEFAULT_CHECKLIST)


def _create_checklist(conn, user_id: str | None, org_id: str, application_id: str, programme_id: str) -> None:
    for kind in checklist_kinds(conn, programme_id):
        conn.execute(
            """
            INSERT INTO application_document
                (organization_id, application_id, kind, label, status, created_by, updated_by)
            VALUES (%s, %s, %s, %s, 'missing', %s, %s)
            ON CONFLICT (application_id, kind) DO NOTHING
            """,
            (org_id, application_id, kind, DOC_KINDS[kind], user_id, user_id),
        )


def _rules_out(rows: list[dict]) -> list[dict]:
    return [
        {
            "id": str(r["id"]),
            "programme_id": str(r["programme_id"]),
            "code": str(r["code"]),
            "label": r["label"],
            "rule_type": r["rule_type"],
            "value": r["value"],
            "source": r["source"],
            "effective_date": _iso(r["effective_date"]),
            "approved_by": str(r["approved_by"]) if r["approved_by"] else None,
            "approved_at": _iso(r["approved_at"]),
            "is_active": r["is_active"],
            "version": r["version"],
        }
        for r in rows
    ]


def _docs(conn, application_id: str) -> list[dict]:
    return conn.execute(
        "SELECT * FROM application_document WHERE application_id = %s ORDER BY created_at, kind",
        (application_id,),
    ).fetchall()


def _doc_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "kind": row["kind"],
        "label": row["label"],
        "status": row["status"],
        "file_name": row["file_name"],
        "mime_type": row["mime_type"],
        "size_bytes": row["size_bytes"],
        "has_file": row["storage_key"] is not None,
        "uploaded_at": _iso(row["uploaded_at"]),
        "verified_at": _iso(row["verified_at"]),
        "return_reason": row["return_reason"],
        "ai_suggestion": row["ai_suggestion"],
        "ai_checked_at": _iso(row["ai_checked_at"]),
        "ai_prompt_version": row["ai_prompt_version"],
        "ai_confidence": row["ai_confidence"],
        "version": row["version"],
    }


def _guardian_missing(app_row, age: int, minor_age: int = MINOR_AGE) -> dict[str, str]:
    """PRD AC4: an applicant under 18 needs a guardian name and mobile."""
    if age >= minor_age:
        return {}
    fields: dict[str, str] = {}
    if not app_row["guardian_name"]:
        fields["guardian_name"] = "Needed because the applicant is under 18."
    if not app_row["guardian_mobile"]:
        fields["guardian_mobile"] = "Needed because the applicant is under 18."
    return fields


def _minor_age_from_rules(conn, programme_id: str) -> int:
    for rule in _active_rules(conn, programme_id):
        if rule["rule_type"] == "guardian_under_age":
            try:
                return int(rule["value"])
            except (TypeError, ValueError):
                return MINOR_AGE
    return MINOR_AGE


def evaluate_eligibility(conn, app_row) -> dict:
    """Run the approved rules for the programme and keep the source and date."""
    intake = _one(conn, "SELECT starts_on FROM intake WHERE id = %s", (app_row["intake_id"],))
    ref_date = (intake["starts_on"] if intake and intake["starts_on"] else date.today())
    age = age_on(app_row["date_of_birth"], ref_date)
    docs = {d["kind"]: d for d in _docs(conn, app_row["id"])}
    results: list[dict] = []
    for rule in _active_rules(conn, app_row["programme_id"]):
        kind = rule["rule_type"]
        value = rule["value"]
        passed = True
        detail = "Passed"
        if kind == "min_age_years":
            minimum = int(value)
            passed = age >= minimum
            detail = f"Age on {ref_date.isoformat()} is {age}. Minimum is {minimum}."
        elif kind == "min_percentage":
            minimum_marks = float(value)
            marks = float(app_row["marks_percentage"]) if app_row["marks_percentage"] is not None else None
            passed = marks is not None and marks >= minimum_marks
            detail = (
                f"Marks {marks}%. Minimum is {minimum_marks}."
                if marks is not None
                else f"Add the class 12 marks. Minimum is {minimum_marks}%."
            )
        elif kind == "guardian_under_age":
            minor_age = int(value)
            if age < minor_age:
                passed = not _guardian_missing(app_row, age, minor_age)
                detail = "Guardian name and mobile are needed for a minor." if not passed else "Guardian details present."
            else:
                detail = f"Applicant is {age}. Guardian is not needed for age {minor_age} or more."
        elif kind == "required_documents":
            kinds = value.get("kinds") if isinstance(value, dict) else value
            kinds = [k for k in (kinds or []) if k in DOC_KINDS]
            pending = [DOC_KINDS[k] for k in kinds if (k not in docs or docs[k]["status"] != "verified")]
            passed = not pending
            detail = "All documents verified." if passed else "Not verified yet: " + ", ".join(pending) + "."
        results.append(
            {
                "code": str(rule["code"]),
                "label": rule["label"],
                "rule_type": kind,
                "passed": passed,
                "detail": detail,
                "source": rule["source"],
                "effective_date": _iso(rule["effective_date"]),
            }
        )
    hard = [r for r in results if r["rule_type"] != "required_documents"]
    return {
        "checked_on": ref_date.isoformat(),
        "age_years": age,
        "rules": results,
        "eligible": all(r["passed"] for r in hard),
        "documents_verified": all(d["status"] == "verified" for d in docs.values()),
    }


def _document_missing_fields(conn, app_row) -> dict[str, str]:
    docs = {d["kind"]: d for d in _docs(conn, app_row["id"])}
    fields: dict[str, str] = {}
    for kind in checklist_kinds(conn, app_row["programme_id"]):
        doc = docs.get(kind)
        if doc is None:
            fields[kind] = "missing"
        elif doc["status"] != "verified":
            fields[kind] = doc["status"]
    return fields


# ---------- duplicates ----------


def find_duplicates(
    conn,
    *,
    mobile: str | None,
    full_name: str | None,
    date_of_birth: str | None,
    exclude_application_id: str | None = None,
    exclude_enquiry_id: str | None = None,
) -> list[dict]:
    """Find matching applications and enquiries by mobile, or by name + date of birth."""
    matches: list[dict] = []

    def add(entity_type: str, row, reason: str) -> None:
        item = {
            "entity_type": entity_type,
            "id": str(row["id"]),
            "no": row["no"],
            "name": row["name"],
            "mobile": row["mobile"],
            "date_of_birth": _iso(row["date_of_birth"]),
            "reason": reason,
        }
        if item not in matches:
            matches.append(item)

    if mobile:
        for row in conn.execute(
            "SELECT id, application_no AS no, applicant_name AS name, mobile, date_of_birth "
            "FROM application WHERE mobile = %s AND status <> 'merged'",
            (mobile,),
        ).fetchall():
            if exclude_application_id and str(row["id"]) == exclude_application_id:
                continue
            add("application", row, "mobile")
        for row in conn.execute(
            "SELECT id, enquiry_no AS no, full_name AS name, mobile, date_of_birth "
            "FROM enquiry WHERE mobile = %s AND status <> 'closed'",
            (mobile,),
        ).fetchall():
            if exclude_enquiry_id and str(row["id"]) == exclude_enquiry_id:
                continue
            add("enquiry", row, "mobile")

    if full_name and date_of_birth:
        for row in conn.execute(
            "SELECT id, application_no AS no, applicant_name AS name, mobile, date_of_birth "
            "FROM application WHERE lower(applicant_name) = lower(%s) AND date_of_birth = %s "
            "AND status <> 'merged'",
            (full_name, date_of_birth),
        ).fetchall():
            if exclude_application_id and str(row["id"]) == exclude_application_id:
                continue
            add("application", row, "name_and_dob")
        for row in conn.execute(
            "SELECT id, enquiry_no AS no, full_name AS name, mobile, date_of_birth "
            "FROM enquiry WHERE lower(full_name) = lower(%s) AND date_of_birth = %s AND status <> 'closed'",
            (full_name, date_of_birth),
        ).fetchall():
            if exclude_enquiry_id and str(row["id"]) == exclude_enquiry_id:
                continue
            add("enquiry", row, "name_and_dob")
    return matches


def _duplicate_error(matches: list[dict]) -> AppError:
    first = matches[0]
    return AppError(
        409,
        "DUPLICATE_APPLICANT",
        f"Possible duplicate: {first['no']} ({first['name']}) matches on {first['reason'].replace('_', ' + ')}. "
        "Open that record or merge after you check.",
        fields={
            "match": first["no"],
            "reason": first["reason"],
            "matches": "; ".join(f"{m['no']} ({m['reason']})" for m in matches[:5]),
        },
    )


# ---------- rows and serializers ----------


def _enquiry_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "enquiry_no": row["enquiry_no"],
        "full_name": row["full_name"],
        "mobile": row["mobile"],
        "email": str(row["email"]) if row["email"] else None,
        "date_of_birth": _iso(row["date_of_birth"]),
        "programme_id": str(row["programme_id"]),
        "intake_id": str(row["intake_id"]) if row["intake_id"] else None,
        "source": row["source"],
        "notes": row["notes"],
        "status": row["status"],
        "converted_application_id": str(row["converted_application_id"]) if row["converted_application_id"] else None,
        "version": row["version"],
        "created_at": _iso(row["created_at"]),
    }


def _application_out(row) -> dict:
    out = {
        "id": str(row["id"]),
        "application_no": row["application_no"],
        "enquiry_id": str(row["enquiry_id"]) if row["enquiry_id"] else None,
        "applicant_name": row["applicant_name"],
        "mobile": row["mobile"],
        "email": str(row["email"]) if row["email"] else None,
        "date_of_birth": _iso(row["date_of_birth"]),
        "programme_id": str(row["programme_id"]),
        "intake_id": str(row["intake_id"]),
        "guardian_name": row["guardian_name"],
        "guardian_mobile": row["guardian_mobile"],
        "guardian_email": str(row["guardian_email"]) if row["guardian_email"] else None,
        "previous_school": row["previous_school"],
        "board_or_university": row["board_or_university"],
        "marks_percentage": float(row["marks_percentage"]) if row["marks_percentage"] is not None else None,
        "status": row["status"],
        "status_label": STATUS_LABELS.get(row["status"], row["status"]),
        "version": row["version"],
        "created_at": _iso(row["created_at"]),
        "recommended_at": _iso(row["recommended_at"]),
        "approved_at": _iso(row["approved_at"]),
        "accepted_at": _iso(row["accepted_at"]),
        "enrolled_at": _iso(row["enrolled_at"]),
        "merged_into_id": str(row["merged_into_id"]) if row["merged_into_id"] else None,
    }
    if row.get("programme_code") is not None:
        out["programme_code"] = row["programme_code"]
    if row.get("programme_name") is not None:
        out["programme_name"] = row["programme_name"]
    if row.get("intake_name") is not None:
        out["intake_name"] = row["intake_name"]
    return out


def _seats(conn, intake_id: str) -> dict:
    intake = _one(conn, "SELECT capacity FROM intake WHERE id = %s", (intake_id,))
    capacity = int(intake["capacity"]) if intake else 0
    enrolled = conn.execute(
        "SELECT count(*) AS n FROM student WHERE intake_id = %s AND status = 'enrolled'", (intake_id,)
    ).fetchone()["n"]
    holds = conn.execute(
        "SELECT count(*) AS n FROM seat_hold WHERE intake_id = %s AND status = 'active' AND expires_at > now()",
        (intake_id,),
    ).fetchone()["n"]
    return {
        "capacity": capacity,
        "enrolled": int(enrolled),
        "holds": int(holds),
        "free": capacity - int(enrolled) - int(holds),
    }


def _fee_plan_out(conn, application_id: str) -> dict | None:
    plan = _one(conn, "SELECT * FROM fee_plan WHERE application_id = %s", (application_id,))
    if plan is None:
        return None
    instalments = conn.execute(
        "SELECT * FROM fee_plan_instalment WHERE fee_plan_id = %s ORDER BY sequence", (plan["id"],)
    ).fetchall()
    return {
        "id": str(plan["id"]),
        "application_id": str(plan["application_id"]),
        "student_id": str(plan["student_id"]) if plan["student_id"] else None,
        "fee_structure_id": str(plan["fee_structure_id"]),
        "name": plan["name"],
        "currency": plan["currency"],
        "total_paise": int(plan["total_paise"]),
        "fee_heads": plan.get("fee_heads") or [],
        "gross_paise": sum(int(h.get("amount_paise", 0)) for h in (plan.get("fee_heads") or []))
        or int(plan["total_paise"]) + int(plan.get("scholarship_paise") or 0),
        "scholarship_paise": int(plan.get("scholarship_paise") or 0),
        "status": plan["status"],
        "instalments": [
            {
                "id": str(i["id"]),
                "sequence": i["sequence"],
                "label": i["label"],
                "amount_paise": int(i["amount_paise"]),
                "due_on": _iso(i["due_on"]),
                "paid_paise": int(i["paid_paise"]),
                "waived_paise": int(i.get("waived_paise") or 0),
                "status": i["status"],
                "payment_reference": i["payment_reference"],
                "paid_at": _iso(i["paid_at"]),
            }
            for i in instalments
        ],
    }


def _student_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "student_no": row["student_no"],
        "full_name": row["full_name"],
        "date_of_birth": _iso(row["date_of_birth"]),
        "programme_id": str(row["programme_id"]),
        "intake_id": str(row["intake_id"]),
        "section_id": str(row["section_id"]) if row["section_id"] else None,
        "status": row["status"],
        "admitted_on": _iso(row["admitted_on"]),
        "application_id": str(row["application_id"]),
    }


def _application_detail(conn, row) -> dict:
    app = _application_out(row)
    eligibility = evaluate_eligibility(conn, row)
    offer = _one(conn, "SELECT * FROM offer WHERE application_id = %s", (row["id"],))
    hold = _one(
        conn,
        "SELECT * FROM seat_hold WHERE application_id = %s ORDER BY created_at DESC LIMIT 1",
        (row["id"],),
    )
    student = _one(conn, "SELECT * FROM student WHERE application_id = %s", (row["id"],))
    seats = _seats(conn, row["intake_id"])
    waitlist = None
    if seats["free"] <= 0 and row["status"] in ("submitted", "recommended"):
        waitlist = {
            "suggested": True,
            "message": f"No free seats in this intake ({seats['capacity']} seats, "
            f"{seats['enrolled']} enrolled, {seats['holds']} held). Use the waiting list.",
        }
    return {
        "item": app,
        "documents": [_doc_out(d) for d in _docs(conn, row["id"])],
        "eligibility": eligibility,
        "offer": (
            {
                "id": str(offer["id"]),
                "status": offer["status"],
                "offered_at": _iso(offer["offered_at"]),
                "expires_at": _iso(offer["expires_at"]),
                "accepted_at": _iso(offer["accepted_at"]),
            }
            if offer
            else None
        ),
        "seat_hold": (
            {
                "id": str(hold["id"]),
                "status": hold["status"],
                "expires_at": _iso(hold["expires_at"]),
                "released_at": _iso(hold["released_at"]),
                "release_reason": hold["release_reason"],
            }
            if hold
            else None
        ),
        "fee_plan": _fee_plan_out(conn, row["id"]),
        "student": _student_out(student) if student else None,
        "seats": seats,
        "waiting_list": waitlist,
        "offer_reply_days": settings.offer_reply_days,
    }


def _get_application(conn, application_id: str, *, for_update=False) -> dict:
    sql = "SELECT * FROM application WHERE id = %s" + (" FOR UPDATE" if for_update else "")
    row = _one(conn, sql, (application_id,))
    if row is None:
        raise AppError(404, "NOT_FOUND", "Application not found.")
    return row


def _audit(conn, user: CurrentUser | None, request: Request, action: str, entity_type: str, entity_id, summary: str, data: dict | None = None, *, org_id: str | None = None, actor_role: str | None = None) -> None:
    write_audit(
        conn,
        organization_id=org_id or user.organization_id,
        actor_user_id=user.user_id if user else None,
        actor_role=actor_role or (user.role_code if user else None),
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


def create_enquiry(conn, *, organization_id: str, actor_id: str | None, data: dict, source: str, request: Request, provider_label: str | None = None) -> dict:
    """Make one enquiry. The public form and the staff screen both use this."""
    number = _next_no(conn, organization_id, "enquiry", "enquiry_no", "ENQ")
    row = conn.execute(
        """
        INSERT INTO enquiry
            (organization_id, enquiry_no, full_name, mobile, email, date_of_birth,
             programme_id, intake_id, source, notes, created_by, updated_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            organization_id,
            number,
            data["full_name"],
            data["mobile"],
            data.get("email"),
            data.get("date_of_birth"),
            data["programme_id"],
            data.get("intake_id"),
            source,
            data.get("notes"),
            actor_id,
            actor_id,
        ),
    ).fetchone()
    write_audit(
        conn,
        organization_id=organization_id,
        actor_user_id=actor_id,
        actor_role=provider_label,
        action="admissions.enquiry.created",
        entity_type="enquiry",
        entity_id=row["id"],
        summary=f"Enquiry {number} from {data['full_name']}",
        data={"source": source},
        request_id=_request_id(request),
        ip=_ip(request),
    )
    return row


# ---------- board, seats and duplicates ----------


@router.get("/board")
def board(user: CurrentUser = Depends(require_permission("admissions.read"))) -> dict:
    """Board CI-S9: pipeline counts and free seats per intake."""
    with app_connection(user.organization_id) as conn:
        counts = {
            row["status"]: int(row["n"])
            for row in conn.execute("SELECT status, count(*) AS n FROM application GROUP BY status").fetchall()
        }
        open_enquiries = conn.execute("SELECT count(*) AS n FROM enquiry WHERE status = 'open'").fetchone()["n"]
        intakes = conn.execute(
            "SELECT i.id, i.name AS intake_name, i.academic_year, i.capacity, p.code AS programme_code, p.name AS programme_name "
            "FROM intake i JOIN programme p ON p.id = i.programme_id WHERE i.is_active ORDER BY p.code, i.name"
        ).fetchall()
        seats = [
            {
                "intake_id": str(i["id"]),
                "intake_name": i["intake_name"],
                "academic_year": i["academic_year"],
                "programme_code": i["programme_code"],
                "programme_name": i["programme_name"],
                **_seats(conn, i["id"]),
            }
            for i in intakes
        ]
    stages = [{"key": key, "label": label, "count": counts.get(key, 0)} for key, label in STAGES]
    return {
        "stages": stages,
        "enquiries_open": int(open_enquiries),
        "rejected": counts.get("rejected", 0) + counts.get("offer_expired", 0),
        "intakes": seats,
        "offer_reply_days": settings.offer_reply_days,
    }


@router.get("/seats")
def seats(request: Request, user: CurrentUser = Depends(require_permission("admissions.read"))) -> dict:
    page_params(request, {"intake_id"})
    intake_id = request.query_params.get("intake_id")
    if not intake_id:
        raise AppError(422, "VALIDATION_ERROR", "Add the intake.", fields={"intake_id": "This field is required."})
    intake_uuid = _uuid_path(intake_id, "Intake")
    with app_connection(user.organization_id) as conn:
        if _one(conn, "SELECT 1 FROM intake WHERE id = %s", (intake_uuid,)) is None:
            raise AppError(404, "NOT_FOUND", "Intake not found.")
        return {"intake_id": intake_uuid, "seats": _seats(conn, intake_uuid)}


@router.get("/duplicates")
def duplicates(request: Request, user: CurrentUser = Depends(require_permission("admissions.read"))) -> dict:
    page_params(request, {"mobile", "full_name", "date_of_birth"})
    qp = request.query_params
    mobile = normalize_mobile(qp.get("mobile")) or None
    full_name = (qp.get("full_name") or "").strip() or None
    dob = (qp.get("date_of_birth") or "").strip() or None
    if not mobile and not (full_name and dob):
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "Send a mobile number, or a full name with the date of birth.",
            fields={"mobile": "send mobile, or full_name with date_of_birth"},
        )
    if dob:
        try:
            date.fromisoformat(dob)
        except ValueError as exc:
            raise AppError(422, "VALIDATION_ERROR", "Use a date like 2008-04-12.", fields={"date_of_birth": "bad date"}) from exc
    with app_connection(user.organization_id) as conn:
        matches = find_duplicates(conn, mobile=mobile, full_name=full_name, date_of_birth=dob)
    return {"matches": matches}


# ---------- enquiries ----------


@router.get("/enquiries")
def list_enquiries(request: Request, user: CurrentUser = Depends(require_permission("admissions.read"))) -> dict:
    page_size, cursor = page_params(request, {"status", "q"})
    qp = request.query_params
    where, args = ["1=1"], []
    status = qp.get("status")
    if status:
        if status not in ("open", "converted", "closed"):
            raise AppError(400, "INVALID_FILTER", "status must be open, converted or closed.", fields={"status": "bad value"})
        where.append("e.status = %s")
        args.append(status)
    q = (qp.get("q") or "").strip()
    if q:
        pattern = f"%{q}%"
        where.append("(e.full_name ILIKE %s OR e.enquiry_no ILIKE %s OR e.mobile ILIKE %s)")
        args.extend([pattern, pattern, pattern])
    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append("(e.enquiry_no > %s OR (e.enquiry_no = %s AND e.id > %s::uuid))")
        args.extend([str(key), str(key), last_id])
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(
            f"""
            SELECT e.*, p.code AS programme_code, p.name AS programme_name, i.name AS intake_name
            FROM enquiry e
            JOIN programme p ON p.id = e.programme_id
            LEFT JOIN intake i ON i.id = e.intake_id
            WHERE {' AND '.join(where)}
            ORDER BY e.enquiry_no, e.id LIMIT %s
            """,
            (*args, page_size + 1),
        ).fetchall()
    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = encode_cursor(rows[-1]["enquiry_no"], str(rows[-1]["id"])) if more and rows else None
    items = []
    for row in rows:
        item = _enquiry_out(row)
        item["programme_code"] = row["programme_code"]
        item["programme_name"] = row["programme_name"]
        item["intake_name"] = row["intake_name"]
        items.append(item)
    return {"items": items, "next_cursor": next_cursor}


@router.post("/enquiries", status_code=201)
def create_staff_enquiry(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    confirm = bool(payload.get("confirm_duplicate")) if isinstance(payload, dict) else False
    with app_connection(user.organization_id) as conn:
        data = _clean_enquiry(payload, conn)
        source = str(payload.get("source") or "walk_in").strip()
        if source not in ("walk_in", "phone", "camp"):
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"source": "Choose walk_in, phone or camp."})
        matches = find_duplicates(
            conn,
            mobile=data["mobile"],
            full_name=data["full_name"],
            date_of_birth=data["date_of_birth"].isoformat() if data["date_of_birth"] else None,
        )
        if matches and not confirm:
            raise _duplicate_error(matches)
        row = create_enquiry(
            conn,
            organization_id=user.organization_id,
            actor_id=user.user_id,
            data=data,
            source=source,
            request=request,
            provider_label=user.role_code,
        )
        programme = _one(conn, "SELECT name FROM programme WHERE id = %s", (data["programme_id"],))
    item = _enquiry_out(row)
    item["programme_name"] = programme["name"]
    return {"item": item, "duplicates": matches}


@router.post("/enquiries/{enquiry_id}/convert", status_code=201)
def convert_enquiry(
    enquiry_id: str,
    request: Request,
    payload: dict | None = Body(default=None),
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    """Turn an enquiry into an application and build its document checklist."""
    target = _uuid_path(enquiry_id, "Enquiry")
    body = payload if isinstance(payload, dict) else {}
    confirm = bool(body.get("confirm_duplicate"))
    with app_connection(user.organization_id) as conn:
        enquiry = _one(conn, "SELECT * FROM enquiry WHERE id = %s FOR UPDATE", (target,))
        if enquiry is None:
            raise AppError(404, "NOT_FOUND", "Enquiry not found.")
        if enquiry["status"] != "open":
            raise AppError(409, "INVALID_STATE", "This enquiry is already converted or closed.")
        merged = {
            "applicant_name": body.get("applicant_name", enquiry["full_name"]),
            "mobile": body.get("mobile", enquiry["mobile"]),
            "email": body.get("email", str(enquiry["email"]) if enquiry["email"] else None),
            "date_of_birth": body.get("date_of_birth", _iso(enquiry["date_of_birth"])),
            "programme_id": body.get("programme_id", str(enquiry["programme_id"])),
            "intake_id": body.get("intake_id", str(enquiry["intake_id"]) if enquiry["intake_id"] else None),
            "guardian_name": body.get("guardian_name"),
            "guardian_mobile": body.get("guardian_mobile"),
            "guardian_email": body.get("guardian_email"),
            "previous_school": body.get("previous_school"),
            "board_or_university": body.get("board_or_university"),
            "marks_percentage": body.get("marks_percentage"),
        }
        clean = _clean_application(merged, conn)
        matches = find_duplicates(
            conn,
            mobile=clean["mobile"],
            full_name=clean["applicant_name"],
            date_of_birth=clean["date_of_birth"].isoformat(),
            exclude_enquiry_id=target,
        )
        if matches and not confirm:
            raise _duplicate_error(matches)
        row = _insert_application(conn, user, clean, enquiry_id=target, status="submitted")
        _create_checklist(conn, user.user_id, user.organization_id, str(row["id"]), str(row["programme_id"]))
        conn.execute(
            "UPDATE enquiry SET status = 'converted', converted_application_id = %s, version = version + 1 WHERE id = %s",
            (row["id"], target),
        )
        _audit(
            conn, user, request, "admissions.application.created", "application", row["id"],
            f"Created application {row['application_no']} from enquiry {enquiry['enquiry_no']}",
            {"enquiry_id": target},
        )
        detail = _application_detail(conn, row)
    return detail


def _insert_application(conn, user: CurrentUser, clean: dict, *, enquiry_id: str | None = None, status: str = "submitted") -> dict:
    number = _next_no(conn, user.organization_id, "application", "application_no", "APP")
    return conn.execute(
        """
        INSERT INTO application
            (organization_id, application_no, enquiry_id, applicant_name, mobile, email,
             date_of_birth, programme_id, intake_id, guardian_name, guardian_mobile,
             guardian_email, previous_school, board_or_university, marks_percentage,
             status, created_by, updated_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            user.organization_id,
            number,
            enquiry_id,
            clean["applicant_name"],
            clean["mobile"],
            clean.get("email"),
            clean["date_of_birth"],
            clean["programme_id"],
            clean["intake_id"],
            clean.get("guardian_name"),
            clean.get("guardian_mobile"),
            clean.get("guardian_email"),
            clean.get("previous_school"),
            clean.get("board_or_university"),
            clean.get("marks_percentage"),
            status,
            user.user_id,
            user.user_id,
        ),
    ).fetchone()


# ---------- eligibility rules ----------


def _clean_rule(payload: dict, conn, *, partial=False, current_type: str | None = None) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    allowed = {"programme_id", "code", "label", "rule_type", "value", "source", "effective_date", "is_active"}
    errors: dict[str, str] = {k: "Unknown field." for k in payload if k not in allowed}
    clean: dict[str, Any] = {}
    if not partial:
        programme_id, _ = _ref_fields(payload, conn, errors, intake_required=False)
        clean["programme_id"] = programme_id
        code = _required_text(payload, "code", errors, min_len=2, max_len=40)
        if code is not None:
            code = code.lower()
            if not re.match(r"^[a-z0-9_]+$", code):
                errors["code"] = "Use small letters, numbers and underscores."
            else:
                clean["code"] = code
        rule_type = str(payload.get("rule_type") or "").strip()
        if rule_type not in RULE_TYPES:
            errors["rule_type"] = "Choose one of: " + ", ".join(RULE_TYPES) + "."
        clean["rule_type"] = rule_type
    else:
        if "programme_id" in payload or "code" in payload or "rule_type" in payload:
            errors["rule_type"] = "Programme, code and rule type stay the same. Make a new rule instead."
    if "label" in payload or not partial:
        clean["label"] = _required_text(payload, "label", errors, min_len=2, max_len=100)
    if "source" in payload or not partial:
        clean["source"] = _required_text(payload, "source", errors, min_len=3, max_len=200)
    if "effective_date" in payload or not partial:
        clean["effective_date"] = _date_field(payload, "effective_date", errors)
    if "value" in payload or not partial:
        raw = payload.get("value")
        rule_type = clean.get("rule_type") or current_type
        if rule_type in ("min_age_years", "guardian_under_age"):
            if isinstance(raw, bool) or raw is None:
                errors["value"] = "Use a whole number of years, for example 16."
            else:
                try:
                    years = int(raw)
                except (TypeError, ValueError):
                    errors["value"] = "Use a whole number of years, for example 16."
                else:
                    if years < 1 or years > 30:
                        errors["value"] = "Use 1 to 30 years."
                    else:
                        clean["value"] = years
        elif rule_type == "min_percentage":
            if isinstance(raw, bool) or raw is None:
                errors["value"] = "Use a number between 0 and 100."
            else:
                try:
                    pct = Decimal(str(raw))
                except Exception:  # noqa: BLE001
                    errors["value"] = "Use a number between 0 and 100."
                else:
                    if pct < 0 or pct > 100:
                        errors["value"] = "Use a number between 0 and 100."
                    else:
                        clean["value"] = float(pct)
        elif rule_type == "required_documents":
            kinds = raw.get("kinds") if isinstance(raw, dict) else raw
            if not isinstance(kinds, list) or not kinds:
                errors["value"] = "Send a list of document kinds, for example {\"kinds\": [\"photo\", \"marksheet_12\"]}."
            else:
                bad = [str(k) for k in kinds if k not in DOC_KINDS]
                if bad:
                    errors["value"] = "Unknown document kind: " + ", ".join(bad) + ". Use: " + ", ".join(DOC_KINDS) + "."
                else:
                    unique = list(dict.fromkeys(str(k) for k in kinds))
                    clean["value"] = {"kinds": unique}
    if "is_active" in payload:
        if not isinstance(payload["is_active"], bool):
            errors["is_active"] = "Send true or false."
        else:
            clean["is_active"] = payload["is_active"]
    elif not partial:
        clean["is_active"] = True
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    return clean


@router.get("/rules")
def list_rules(request: Request, user: CurrentUser = Depends(require_permission("admissions.read"))) -> dict:
    page_params(request, {"programme_id"})
    programme_id = request.query_params.get("programme_id")
    args: list[Any] = []
    sql = "SELECT * FROM eligibility_rule"
    if programme_id:
        programme_uuid = _uuid_path(programme_id, "Programme")
        sql += " WHERE programme_id = %s"
        args.append(programme_uuid)
    sql += " ORDER BY programme_id, rule_type, code"
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(sql, tuple(args)).fetchall()
        programmes = conn.execute("SELECT id, code, name FROM programme ORDER BY code").fetchall()
    return {
        "items": _rules_out(rows),
        "programmes": [{"id": str(p["id"]), "code": p["code"], "name": p["name"]} for p in programmes],
        "document_kinds": [{"value": k, "label": v} for k, v in DOC_KINDS.items()],
    }


@router.post("/rules", status_code=201)
def create_rule(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("admissions.rules")),
) -> dict:
    with app_connection(user.organization_id) as conn:
        clean = _clean_rule(payload, conn)
        try:
            row = conn.execute(
                """
                INSERT INTO eligibility_rule
                    (organization_id, programme_id, code, label, rule_type, value, source,
                     effective_date, approved_by, approved_at, is_active, created_by, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, now(), %s, %s, %s)
                RETURNING *
                """,
                (
                    user.organization_id,
                    clean["programme_id"],
                    clean["code"],
                    clean["label"],
                    clean["rule_type"],
                    json.dumps(clean["value"]),
                    clean["source"],
                    clean["effective_date"],
                    user.user_id,
                    clean["is_active"],
                    user.user_id,
                    user.user_id,
                ),
            ).fetchone()
        except psycopg.errors.UniqueViolation as exc:
            raise AppError(
                409, "DUPLICATE", "This programme already has a rule with this code.",
                fields={"code": "already used"},
            ) from exc
        _audit(
            conn, user, request, "admissions.rule.created", "eligibility_rule", row["id"],
            f"Added eligibility rule {row['label']} ({row['source']}, from {_iso(row['effective_date'])})",
            {"code": str(row["code"]), "rule_type": row["rule_type"], "value": row["value"]},
        )
    return {"item": _rules_out([row])[0]}


@router.patch("/rules/{rule_id}")
def update_rule(
    rule_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("admissions.rules")),
) -> dict:
    from .versioning import check_version, parse_if_match

    target = _uuid_path(rule_id, "Rule")
    if not isinstance(payload, dict) or not payload:
        raise AppError(422, "VALIDATION_ERROR", "Send at least one field to change.", fields={"body": "send the fields to change"})
    expected = parse_if_match(request)
    with app_connection(user.organization_id) as conn:
        row = _one(conn, "SELECT * FROM eligibility_rule WHERE id = %s FOR UPDATE", (target,))
        if row is None:
            raise AppError(404, "NOT_FOUND", "Rule not found.")
        check_version(expected, row["version"], entity="Eligibility rule")
        clean = _clean_rule(payload, conn, partial=True, current_type=row["rule_type"])
        if not clean:
            return {"item": _rules_out([row])[0]}
        sets = []
        args: list[Any] = []
        for key, value in clean.items():
            sets.append(f"{key} = %s")
            args.append(json.dumps(value) if key == "value" else value)
        sets += ["version = version + 1", "approved_by = %s", "approved_at = now()", "updated_by = %s"]
        args += [user.user_id, user.user_id, target]
        new_row = conn.execute(
            f"""
            UPDATE eligibility_rule SET {', '.join(sets)}
            WHERE id = %s RETURNING *
            """,
            tuple(args),
        ).fetchone()
        _audit(
            conn, user, request, "admissions.rule.updated", "eligibility_rule", target,
            f"Changed eligibility rule {new_row['label']} ({new_row['source']}, from {_iso(new_row['effective_date'])})",
            {"before": _rules_out([row])[0], "after": _rules_out([new_row])[0]},
        )
    return {"item": _rules_out([new_row])[0]}


# ---------- applications: list, export, create, detail, edit ----------


@router.get("/applications")
def list_applications(request: Request, user: CurrentUser = Depends(require_permission("admissions.read"))) -> dict:
    page_size, cursor = page_params(request, {"status", "q", "programme_id", "intake_id"})
    qp = request.query_params
    where, args = ["1=1"], []
    status = qp.get("status")
    if status:
        if status not in STATUS_LABELS:
            raise AppError(400, "INVALID_FILTER", "Unknown status.", fields={"status": "unknown status"})
        where.append("a.status = %s")
        args.append(status)
    for fk in ("programme_id", "intake_id"):
        if qp.get(fk):
            where.append(f"a.{fk} = %s")
            args.append(_uuid_path(qp[fk], "Filter"))
    q = (qp.get("q") or "").strip()
    if q:
        pattern = f"%{q}%"
        where.append("(a.applicant_name ILIKE %s OR a.application_no ILIKE %s OR a.mobile ILIKE %s)")
        args.extend([pattern, pattern, pattern])
    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append("(a.application_no > %s OR (a.application_no = %s AND a.id > %s::uuid))")
        args.extend([str(key), str(key), last_id])
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(
            f"""
            SELECT a.*, p.code AS programme_code, p.name AS programme_name, i.name AS intake_name
            FROM application a
            JOIN programme p ON p.id = a.programme_id
            JOIN intake i ON i.id = a.intake_id
            WHERE {' AND '.join(where)}
            ORDER BY a.application_no, a.id LIMIT %s
            """,
            (*args, page_size + 1),
        ).fetchall()
    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = encode_cursor(rows[-1]["application_no"], str(rows[-1]["id"])) if more and rows else None
    return {"items": [_application_out(r) for r in rows], "next_cursor": next_cursor}


@router.get("/applications/export.csv")
def export_applications(request: Request, user: CurrentUser = Depends(require_permission("admissions.read"))) -> Response:
    page_params(request, {"status", "programme_id", "intake_id"})
    qp = request.query_params
    where, args = ["1=1"], []
    status = qp.get("status")
    if status:
        if status not in STATUS_LABELS:
            raise AppError(400, "INVALID_FILTER", "Unknown status.", fields={"status": "unknown status"})
        where.append("a.status = %s")
        args.append(status)
    for fk in ("programme_id", "intake_id"):
        if qp.get(fk):
            where.append(f"a.{fk} = %s")
            args.append(_uuid_path(qp[fk], "Filter"))
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(
            f"""
            SELECT a.*, p.code AS programme_code, i.name AS intake_name,
                   o.expires_at AS offer_expires_at, o.status AS offer_status
            FROM application a
            JOIN programme p ON p.id = a.programme_id
            JOIN intake i ON i.id = a.intake_id
            LEFT JOIN offer o ON o.application_id = a.id
            WHERE {' AND '.join(where)}
            ORDER BY a.application_no, a.id
            """,
            tuple(args),
        ).fetchall()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "application_no", "applicant_name", "mobile", "email", "date_of_birth",
        "programme_code", "intake_name", "status", "guardian_name", "guardian_mobile",
        "marks_percentage", "recommended_at", "approved_at", "offer_expires_at",
        "accepted_at", "enrolled_at", "created_at",
    ])
    for r in rows:
        writer.writerow([
            r["application_no"], r["applicant_name"], r["mobile"],
            str(r["email"]) if r["email"] else "", _iso(r["date_of_birth"]),
            r["programme_code"], r["intake_name"], r["status"],
            r["guardian_name"] or "", r["guardian_mobile"] or "",
            float(r["marks_percentage"]) if r["marks_percentage"] is not None else "",
            _iso(r["recommended_at"]) or "", _iso(r["approved_at"]) or "",
            _iso(r["offer_expires_at"]) or "", _iso(r["accepted_at"]) or "",
            _iso(r["enrolled_at"]) or "", _iso(r["created_at"]) or "",
        ])
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="applications.csv"'},
    )


def _minor_guardian_check(conn, app_row) -> None:
    intake = _one(conn, "SELECT starts_on FROM intake WHERE id = %s", (app_row["intake_id"],))
    ref_date = intake["starts_on"] if intake and intake["starts_on"] else date.today()
    age = age_on(app_row["date_of_birth"], ref_date)
    missing = _guardian_missing(app_row, age, _minor_age_from_rules(conn, app_row["programme_id"]))
    if missing:
        raise AppError(
            422,
            "GUARDIAN_REQUIRED",
            "The applicant is under 18. Add the guardian name and mobile.",
            fields=missing,
        )


@router.post("/applications", status_code=201)
def create_application(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    draft = bool(payload.get("draft")) if isinstance(payload, dict) else False
    confirm = bool(payload.get("confirm_duplicate")) if isinstance(payload, dict) else False
    with app_connection(user.organization_id) as conn:
        clean = _clean_application(payload, conn)
        matches = find_duplicates(
            conn,
            mobile=clean["mobile"],
            full_name=clean["applicant_name"],
            date_of_birth=clean["date_of_birth"].isoformat(),
        )
        if matches and not confirm:
            raise _duplicate_error(matches)
        status = "draft" if draft else "submitted"
        row = _insert_application(conn, user, clean, status=status)
        _create_checklist(conn, user.user_id, user.organization_id, str(row["id"]), str(row["programme_id"]))
        if not draft:
            _minor_guardian_check(conn, row)
        _audit(
            conn, user, request, "admissions.application.created", "application", row["id"],
            f"Created application {row['application_no']} for {row['applicant_name']}",
            {"status": status, "programme_id": str(row["programme_id"]), "intake_id": str(row["intake_id"])},
        )
        detail = _application_detail(conn, row)
    detail["duplicates"] = matches
    return detail


@router.get("/applications/{application_id}")
def get_application(application_id: str, user: CurrentUser = Depends(require_permission("admissions.read"))) -> dict:
    target = _uuid_path(application_id, "Application")
    with app_connection(user.organization_id) as conn:
        row = _one(
            conn,
            """
            SELECT a.*, p.code AS programme_code, p.name AS programme_name, i.name AS intake_name
            FROM application a
            JOIN programme p ON p.id = a.programme_id
            JOIN intake i ON i.id = a.intake_id
            WHERE a.id = %s
            """,
            (target,),
        )
        if row is None:
            raise AppError(404, "NOT_FOUND", "Application not found.")
        return _application_detail(conn, row)


@router.patch("/applications/{application_id}")
def update_application(
    application_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    from .versioning import check_version, parse_if_match

    target = _uuid_path(application_id, "Application")
    if not isinstance(payload, dict) or not payload:
        raise AppError(422, "VALIDATION_ERROR", "Send at least one field to change.", fields={"body": "send the fields to change"})
    expected = parse_if_match(request)
    with app_connection(user.organization_id) as conn:
        row = _get_application(conn, target, for_update=True)
        check_version(expected, row["version"], entity="Application")
        if row["status"] in ("enrolled", "rejected", "merged", "withdrawn"):
            raise AppError(409, "INVALID_STATE", f"An application that is {STATUS_LABELS[row['status']].lower()} cannot be edited.")
        clean = _clean_application(payload, conn, partial=True, existing=row)
        if not clean:
            return _application_detail(conn, row)
        sets = [f"{col} = %s" for col in clean] + ["version = version + 1", "updated_by = %s"]
        args = [*clean.values(), user.user_id, target]
        new_row = conn.execute(
            f"UPDATE application SET {', '.join(sets)} WHERE id = %s RETURNING *", tuple(args)
        ).fetchone()
        _audit(
            conn, user, request, "admissions.application.updated", "application", target,
            f"Changed application {new_row['application_no']}",
            {"fields": sorted(clean.keys())},
        )
        detail = _application_detail(conn, new_row)
    return detail


# ---------- workflow: submit, recommend, approve, waitlist, accept, enrol, reject, merge ----------


@router.post("/applications/{application_id}/submit")
def submit_application(
    application_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    target = _uuid_path(application_id, "Application")
    with app_connection(user.organization_id) as conn:
        row = _get_application(conn, target, for_update=True)
        if row["status"] != "draft":
            raise AppError(409, "INVALID_STATE", "Only a draft application can be submitted.")
        _minor_guardian_check(conn, row)
        new_row = conn.execute(
            "UPDATE application SET status = 'submitted', version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
            (user.user_id, target),
        ).fetchone()
        _audit(conn, user, request, "admissions.application.submitted", "application", target,
               f"Submitted application {new_row['application_no']}")
        return _application_detail(conn, new_row)


@router.post("/applications/{application_id}/recommend")
def recommend_application(
    application_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("application.recommend")),
) -> dict:
    """PRD AC2: recommend needs every checklist document verified."""
    target = _uuid_path(application_id, "Application")
    with app_connection(user.organization_id) as conn:
        row = _get_application(conn, target, for_update=True)
        if row["status"] != "submitted":
            raise AppError(409, "INVALID_STATE", "Only a submitted application can be recommended.")
        _minor_guardian_check(conn, row)
        missing = _document_missing_fields(conn, row)
        if missing:
            raise AppError(
                422,
                "DOCUMENT_MISSING",
                "Some documents are missing or not verified yet.",
                fields=missing,
            )
        eligibility = evaluate_eligibility(conn, row)
        failed = {
            r["code"]: r["detail"]
            for r in eligibility["rules"]
            if not r["passed"] and r["rule_type"] != "required_documents"
        }
        if failed:
            raise AppError(
                422,
                "NOT_ELIGIBLE",
                "The applicant does not meet the eligibility rules.",
                fields=failed,
            )
        new_row = conn.execute(
            """
            UPDATE application
            SET status = 'recommended', recommended_at = now(), recommended_by = %s,
                eligibility = %s::jsonb, version = version + 1, updated_by = %s
            WHERE id = %s RETURNING *
            """,
            (user.user_id, json.dumps(eligibility), user.user_id, target),
        ).fetchone()
        _audit(
            conn, user, request, "admissions.application.recommended", "application", target,
            f"Recommended application {new_row['application_no']}",
            {"age_years": eligibility["age_years"], "rules": len(eligibility["rules"])},
        )
        detail = _application_detail(conn, new_row)
    return detail


def scholarship_paise_for(fee_heads: list[dict], scholarship: dict | None) -> int:
    """Scholarship = percent of one fee head (PRD 6.4: 10% of tuition = 4,800)."""
    if not isinstance(scholarship, dict) or not fee_heads:
        return 0
    head_code = scholarship.get("head")
    try:
        percent = Decimal(str(scholarship.get("percent", 0)))
    except Exception:  # noqa: BLE001 - a bad setting means no scholarship
        return 0
    if percent <= 0 or percent > 100:
        return 0
    base = sum(int(h.get("amount_paise", 0)) for h in fee_heads if h.get("code") == head_code)
    if base <= 0:
        return 0
    return int((Decimal(base) * percent / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _create_fee_plan(conn, user: CurrentUser, application_id: str, fee_structure: dict) -> dict:
    instalments = fee_structure["instalments"] or []
    if not instalments:
        raise AppError(422, "NO_FEE_STRUCTURE", "The fee structure has no instalments. Fix it in Masters first.")
    total = sum(int(item["amount_paise"]) for item in instalments)
    fee_heads = fee_structure.get("fee_heads") or []
    scholarship = scholarship_paise_for(fee_heads, fee_structure.get("scholarship"))
    plan = conn.execute(
        """
        INSERT INTO fee_plan
            (organization_id, application_id, fee_structure_id, name, total_paise, fee_heads,
             scholarship_paise, created_by, updated_by)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)
        RETURNING *
        """,
        (
            user.organization_id,
            application_id,
            fee_structure["id"],
            fee_structure["name"],
            total,
            json.dumps(fee_heads),
            scholarship,
            user.user_id,
            user.user_id,
        ),
    ).fetchone()
    today = date.today()
    for sequence, item in enumerate(instalments, start=1):
        due_on = today + timedelta(days=int(item.get("due_after_days", 0)))
        conn.execute(
            """
            INSERT INTO fee_plan_instalment
                (organization_id, fee_plan_id, sequence, label, amount_paise, due_on, created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                user.organization_id,
                plan["id"],
                sequence,
                str(item.get("label") or f"Instalment {sequence}"),
                int(item["amount_paise"]),
                due_on,
                user.user_id,
                user.user_id,
            ),
        )
    return plan


@router.post("/applications/{application_id}/approve")
def approve_application(
    application_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("application.approve")),
) -> dict:
    """Registrar approval: offer + seat hold + fee plan in one transaction under a lock.

    PRD AC1: no free seat gives 409 NO_SEAT with a waiting list suggestion.
    """
    target = _uuid_path(application_id, "Application")
    now = datetime.now(timezone.utc)
    with app_connection(user.organization_id) as conn:
        row = _get_application(conn, target, for_update=True)
        if row["status"] not in ("recommended", "waiting_list"):
            raise AppError(409, "INVALID_STATE", "Recommend the application before you approve it.")
        _minor_guardian_check(conn, row)
        missing = _document_missing_fields(conn, row)
        if missing:
            raise AppError(422, "DOCUMENT_MISSING", "Some documents are missing or not verified yet.", fields=missing)
        eligibility = evaluate_eligibility(conn, row)
        failed = {
            r["code"]: r["detail"]
            for r in eligibility["rules"]
            if not r["passed"] and r["rule_type"] != "required_documents"
        }
        if failed:
            raise AppError(422, "NOT_ELIGIBLE", "The applicant does not meet the eligibility rules.", fields=failed)

        # Lock the intake row so two approvals cannot take the same last seat.
        intake = _one(conn, "SELECT * FROM intake WHERE id = %s FOR UPDATE", (row["intake_id"],))
        if intake is None:
            raise AppError(404, "NOT_FOUND", "Intake not found.")
        seats = _seats(conn, row["intake_id"])
        if seats["free"] <= 0:
            raise AppError(
                409,
                "NO_SEAT",
                f"No free seat in {intake['name']} ({seats['capacity']} seats, {seats['enrolled']} enrolled, "
                f"{seats['holds']} held). Put the applicant on the waiting list.",
                fields={
                    "free_seats": "0",
                    "waiting_list": "Suggested",
                    "capacity": str(seats["capacity"]),
                },
            )

        fee_structure = _one(
            conn,
            """
            SELECT * FROM fee_structure
            WHERE programme_id = %s AND is_active
              AND (intake_id = %s OR intake_id IS NULL)
            ORDER BY (intake_id IS NULL), name
            LIMIT 1
            """,
            (row["programme_id"], row["intake_id"]),
        )
        if fee_structure is None:
            raise AppError(
                422,
                "NO_FEE_STRUCTURE",
                "Add an active fee structure for this programme first.",
                fields={"intake_id": "no fee structure"},
            )

        expires_at = now + timedelta(days=settings.offer_reply_days)
        offer = conn.execute(
            """
            INSERT INTO offer
                (organization_id, application_id, programme_id, intake_id, offered_by, offered_at,
                 expires_at, created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                user.organization_id, target, row["programme_id"], row["intake_id"],
                user.user_id, now, expires_at, user.user_id, user.user_id,
            ),
        ).fetchone()
        conn.execute(
            """
            INSERT INTO seat_hold
                (organization_id, application_id, intake_id, offer_id, expires_at, created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (user.organization_id, target, row["intake_id"], offer["id"], expires_at, user.user_id, user.user_id),
        )
        plan = _create_fee_plan(conn, user, target, fee_structure)
        new_row = conn.execute(
            """
            UPDATE application
            SET status = 'offered', approved_at = %s, approved_by = %s,
                eligibility = %s::jsonb, version = version + 1, updated_by = %s
            WHERE id = %s RETURNING *
            """,
            (now, user.user_id, json.dumps(eligibility), user.user_id, target),
        ).fetchone()
        _outbox(
            conn, user.organization_id, "offer_created", "application", target,
            {
                "application_id": target,
                "offer_id": str(offer["id"]),
                "intake_id": str(row["intake_id"]),
                "expires_at": expires_at.isoformat(),
                "fee_plan_id": str(plan["id"]),
                "total_paise": int(plan["total_paise"]),
            },
        )
        _audit(
            conn, user, request, "admissions.application.approved", "application", target,
            f"Approved {new_row['application_no']}: offer sent, seat held until {expires_at.date().isoformat()}, "
            f"fee plan {int(plan['total_paise']) // 100} rupees",
            {
                "offer_id": str(offer["id"]),
                "expires_at": expires_at.isoformat(),
                "fee_plan_total_paise": int(plan["total_paise"]),
                "free_seats_after": seats["free"] - 1,
            },
        )
        detail = _application_detail(conn, new_row)
    return detail


@router.post("/applications/{application_id}/waitlist")
def waitlist_application(
    application_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    target = _uuid_path(application_id, "Application")
    with app_connection(user.organization_id) as conn:
        row = _get_application(conn, target, for_update=True)
        if row["status"] not in ("submitted", "recommended"):
            raise AppError(409, "INVALID_STATE", "Only a submitted or recommended application can go to the waiting list.")
        new_row = conn.execute(
            "UPDATE application SET status = 'waiting_list', version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
            (user.user_id, target),
        ).fetchone()
        _audit(conn, user, request, "admissions.application.waitlisted", "application", target,
               f"Put {new_row['application_no']} on the waiting list")
        return _application_detail(conn, new_row)


def _late_payment_reference(payload: dict) -> str | None:
    raw = payload.get("payment_reference") if isinstance(payload, dict) else None
    if raw is None or str(raw).strip() == "":
        return None
    value = str(raw).strip()
    return value if 3 <= len(value) <= 60 else None


def _enroll(conn, user: CurrentUser, request: Request, app_row: dict, payment_reference: str) -> dict:
    """First instalment paid: make the student record and the outbox event (once)."""
    now = datetime.now(timezone.utc)
    plan = _one(conn, "SELECT * FROM fee_plan WHERE application_id = %s FOR UPDATE", (app_row["id"],))
    if plan is None:
        raise AppError(422, "NO_FEE_PLAN", "This application has no fee plan. Approve the application first.")
    first = _one(conn, "SELECT * FROM fee_plan_instalment WHERE fee_plan_id = %s AND sequence = 1 FOR UPDATE", (plan["id"],))
    if first is None:
        raise AppError(422, "NO_FEE_PLAN", "The fee plan has no first instalment.")
    if first["status"] != "paid":
        conn.execute(
            """
            UPDATE fee_plan_instalment
            SET paid_paise = amount_paise, status = 'paid', paid_at = %s, payment_reference = %s,
                version = version + 1, updated_by = %s
            WHERE id = %s
            """,
            (now, payment_reference, user.user_id, first["id"]),
        )
    intake = _one(conn, "SELECT starts_on FROM intake WHERE id = %s", (app_row["intake_id"],))
    year = intake["starts_on"].year if intake and intake["starts_on"] else date.today().year
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{user.organization_id}:student_no",))
    count = conn.execute(
        "SELECT count(*) AS n FROM student WHERE organization_id = %s", (user.organization_id,)
    ).fetchone()["n"]
    student_no = f"STU-{year % 100:02d}-{count + 1:04d}"
    existing = _one(conn, "SELECT * FROM student WHERE application_id = %s", (app_row["id"],))
    if existing is None:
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
                user.organization_id, student_no, app_row["id"], app_row["applicant_name"],
                app_row["date_of_birth"], app_row["email"], app_row["mobile"],
                app_row["guardian_name"], app_row["guardian_mobile"], app_row["guardian_email"],
                app_row["programme_id"], app_row["intake_id"], date.today(), user.user_id, user.user_id,
            ),
        ).fetchone()
    else:
        student = existing
    conn.execute("UPDATE fee_plan SET student_id = %s, version = version + 1, updated_by = %s WHERE id = %s",
                 (student["id"], user.user_id, plan["id"]))
    conn.execute(
        "UPDATE seat_hold SET status = 'converted', released_at = %s, release_reason = 'Student enrolled', "
        "version = version + 1 WHERE application_id = %s AND status = 'active'",
        (now, app_row["id"]),
    )
    new_row = conn.execute(
        "UPDATE application SET status = 'enrolled', enrolled_at = %s, version = version + 1, updated_by = %s "
        "WHERE id = %s RETURNING *",
        (now, user.user_id, app_row["id"]),
    ).fetchone()
    _outbox(
        conn, user.organization_id, "student_enrolled", "student", str(student["id"]),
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
        conn, user, request, "admissions.application.enrolled", "application", app_row["id"],
        f"Enrolled {app_row['application_no']} as {student['student_no']} after the first instalment",
        {"student_id": str(student["id"]), "student_no": student["student_no"], "payment_reference": payment_reference},
    )
    return new_row


@router.post("/applications/{application_id}/accept")
def accept_offer(
    application_id: str,
    request: Request,
    payload: dict | None = Body(default=None),
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    """Record acceptance. With the first instalment paid, the applicant becomes a student."""
    target = _uuid_path(application_id, "Application")
    body = payload if isinstance(payload, dict) else {}
    paid = bool(body.get("first_instalment_paid"))
    reference = _late_payment_reference(body)
    if paid and reference is None:
        raise AppError(
            422, "VALIDATION_ERROR", "Add the payment reference.",
            fields={"payment_reference": "Use 3 to 60 characters."},
        )
    now = datetime.now(timezone.utc)
    with app_connection(user.organization_id) as conn:
        row = _get_application(conn, target, for_update=True)
        if row["status"] != "offered":
            raise AppError(409, "INVALID_STATE", "Accept needs an active offer.")
        offer = _one(conn, "SELECT * FROM offer WHERE application_id = %s FOR UPDATE", (target,))
        if offer is None or offer["status"] != "active":
            raise AppError(409, "INVALID_STATE", "There is no active offer for this application.")
        if offer["expires_at"] <= now:
            raise AppError(409, "OFFER_EXPIRED", "The offer reply time has ended. Release the seat and try again.")
        conn.execute(
            "UPDATE offer SET status = 'accepted', accepted_at = %s, version = version + 1 WHERE id = %s",
            (now, offer["id"]),
        )
        conn.execute(
            "UPDATE application SET accepted_at = %s, version = version + 1, updated_by = %s WHERE id = %s",
            (now, user.user_id, target),
        )
        _audit(conn, user, request, "admissions.application.accepted", "application", target,
               f"Recorded acceptance for {row['application_no']}")
        if paid:
            new_row = _enroll(conn, user, request, row, reference or "")
        else:
            new_row = conn.execute(
                "UPDATE application SET status = 'accepted', version = version + 1 WHERE id = %s RETURNING *",
                (target,),
            ).fetchone()
        detail = _application_detail(conn, new_row)
    return detail


@router.post("/applications/{application_id}/enrol")
def enrol_application(
    application_id: str,
    request: Request,
    payload: dict | None = Body(default=None),
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    """After acceptance: first instalment paid makes the student record and the event."""
    target = _uuid_path(application_id, "Application")
    body = payload if isinstance(payload, dict) else {}
    reference = _late_payment_reference(body)
    if reference is None:
        raise AppError(
            422, "VALIDATION_ERROR", "Add the payment reference of the first instalment.",
            fields={"payment_reference": "Use 3 to 60 characters."},
        )
    with app_connection(user.organization_id) as conn:
        row = _get_application(conn, target, for_update=True)
        if row["status"] not in ("accepted", "offered"):
            raise AppError(409, "INVALID_STATE", "The applicant must accept the offer first.")
        if row["status"] == "offered":
            raise AppError(409, "INVALID_STATE", "Record acceptance first, then add the first instalment.")
        paid = _one(
            conn,
            "SELECT i.* FROM fee_plan_instalment i JOIN fee_plan f ON f.id = i.fee_plan_id "
            "WHERE f.application_id = %s AND i.sequence = 1",
            (target,),
        )
        if paid is not None and paid["status"] == "paid":
            raise AppError(409, "INVALID_STATE", "This application is already enrolled.")
        new_row = _enroll(conn, user, request, row, reference)
        detail = _application_detail(conn, new_row)
    return detail


@router.post("/applications/{application_id}/reject")
def reject_application(
    application_id: str,
    request: Request,
    payload: dict | None = Body(default=None),
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    target = _uuid_path(application_id, "Application")
    body = payload if isinstance(payload, dict) else {}
    reason = str(body.get("reason") or "").strip()
    if len(reason) < 3 or len(reason) > 300:
        raise AppError(422, "VALIDATION_ERROR", "Add a reason of 3 to 300 characters.", fields={"reason": "Use 3 to 300 characters."})
    now = datetime.now(timezone.utc)
    with app_connection(user.organization_id) as conn:
        row = _get_application(conn, target, for_update=True)
        if row["status"] not in ("draft", "submitted", "recommended", "waiting_list", "offered", "accepted", "offer_expired"):
            raise AppError(409, "INVALID_STATE", "This application cannot be rejected now.")
        conn.execute(
            "UPDATE seat_hold SET status = 'released', released_at = %s, release_reason = %s, version = version + 1 "
            "WHERE application_id = %s AND status = 'active'",
            (now, f"Application rejected: {reason}"[:200], target),
        )
        conn.execute(
            "UPDATE offer SET status = 'withdrawn', version = version + 1 WHERE application_id = %s AND status = 'active'",
            (target,),
        )
        new_row = conn.execute(
            "UPDATE application SET status = 'rejected', version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
            (user.user_id, target),
        ).fetchone()
        _audit(conn, user, request, "admissions.application.rejected", "application", target,
               f"Rejected {new_row['application_no']}: {reason}", {"reason": reason})
        return _application_detail(conn, new_row)


@router.post("/applications/{application_id}/merge")
def merge_application(
    application_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("admissions.write")),
) -> dict:
    """Merge a duplicate into this application: documents move over, the duplicate is closed."""
    target = _uuid_path(application_id, "Application")
    body = payload if isinstance(payload, dict) else {}
    source_raw = body.get("merge_from_id")
    if not source_raw:
        raise AppError(422, "VALIDATION_ERROR", "Add the duplicate application id.", fields={"merge_from_id": "This field is required."})
    source_id = _uuid_path(str(source_raw), "Duplicate application")
    if source_id == target:
        raise AppError(422, "VALIDATION_ERROR", "An application cannot be merged into itself.", fields={"merge_from_id": "same record"})
    now = datetime.now(timezone.utc)
    with app_connection(user.organization_id) as conn:
        keep = _get_application(conn, target, for_update=True)
        drop = _get_application(conn, source_id, for_update=True)
        if keep["status"] in ("merged", "enrolled"):
            raise AppError(409, "INVALID_STATE", "The main application cannot be merged or enrolled.")
        if drop["status"] == "enrolled":
            raise AppError(409, "INVALID_STATE", "An enrolled application cannot be merged away.")
        keep_docs = {d["kind"]: d for d in _docs(conn, target)}
        moved: list[str] = []
        for doc in _docs(conn, source_id):
            if not doc["storage_key"]:
                continue
            current = keep_docs.get(doc["kind"])
            if current is None:
                conn.execute(
                    """
                    INSERT INTO application_document
                        (organization_id, application_id, kind, label, status, file_name, mime_type,
                         size_bytes, storage_key, uploaded_at, uploaded_by, created_by, updated_by)
                    VALUES (%s, %s, %s, %s, 'uploaded', %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        user.organization_id, target, doc["kind"], doc["label"], doc["file_name"],
                        doc["mime_type"], doc["size_bytes"], doc["storage_key"], doc["uploaded_at"],
                        doc["uploaded_by"], user.user_id, user.user_id,
                    ),
                )
                moved.append(doc["kind"])
                continue
            if current["storage_key"]:
                continue
            new_key = storage.make_key(user.organization_id, target, str(current["id"]), doc["mime_type"])
            storage.copy_file(doc["storage_key"], new_key)
            conn.execute(
                """
                UPDATE application_document
                SET status = 'uploaded', file_name = %s, mime_type = %s, size_bytes = %s,
                    storage_key = %s, uploaded_at = %s, uploaded_by = %s,
                    version = version + 1, updated_by = %s
                WHERE id = %s
                """,
                (
                    doc["file_name"], doc["mime_type"], doc["size_bytes"], new_key,
                    doc["uploaded_at"], doc["uploaded_by"], user.user_id, current["id"],
                ),
            )
            moved.append(doc["kind"])
        conn.execute(
            "UPDATE enquiry SET converted_application_id = %s, version = version + 1 WHERE converted_application_id = %s",
            (target, source_id),
        )
        conn.execute(
            "UPDATE seat_hold SET status = 'released', released_at = %s, release_reason = 'Merged into another application', "
            "version = version + 1 WHERE application_id = %s AND status = 'active'",
            (now, source_id),
        )
        conn.execute(
            "UPDATE offer SET status = 'withdrawn', version = version + 1 WHERE application_id = %s AND status = 'active'",
            (source_id,),
        )
        conn.execute(
            "UPDATE application SET status = 'merged', merged_into_id = %s, version = version + 1, updated_by = %s WHERE id = %s",
            (target, user.user_id, source_id),
        )
        if keep["enquiry_id"] is None and drop["enquiry_id"] is not None:
            conn.execute(
                "UPDATE application SET enquiry_id = %s, version = version + 1 WHERE id = %s",
                (drop["enquiry_id"], target),
            )
        _audit(
            conn, user, request, "admissions.application.merged", "application", target,
            f"Merged duplicate {drop['application_no']} into {keep['application_no']}",
            {"merged_from": source_id, "documents_moved": moved},
        )
        return _application_detail(conn, _get_application(conn, target))


# ---------- documents ----------


def _get_document(conn, application_id: str, document_id: str, *, for_update=False) -> dict:
    sql = "SELECT * FROM application_document WHERE id = %s AND application_id = %s" + (" FOR UPDATE" if for_update else "")
    row = _one(conn, sql, (document_id, application_id))
    if row is None:
        raise AppError(404, "NOT_FOUND", "Document not found.")
    return row


def _document_app(conn, application_id: str) -> dict:
    return _get_application(conn, application_id)


@router.post("/applications/{application_id}/documents/{document_id}/file")
async def upload_document_file(
    application_id: str,
    document_id: str,
    request: Request,
    file: UploadFile = File(...),
    user: CurrentUser = Depends(require_permission("document.read")),
) -> dict:
    if not has_permission(user.role_code, "admissions.write"):
        audit_denied(user, request, "admissions.write")
        raise AppError(403, "FORBIDDEN", "Your role cannot upload documents.")
    app_uuid = _uuid_path(application_id, "Application")
    doc_uuid = _uuid_path(document_id, "Document")
    mime = (file.content_type or "").split(";")[0].strip().lower()
    if mime not in storage.ALLOWED_MIME:
        raise AppError(
            422, "VALIDATION_ERROR", "Use a JPG, PNG, WebP or PDF file.",
            fields={"file": "Use a JPG, PNG, WebP or PDF file."},
        )
    data = await file.read(settings.document_max_bytes + 1)
    if not data:
        raise AppError(422, "VALIDATION_ERROR", "The file is empty.", fields={"file": "The file is empty."})
    if len(data) > settings.document_max_bytes:
        limit_mb = settings.document_max_bytes // (1024 * 1024)
        raise AppError(422, "VALIDATION_ERROR", f"The file is too large. Use up to {limit_mb} MB.", fields={"file": "too large"})
    filename = (file.filename or "document").strip()[:120]
    with app_connection(user.organization_id) as conn:
        app_row = _document_app(conn, app_uuid)
        if app_row["status"] in ("enrolled", "rejected", "merged", "withdrawn"):
            raise AppError(409, "INVALID_STATE", "This application cannot take new documents now.")
        doc = _get_document(conn, app_uuid, doc_uuid, for_update=True)
        key = storage.make_key(user.organization_id, app_uuid, doc_uuid, mime)
        storage.save_bytes(key, data)
        new_doc = conn.execute(
            """
            UPDATE application_document
            SET status = 'uploaded', file_name = %s, mime_type = %s, size_bytes = %s, storage_key = %s,
                uploaded_at = now(), uploaded_by = %s, verified_at = NULL, verified_by = NULL,
                return_reason = NULL, version = version + 1, updated_by = %s
            WHERE id = %s RETURNING *
            """,
            (filename, mime, len(data), key, user.user_id, user.user_id, doc_uuid),
        ).fetchone()
        _audit(
            conn, user, request, "admissions.document.uploaded", "application_document", doc_uuid,
            f"Uploaded {doc['label']} for {app_row['application_no']}",
            {"application_id": app_uuid, "kind": doc["kind"], "size_bytes": len(data)},
        )
    return {"document": _doc_out(new_doc)}


@router.get("/applications/{application_id}/documents/{document_id}/file")
def get_document_file(
    application_id: str,
    document_id: str,
    user: CurrentUser = Depends(require_permission("document.read")),
) -> FileResponse:
    app_uuid = _uuid_path(application_id, "Application")
    doc_uuid = _uuid_path(document_id, "Document")
    with app_connection(user.organization_id) as conn:
        doc = _get_document(conn, app_uuid, doc_uuid)
    if not doc["storage_key"]:
        raise AppError(404, "NOT_FOUND", "No file is uploaded for this document yet.")
    try:
        path = storage.read_path(doc["storage_key"])
    except ValueError as exc:
        raise AppError(404, "NOT_FOUND", "File not found.") from exc
    if not path.is_file():
        raise AppError(404, "NOT_FOUND", "File not found.")
    return FileResponse(path, media_type=doc["mime_type"] or "application/octet-stream", filename=doc["file_name"] or "document")


@router.post("/applications/{application_id}/documents/{document_id}/verify")
def verify_document(
    application_id: str,
    document_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("document.verify")),
) -> dict:
    app_uuid = _uuid_path(application_id, "Application")
    doc_uuid = _uuid_path(document_id, "Document")
    with app_connection(user.organization_id) as conn:
        app_row = _document_app(conn, app_uuid)
        doc = _get_document(conn, app_uuid, doc_uuid, for_update=True)
        if doc["status"] == "verified":
            return {"document": _doc_out(doc)}
        if doc["status"] != "uploaded":
            raise AppError(409, "INVALID_STATE", "Upload the file first, then verify it.")
        new_doc = conn.execute(
            """
            UPDATE application_document
            SET status = 'verified', verified_at = now(), verified_by = %s, return_reason = NULL,
                version = version + 1, updated_by = %s
            WHERE id = %s RETURNING *
            """,
            (user.user_id, user.user_id, doc_uuid),
        ).fetchone()
        _audit(
            conn, user, request, "admissions.document.verified", "application_document", doc_uuid,
            f"Verified {doc['label']} for {app_row['application_no']}",
            {"application_id": app_uuid, "kind": doc["kind"]},
        )
    return {"document": _doc_out(new_doc)}


@router.post("/applications/{application_id}/documents/{document_id}/return")
def return_document(
    application_id: str,
    document_id: str,
    request: Request,
    payload: dict | None = Body(default=None),
    user: CurrentUser = Depends(require_permission("document.verify")),
) -> dict:
    app_uuid = _uuid_path(application_id, "Application")
    doc_uuid = _uuid_path(document_id, "Document")
    body = payload if isinstance(payload, dict) else {}
    reason = str(body.get("reason") or "").strip()
    if len(reason) < 3 or len(reason) > 300:
        raise AppError(422, "VALIDATION_ERROR", "Add a reason of 3 to 300 characters.", fields={"reason": "Use 3 to 300 characters."})
    with app_connection(user.organization_id) as conn:
        app_row = _document_app(conn, app_uuid)
        doc = _get_document(conn, app_uuid, doc_uuid, for_update=True)
        if doc["status"] not in ("uploaded", "verified"):
            raise AppError(409, "INVALID_STATE", "Only an uploaded or verified document can be returned.")
        new_doc = conn.execute(
            """
            UPDATE application_document
            SET status = 'returned', return_reason = %s, verified_at = NULL, verified_by = NULL,
                version = version + 1, updated_by = %s
            WHERE id = %s RETURNING *
            """,
            (reason, user.user_id, doc_uuid),
        ).fetchone()
        _audit(
            conn, user, request, "admissions.document.returned", "application_document", doc_uuid,
            f"Returned {doc['label']} for {app_row['application_no']}: {reason}",
            {"application_id": app_uuid, "kind": doc["kind"], "reason": reason},
        )
    return {"document": _doc_out(new_doc)}


@router.post("/applications/{application_id}/documents/{document_id}/suggest")
def suggest_document_fields(
    application_id: str,
    document_id: str,
    request: Request,
    payload: dict | None = Body(default=None),
    user: CurrentUser = Depends(require_permission("ai.use")),
) -> dict:
    """AI suggestion beside the document image. Suggestion only: the officer still checks it.

    P0 has no OCR, so the officer pastes the text shown on the document.
    If the AI fails, the response is 503 with a message to type the values by hand.
    """
    app_uuid = _uuid_path(application_id, "Application")
    doc_uuid = _uuid_path(document_id, "Document")
    body = payload if isinstance(payload, dict) else {}
    text = str(body.get("document_text") or "").strip()
    if len(text) < 5:
        raise AppError(
            422, "VALIDATION_ERROR", "Paste the text on the document.",
            fields={"document_text": "Paste the text on the document (at least 5 characters)."},
        )
    if len(text) > 50000:
        raise AppError(422, "VALIDATION_ERROR", "The text is too long.", fields={"document_text": "Cut it to 50,000 characters."})
    with app_connection(user.organization_id) as conn:
        doc = _get_document(conn, app_uuid, doc_uuid)
        if not doc["storage_key"]:
            raise AppError(422, "INVALID_STATE", "Upload the document file first.")
        file_name = doc["file_name"] or doc["label"]
    prompt, data, meta = gateway.run(
        "document_reader",
        {"document_text": text, "file_name": file_name},
        user=user,
        request_id=_request_id(request),
    )
    with app_connection(user.organization_id) as conn:
        new_doc = conn.execute(
            """
            UPDATE application_document
            SET ai_suggestion = %s::jsonb, ai_checked_at = now(), ai_prompt_version = %s,
                ai_confidence = %s, version = version + 1, updated_by = %s
            WHERE id = %s RETURNING *
            """,
            (json.dumps(data), prompt.version, data.get("confidence"), user.user_id, doc_uuid),
        ).fetchone()
        _audit(
            conn, user, request, "admissions.document.ai_suggested", "application_document", doc_uuid,
            f"AI suggestion saved for {doc['label']} (document status is unchanged)",
            {"application_id": app_uuid, "provider": meta["provider"], "model": meta["model"]},
        )
    return {
        "document": _doc_out(new_doc),
        "suggestion": data,
        "suggestion_only": True,
        "needs_officer_check": True,
        "fallback_manual": True,
        "prompt": {"name": prompt.name, "version": prompt.version},
        **meta,
    }
