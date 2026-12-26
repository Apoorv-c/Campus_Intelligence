"""User administration: list, invite, change role and end date (PRD 5.1, 9.8).

Rules kept here:
- Only a role with admin.users can invite or change users (System Administrator).
- An administrator cannot change their own role or deactivate their own account.
- An invited user gets a one-time link token. There is no mail sender in P0, so
  the token is shown once to the administrator. The database keeps only its hash.
"""

import re
import secrets
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

import psycopg
from fastapi import APIRouter, Body, Depends, Request

from .auth import CurrentUser, require_permission
from .db import app_connection, write_audit
from .errors import AppError
from .paging import decode_cursor, encode_cursor, page_params
from .permissions import ROLES
from .security import hash_password, hash_token
from .versioning import check_version, parse_if_match

router = APIRouter(prefix="/users")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
INVITE_DAYS = 7
USER_COLS = (
    "id, full_name, email, role_code, is_active, start_date, end_date, "
    "invite_token_hash, invite_expires_at, invite_accepted_at, last_login_at, "
    "version, created_at, updated_at"
)


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _parse_id(user_id: str) -> str:
    try:
        return str(UUID(user_id))
    except ValueError as exc:
        raise AppError(404, "NOT_FOUND", "User not found.") from exc


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _user_out(row) -> dict:
    invited = row["invite_token_hash"] is not None and row["invite_accepted_at"] is None
    return {
        "id": str(row["id"]),
        "full_name": row["full_name"],
        "email": str(row["email"]),
        "role": row["role_code"],
        "role_name": ROLES.get(row["role_code"], row["role_code"]),
        "is_active": row["is_active"],
        "start_date": _iso(row["start_date"]),
        "end_date": _iso(row["end_date"]),
        "invite_pending": invited,
        "invite_expires_at": _iso(row["invite_expires_at"]) if invited else None,
        "last_login_at": _iso(row["last_login_at"]),
        "version": row["version"],
    }


@router.get("")
def list_users(request: Request, user: CurrentUser = Depends(require_permission("admin.users"))) -> dict:
    page_size, cursor = page_params(request, {"q", "role", "status"})
    qp = request.query_params
    where, args = ["1=1"], []

    role = qp.get("role")
    if role:
        if role not in ROLES:
            raise AppError(400, "INVALID_FILTER", "Unknown role.", fields={"role": "unknown role"})
        where.append("role_code = %s")
        args.append(role)

    status = qp.get("status")
    if status:
        if status == "invited":
            where.append("invite_token_hash IS NOT NULL AND invite_accepted_at IS NULL")
        elif status == "active":
            where.append(
                "is_active AND NOT (invite_token_hash IS NOT NULL AND invite_accepted_at IS NULL)"
            )
        elif status == "inactive":
            where.append("NOT is_active")
        else:
            raise AppError(
                400, "INVALID_FILTER", "status must be active, inactive or invited.",
                fields={"status": "use active, inactive or invited"},
            )

    q = (qp.get("q") or "").strip()
    if q:
        where.append("(full_name ILIKE %s OR email::text ILIKE %s)")
        args.extend([f"%{q}%"] * 2)

    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append("(lower(full_name) > lower(%s) OR (lower(full_name) = lower(%s) AND id > %s::uuid))")
        args.extend([str(key), str(key), last_id])

    sql = (
        f"SELECT {USER_COLS} FROM app_user WHERE {' AND '.join(where)} "
        "ORDER BY lower(full_name), id LIMIT %s"
    )
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(sql, (*args, page_size + 1)).fetchall()

    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = (
        encode_cursor(str(rows[-1]["full_name"]), str(rows[-1]["id"])) if more and rows else None
    )
    return {"items": [_user_out(row) for row in rows], "next_cursor": next_cursor}


@router.get("/{user_id}")
def get_user(user_id: str, user: CurrentUser = Depends(require_permission("admin.users"))) -> dict:
    target = _parse_id(user_id)
    with app_connection(user.organization_id) as conn:
        row = conn.execute(f"SELECT {USER_COLS} FROM app_user WHERE id = %s", (target,)).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", "User not found.")
    return {"item": _user_out(row)}


@router.post("", status_code=201)
def invite_user(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("admin.users")),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    allowed = {"full_name", "email", "role", "start_date", "end_date"}
    errors: dict[str, str] = {k: "Unknown field." for k in payload if k not in allowed}

    full_name = str(payload.get("full_name") or "").strip()
    if len(full_name) < 2 or len(full_name) > 120:
        errors["full_name"] = "Use 2 to 120 characters."
    email = str(payload.get("email") or "").strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 254:
        errors["email"] = "Use an email like name@example.edu."
    role = str(payload.get("role") or "").strip()
    if role not in ROLES:
        errors["role"] = "Choose one of the 13 roles."
    elif role == "applicant":
        errors["role"] = "The public applicant role has no login. Do not invite it."
    start = _date_or_error("start_date", payload.get("start_date"), errors)
    end = _date_or_error("end_date", payload.get("end_date"), errors)
    if start and end and end < start:
        errors["end_date"] = "Must be on or after the start date."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    token = secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=INVITE_DAYS)
    try:
        with app_connection(user.organization_id) as conn:
            row = conn.execute(
                f"""
                INSERT INTO app_user
                    (organization_id, email, full_name, password_hash, role_code,
                     start_date, end_date, invite_token_hash, invite_expires_at,
                     created_by, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING {USER_COLS}
                """,
                (
                    user.organization_id,
                    email,
                    full_name,
                    hash_password(secrets.token_urlsafe(32)),
                    role,
                    start,
                    end,
                    hash_token(token),
                    expires,
                    user.user_id,
                    user.user_id,
                ),
            ).fetchone()
            write_audit(
                conn,
                organization_id=user.organization_id,
                actor_user_id=user.user_id,
                actor_role=user.role_code,
                action="users.invited",
                entity_type="user",
                entity_id=row["id"],
                summary=f"Invited {email} as {ROLES[role]}",
                data={"email": email, "role": role},
                request_id=_request_id(request),
                ip=_ip(request),
            )
    except psycopg.errors.UniqueViolation as exc:
        raise AppError(
            409, "EMAIL_EXISTS", "This email is already used by another account.",
            fields={"email": "already used"},
        ) from exc

    return {
        "item": _user_out(row),
        "invite": {
            "token": token,
            "expires_at": expires.isoformat(),
            "accept_url": f"/accept-invite?token={token}",
        },
    }


@router.patch("/{user_id}")
def update_user(
    user_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("admin.users")),
) -> dict:
    target = _parse_id(user_id)
    if not isinstance(payload, dict) or not payload:
        raise AppError(
            422, "VALIDATION_ERROR", "Send at least one field to change.",
            fields={"body": "send the fields to change"},
        )
    allowed = {"full_name", "role", "start_date", "end_date", "is_active"}
    errors: dict[str, str] = {k: "Unknown field." for k in payload if k not in allowed}
    expected = parse_if_match(request)

    with app_connection(user.organization_id) as conn:
        row = conn.execute(
            f"SELECT {USER_COLS} FROM app_user WHERE id = %s FOR UPDATE", (target,)
        ).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "User not found.")
        check_version(expected, row["version"], entity="User")
        changes: dict[str, object] = {}

        if "full_name" in payload:
            value = str(payload.get("full_name") or "").strip()
            if len(value) < 2 or len(value) > 120:
                errors["full_name"] = "Use 2 to 120 characters."
            elif value != row["full_name"]:
                changes["full_name"] = value

        if "role" in payload:
            value = str(payload.get("role") or "").strip()
            if value not in ROLES:
                errors["role"] = "Choose one of the 13 roles."
            elif value == "applicant":
                errors["role"] = "The public applicant role has no login."
            elif str(target) == user.user_id and value != row["role_code"]:
                errors["role"] = "You cannot change your own role."
            elif value != row["role_code"]:
                changes["role_code"] = value

        start_val = row["start_date"]
        if "start_date" in payload:
            value = payload.get("start_date")
            if value in (None, ""):
                start_val = None
                changes["start_date"] = None
            else:
                try:
                    start_val = date.fromisoformat(str(value).strip())
                    if start_val != row["start_date"]:
                        changes["start_date"] = start_val
                except ValueError:
                    errors["start_date"] = "Use a date like 2026-07-01."

        end_val = row["end_date"]
        if "end_date" in payload:
            value = payload.get("end_date")
            if value in (None, ""):
                end_val = None
                changes["end_date"] = None
            else:
                try:
                    end_val = date.fromisoformat(str(value).strip())
                    if end_val != row["end_date"]:
                        changes["end_date"] = end_val
                except ValueError:
                    errors["end_date"] = "Use a date like 2026-07-01."
        if start_val and end_val and end_val < start_val:
            errors["end_date"] = "Must be on or after the start date."

        if "is_active" in payload:
            value = payload.get("is_active")
            if not isinstance(value, bool):
                errors["is_active"] = "Send true or false."
            elif value is False and str(target) == user.user_id:
                errors["is_active"] = "You cannot deactivate your own account."
            elif value != row["is_active"]:
                changes["is_active"] = value

        if errors:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
        if not changes:
            return {"item": _user_out(row)}

        sets = [f"{col} = %s" for col in changes] + ["version = version + 1", "updated_by = %s"]
        args = [*changes.values(), user.user_id, target]
        new_row = conn.execute(
            f"UPDATE app_user SET {', '.join(sets)} WHERE id = %s RETURNING {USER_COLS}", args
        ).fetchone()

        role_changed = "role_code" in changes
        deactivated = changes.get("is_active") is False
        if role_changed or deactivated:
            conn.execute(
                "UPDATE auth_session SET revoked_at = now(), version = version + 1 "
                "WHERE user_id = %s AND revoked_at IS NULL",
                (target,),
            )

        summary_parts = []
        if role_changed:
            summary_parts.append(f"role {row['role_code']} to {changes['role_code']}")
        if deactivated:
            summary_parts.append("deactivated")
        if "full_name" in changes:
            summary_parts.append("name")
        if "end_date" in changes:
            summary_parts.append(
                "end date " + (changes["end_date"].isoformat() if changes["end_date"] else "removed")
            )
        if "start_date" in changes:
            summary_parts.append(
                "start date " + (changes["start_date"].isoformat() if changes["start_date"] else "removed")
            )
        write_audit(
            conn,
            organization_id=user.organization_id,
            actor_user_id=user.user_id,
            actor_role=user.role_code,
            action="users.updated",
            entity_type="user",
            entity_id=new_row["id"],
            summary=f"Changed user {new_row['email']}: {', '.join(summary_parts) or 'details'}",
            data={
                "before": {
                    "role": row["role_code"],
                    "is_active": row["is_active"],
                    "end_date": _iso(row["end_date"]),
                },
                "after": {
                    "role": new_row["role_code"],
                    "is_active": new_row["is_active"],
                    "end_date": _iso(new_row["end_date"]),
                },
            },
            request_id=_request_id(request),
            ip=_ip(request),
        )
    return {"item": _user_out(new_row)}


def _date_or_error(name: str, raw, errors: dict[str, str]) -> date | None:
    if raw in (None, ""):
        return None
    try:
        return date.fromisoformat(str(raw).strip())
    except ValueError:
        errors[name] = "Use a date like 2026-07-01."
        return None
