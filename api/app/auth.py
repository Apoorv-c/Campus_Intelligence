"""Login, logout, me and permission checks (PRD 11.1, 12.1, 12.2).

- Email + password login. Wrong password 5 times in 15 minutes locks the
  account for 15 minutes.
- Session token in an HttpOnly, SameSite=Lax cookie, valid for 10 hours.
- The database keeps only the hash of the token.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from .config import settings
from .db import app_connection, audit_denied, write_audit
from .errors import AppError
from .permissions import has_permission, matrix, permissions_for
from .security import dummy_verify, hash_password, hash_token, new_session_token, verify_password

router = APIRouter()

SESSION_COOKIE = "ci_session"
SESSION_HOURS = 10
MAX_FAILED_LOGINS = 5
FAILURE_WINDOW_MINUTES = 15
LOCK_MINUTES = 15


class LoginBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


@dataclass
class CurrentUser:
    user_id: str
    organization_id: str
    email: str
    full_name: str
    role_code: str
    session_id: str


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_HOURS * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.environment == "production",
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def _user_json(row) -> dict:
    return {
        "id": str(row["id"]),
        "email": str(row["email"]),
        "full_name": row["full_name"],
        "role": row["role_code"],
        "version": row["version"],
    }


def _get_org(conn, organization_id) -> dict:
    row = conn.execute("SELECT id, name FROM organization WHERE id = %s", (organization_id,)).fetchone()
    return {"id": str(row["id"]), "name": row["name"]}


@router.post("/auth/login")
def login(body: LoginBody, request: Request, response: Response) -> dict:
    email = body.email.strip().lower()
    now = datetime.now(timezone.utc)
    rid = getattr(request.state, "request_id", None)
    ip = _client_ip(request)

    with app_connection() as conn:
        user = conn.execute("SELECT * FROM auth_find_user(%s::citext)", (email,)).fetchone()

    if user is None:
        dummy_verify(body.password)
        raise AppError(401, "INVALID_CREDENTIALS", "Email or password is not correct.")

    org_id = user["organization_id"]

    if user["locked_until"] is not None and user["locked_until"] > now:
        wait = max(1, int((user["locked_until"] - now).total_seconds()))
        raise AppError(
            429,
            "ACCOUNT_LOCKED",
            "Too many wrong passwords. The account is locked for a short time.",
            headers={"Retry-After": str(wait)},
        )

    if not user["is_active"] or not verify_password(user["password_hash"], body.password):
        locked_now = False
        # Commit the failure counter before raising the error.
        with app_connection(org_id) as conn:
            recent = (
                user["failed_login_at"] is not None
                and (now - user["failed_login_at"]) <= timedelta(minutes=FAILURE_WINDOW_MINUTES)
            )
            count = (user["failed_login_count"] if recent else 0) + 1
            if count >= MAX_FAILED_LOGINS:
                locked_now = True
                conn.execute(
                    """
                    UPDATE app_user
                    SET failed_login_count = 0, failed_login_at = NULL, locked_until = %s
                    WHERE id = %s
                    """,
                    (now + timedelta(minutes=LOCK_MINUTES), user["id"]),
                )
            else:
                conn.execute(
                    "UPDATE app_user SET failed_login_count = %s, failed_login_at = %s WHERE id = %s",
                    (count, now, user["id"]),
                )
            write_audit(
                conn,
                organization_id=org_id,
                actor_user_id=user["id"],
                actor_role=user["role_code"],
                action="auth.login_failed",
                entity_type="user",
                entity_id=user["id"],
                summary="Wrong password" + (" (account locked)" if locked_now else ""),
                data={"attempt": count},
                request_id=rid,
                ip=ip,
            )
        if locked_now:
            raise AppError(
                429,
                "ACCOUNT_LOCKED",
                "Too many wrong passwords. The account is locked for 15 minutes.",
                headers={"Retry-After": str(LOCK_MINUTES * 60)},
            )
        raise AppError(401, "INVALID_CREDENTIALS", "Email or password is not correct.")

    token = new_session_token()
    expires_at = now + timedelta(hours=SESSION_HOURS)
    with app_connection(org_id) as conn:
        conn.execute(
            """
            UPDATE app_user
            SET failed_login_count = 0, failed_login_at = NULL, locked_until = NULL, last_login_at = %s
            WHERE id = %s
            """,
            (now, user["id"]),
        )
        conn.execute(
            """
            INSERT INTO auth_session (organization_id, user_id, token_hash, expires_at, ip, user_agent)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (org_id, user["id"], hash_token(token), expires_at, ip, request.headers.get("user-agent")),
        )
        write_audit(
            conn,
            organization_id=org_id,
            actor_user_id=user["id"],
            actor_role=user["role_code"],
            action="auth.login",
            entity_type="session",
            summary="Signed in",
            request_id=rid,
            ip=ip,
        )
        org = _get_org(conn, org_id)

    _set_session_cookie(response, token)
    return {
        "user": _user_json(user),
        "organization": org,
        "permissions": permissions_for(user["role_code"]),
        "expires_at": expires_at.isoformat(),
        "currency": "INR",
    }


def get_current_user(request: Request) -> CurrentUser:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise AppError(401, "UNAUTHENTICATED", "Sign in to continue.")
    now = datetime.now(timezone.utc)
    with app_connection() as conn:
        row = conn.execute("SELECT * FROM auth_find_session(%s)", (hash_token(token),)).fetchone()
    if (
        row is None
        or row["revoked_at"] is not None
        or row["expires_at"] <= now
        or not row["is_active"]
    ):
        raise AppError(401, "UNAUTHENTICATED", "Your session has ended. Sign in again.")
    return CurrentUser(
        user_id=str(row["user_id"]),
        organization_id=str(row["organization_id"]),
        email=str(row["email"]),
        full_name=row["full_name"],
        role_code=row["role_code"],
        session_id=str(row["session_id"]),
    )


def require_permission(permission: str) -> Callable[..., CurrentUser]:
    """Dependency: the signed-in user must have this permission (else 403)."""

    def dependency(request: Request, user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not has_permission(user.role_code, permission):
            audit_denied(user, request, permission)
            raise AppError(403, "FORBIDDEN", "Your role cannot do this action.")
        return user

    return dependency


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response) -> Response:
    token = request.cookies.get(SESSION_COOKIE)
    rid = getattr(request.state, "request_id", None)
    if token:
        token_hash = hash_token(token)
        now = datetime.now(timezone.utc)
        with app_connection() as conn:
            row = conn.execute("SELECT * FROM auth_find_session(%s)", (token_hash,)).fetchone()
        if row is not None and row["revoked_at"] is None:
            with app_connection(row["organization_id"]) as conn:
                conn.execute(
                    "UPDATE auth_session SET revoked_at = %s, version = version + 1 WHERE id = %s",
                    (now, row["session_id"]),
                )
                write_audit(
                    conn,
                    organization_id=row["organization_id"],
                    actor_user_id=row["user_id"],
                    actor_role=row["role_code"],
                    action="auth.logout",
                    entity_type="session",
                    entity_id=row["session_id"],
                    summary="Signed out",
                    request_id=rid,
                    ip=_client_ip(request),
                )
    _clear_session_cookie(response)
    response.status_code = 204
    return response


@router.get("/auth/me")
def me(user: CurrentUser = Depends(get_current_user)) -> dict:
    with app_connection(user.organization_id) as conn:
        row = conn.execute(
            """
            SELECT u.id, u.email, u.full_name, u.role_code, u.version
            FROM app_user u WHERE u.id = %s
            """,
            (user.user_id,),
        ).fetchone()
        org = _get_org(conn, user.organization_id)
    return {
        "user": _user_json(row),
        "organization": org,
        "permissions": permissions_for(user.role_code),
    }


@router.get("/roles")
def list_roles(user: CurrentUser = Depends(require_permission("admin.roles"))) -> dict:
    return {"roles": matrix()}


class AcceptInviteBody(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=10, max_length=200)


@router.post("/auth/accept-invite")
def accept_invite(body: AcceptInviteBody, request: Request) -> dict:
    """Set the first password from an invite token. The token works once."""
    token_hash = hash_token(body.token.strip())
    now = datetime.now(timezone.utc)
    with app_connection() as conn:
        row = conn.execute("SELECT * FROM auth_find_invite(%s)", (token_hash,)).fetchone()
    if (
        row is None
        or not row["is_active"]
        or row["invite_accepted_at"] is not None
        or row["invite_expires_at"] is None
        or row["invite_expires_at"] <= now
    ):
        raise AppError(400, "INVALID_INVITE", "This invite link is not valid or has expired.")

    with app_connection(row["organization_id"]) as conn:
        conn.execute(
            """
            UPDATE app_user
            SET password_hash = %s, invite_token_hash = NULL, invite_expires_at = NULL,
                invite_accepted_at = %s, failed_login_count = 0, failed_login_at = NULL,
                locked_until = NULL, version = version + 1
            WHERE id = %s
            """,
            (hash_password(body.password), now, row["id"]),
        )
        write_audit(
            conn,
            organization_id=row["organization_id"],
            actor_user_id=row["id"],
            actor_role=row["role_code"],
            action="auth.invite_accepted",
            entity_type="user",
            entity_id=row["id"],
            summary="Set the first password from the invite",
            request_id=getattr(request.state, "request_id", None),
            ip=_client_ip(request),
        )
    return {"email": str(row["email"]), "message": "Your password is set. You can sign in."}
