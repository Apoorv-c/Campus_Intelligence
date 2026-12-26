"""Audit history (PRD 15.1, screen CI-S8).

The database accepts only inserts into audit_event. This router reads the log.
Reading needs the audit.read permission.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, Request

from .auth import CurrentUser, require_permission
from .db import app_connection
from .errors import AppError
from .paging import decode_cursor, encode_cursor, page_params

router = APIRouter()

COLS = (
    "a.id, a.created_at, a.actor_user_id, u.full_name AS actor_name, a.actor_role, "
    "a.action, a.entity_type, a.entity_id, a.summary, a.data, a.request_id, a.ip"
)


@router.get("/audit")
def list_audit(
    request: Request, user: CurrentUser = Depends(require_permission("audit.read"))
) -> dict:
    page_size, cursor = page_params(request, {"entity_type", "action", "actor_user_id"})
    qp = request.query_params
    where, args = ["1=1"], []

    for key in ("entity_type", "action"):
        value = (qp.get(key) or "").strip()
        if value:
            where.append(f"a.{key} = %s")
            args.append(value)

    actor = (qp.get("actor_user_id") or "").strip()
    if actor:
        try:
            actor_id = str(UUID(actor))
        except ValueError as exc:
            raise AppError(
                400, "INVALID_FILTER", "actor_user_id is not a valid id.",
                fields={"actor_user_id": "not a valid id"},
            ) from exc
        where.append("a.actor_user_id = %s")
        args.append(actor_id)

    if cursor:
        key, last_id = decode_cursor(cursor)
        where.append("(a.created_at, a.id) < (%s::timestamptz, %s::uuid)")
        args.extend([str(key), last_id])

    sql = (
        f"SELECT {COLS} FROM audit_event a "
        "LEFT JOIN app_user u ON u.id = a.actor_user_id "
        f"WHERE {' AND '.join(where)} "
        "ORDER BY a.created_at DESC, a.id DESC LIMIT %s"
    )
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(sql, (*args, page_size + 1)).fetchall()

    more = len(rows) > page_size
    rows = rows[:page_size]
    next_cursor = (
        encode_cursor(rows[-1]["created_at"].isoformat(), str(rows[-1]["id"]))
        if more and rows
        else None
    )
    items = [
        {
            "id": str(r["id"]),
            "created_at": r["created_at"].isoformat(),
            "actor_user_id": str(r["actor_user_id"]) if r["actor_user_id"] else None,
            "actor_name": r["actor_name"],
            "actor_role": r["actor_role"],
            "action": r["action"],
            "entity_type": r["entity_type"],
            "entity_id": str(r["entity_id"]) if r["entity_id"] else None,
            "summary": r["summary"],
            "data": r["data"],
            "request_id": r["request_id"],
            "ip": r["ip"],
        }
        for r in rows
    ]
    return {"items": items, "next_cursor": next_cursor}
