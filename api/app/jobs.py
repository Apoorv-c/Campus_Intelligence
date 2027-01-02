"""Job polling endpoint (PRD 8, 11): GET /api/v1/jobs/{job_id}.

Slow work returns a job id (for example the TimeTable repair job). This
endpoint shows the state of that job: queued, running, completed or failed,
with its result or its error.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from .auth import CurrentUser, get_current_user
from .db import app_connection, audit_denied
from .errors import AppError
from .permissions import has_permission

router = APIRouter()

JOB_READ_PERMS = (
    "timetable.read",
    "timetable.approve",
    "timetable.publish",
    "reports.read",
    "admissions.read",
    "finance.read",
    "faculty.read",
)


def require_job_read(request: Request, user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not any(has_permission(user.role_code, p) for p in JOB_READ_PERMS):
        audit_denied(user, request, " or ".join(JOB_READ_PERMS))
        raise AppError(403, "FORBIDDEN", "Your role cannot do this action.")
    return user


def _iso(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def job_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "kind": row["kind"],
        "status": row["status"],
        "idem_key": row["idem_key"],
        "version_id": str(row["version_id"]) if row["version_id"] else None,
        "request": row["request"],
        "result": row["result"],
        "error": row["error"],
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
    }


@router.get("/jobs/{job_id}")
def get_job(job_id: str, user: CurrentUser = Depends(require_job_read)) -> dict:
    try:
        jid = str(UUID(str(job_id)))
    except ValueError as exc:
        raise AppError(404, "NOT_FOUND", "Job not found.") from exc
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM timetable_job WHERE id = %s", (jid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Job not found.")
        return job_out(row)
