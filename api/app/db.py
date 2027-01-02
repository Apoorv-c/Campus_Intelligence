import json
import logging
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .config import settings

logger = logging.getLogger("campus")


@contextmanager
def connection():
    """Owner connection (migrations, seed, test setup). One transaction per block."""
    with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
        yield conn


@contextmanager
def app_connection(organization_id: UUID | str | None = None):
    """Connection for API work.

    Switches to the campus_app role (no superuser, no RLS bypass) and sets the
    tenant id for this transaction. Row-level security reads app.organization_id.
    Commit happens on normal exit, rollback on error.
    """
    with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
        conn.execute("SET ROLE campus_app")
        if organization_id is not None:
            conn.execute("SELECT set_config('app.organization_id', %s, true)", (str(organization_id),))
        yield conn


def write_audit(
    conn,
    *,
    organization_id: UUID | str,
    action: str,
    entity_type: str,
    actor_user_id: UUID | str | None = None,
    actor_role: str | None = None,
    entity_id: UUID | str | None = None,
    summary: str | None = None,
    data: dict[str, Any] | None = None,
    request_id: str | None = None,
    ip: str | None = None,
) -> None:
    """Add one audit row in the caller's transaction."""
    conn.execute(
        """
        INSERT INTO audit_event
            (organization_id, actor_user_id, actor_role, action, entity_type, entity_id,
             summary, data, request_id, ip)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
        """,
        (
            str(organization_id),
            str(actor_user_id) if actor_user_id else None,
            actor_role,
            action,
            entity_type,
            str(entity_id) if entity_id else None,
            summary,
            json.dumps(data or {}),
            request_id,
            ip,
        ),
    )


def audit_denied(user, request, permission: str) -> None:
    """Write one audit row when a role is refused an action (PRD T-13: views are logged)."""
    try:
        with connection() as conn:
            write_audit(
                conn,
                organization_id=user.organization_id,
                actor_user_id=user.user_id,
                actor_role=user.role_code,
                action="access.denied",
                entity_type="endpoint",
                summary=(
                    f"Refused {request.method} {request.url.path} for role "
                    f"{user.role_code} (needs {permission})"
                ),
                data={"permission": permission, "method": request.method, "path": request.url.path},
                request_id=getattr(request.state, "request_id", None),
                ip=request.client.host if request.client else None,
            )
    except Exception:  # noqa: BLE001 - an audit failure must not hide the 403 answer
        logger.exception("Could not write access.denied audit row")


def check_db() -> tuple[bool, dict]:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3) as conn:
            server = conn.execute("SELECT version()").fetchone()[0]
            rows = conn.execute(
                "SELECT extname FROM pg_extension WHERE extname IN ('vector', 'citext', 'pgcrypto') ORDER BY 1"
            ).fetchall()
        return True, {
            "server": server.split(" ")[1] if " " in server else server,
            "extensions": [r[0] for r in rows],
        }
    except Exception as exc:  # noqa: BLE001 - health check must not crash
        return False, {"error": str(exc)}
