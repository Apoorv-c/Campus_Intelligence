"""Public routes for the enquiry form CI-S10 (PRD 9.10). No login.

The form shows open programmes with free seats, then saves one enquiry.
A duplicate (same mobile, or same name and date of birth) gets 409 DUPLICATE_APPLICANT.
"""

from fastapi import APIRouter, Body, Request

from .admissions import (
    _clean_enquiry,
    _duplicate_error,
    _seats,
    create_enquiry,
    find_duplicates,
)
from .db import app_connection
from .errors import AppError

router = APIRouter(prefix="/public")


def _org_for(conn, org_slug: str) -> str:
    row = conn.execute("SELECT public_org_by_slug(%s::citext) AS id", (org_slug,)).fetchone()
    if row is None or row["id"] is None:
        raise AppError(404, "NOT_FOUND", "Unknown organization.")
    org_id = str(row["id"])
    conn.execute("SELECT set_config('app.organization_id', %s, true)", (org_id,))
    return org_id


@router.get("/{org_slug}/programmes")
def public_programmes(org_slug: str) -> dict:
    with app_connection() as conn:
        org_id = _org_for(conn, org_slug)
        org = conn.execute("SELECT name FROM organization WHERE id = %s", (org_id,)).fetchone()
        rows = conn.execute(
            """
            SELECT p.id AS programme_id, p.code, p.name, p.level,
                   i.id AS intake_id, i.name AS intake_name, i.academic_year, i.starts_on, i.ends_on, i.capacity
            FROM programme p
            JOIN intake i ON i.programme_id = p.id AND i.is_active
            WHERE p.is_active
            ORDER BY p.code, i.name
            """
        ).fetchall()
        out: dict[str, dict] = {}
        for row in rows:
            programme = out.setdefault(
                row["programme_id"].hex,
                {
                    "programme_id": str(row["programme_id"]),
                    "code": row["code"],
                    "name": row["name"],
                    "level": row["level"],
                    "intakes": [],
                },
            )
            fee = conn.execute(
                """
                SELECT name, total_paise, instalments FROM fee_structure
                WHERE programme_id = %s AND is_active AND (intake_id = %s OR intake_id IS NULL)
                ORDER BY (intake_id IS NULL), name LIMIT 1
                """,
                (row["programme_id"], row["intake_id"]),
            ).fetchone()
            programme["intakes"].append(
                {
                    "intake_id": str(row["intake_id"]),
                    "name": row["intake_name"],
                    "academic_year": row["academic_year"],
                    "starts_on": row["starts_on"].isoformat() if row["starts_on"] else None,
                    "ends_on": row["ends_on"].isoformat() if row["ends_on"] else None,
                    "seats": _seats(conn, str(row["intake_id"])),
                    "fee": (
                        {"name": fee["name"], "total_paise": int(fee["total_paise"]), "instalments": fee["instalments"]}
                        if fee
                        else None
                    ),
                }
            )
    return {"organization": {"name": org["name"]}, "programmes": list(out.values()), "currency": "INR"}


@router.post("/{org_slug}/enquiries", status_code=201)
def public_enquiry(org_slug: str, request: Request, payload: dict = Body(...)) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    with app_connection() as conn:
        org_id = _org_for(conn, org_slug)
        data = _clean_enquiry(payload, conn)
        matches = find_duplicates(
            conn,
            mobile=data["mobile"],
            full_name=data["full_name"],
            date_of_birth=data["date_of_birth"].isoformat() if data["date_of_birth"] else None,
        )
        if matches:
            raise _duplicate_error(matches)
        row = create_enquiry(
            conn,
            organization_id=org_id,
            actor_id=None,
            data=data,
            source="public_form",
            request=request,
            provider_label="applicant",
        )
        programme = conn.execute("SELECT name FROM programme WHERE id = %s", (data["programme_id"],)).fetchone()
    return {
        "enquiry_no": row["enquiry_no"],
        "message": "Thank you. The admissions office will call you on this number.",
        "programme": programme["name"],
    }
