"""ParentConnect (PRD 6.3 CI-M3, 9.6 CI-S6, AC1 to AC4, T-07, T-10).

Staff side (Admissions Officer prepares, Registrar approves large or urgent):
- Guardian links: unique (student, guardian), verified before any message.
- Consent history rows per topic (append-only). Topics list, channels email + portal.
- Templates are versioned and approved; least information (no amounts).
- Notice preview counts who receives it, who does not and why (AC1).
- Quiet hours 20:00 to 08:00: a normal notice becomes 08:00 next day (AC4).
- More than 100 recipients, or an urgent notice, needs the registrar; the same
  person cannot approve their own notice (403 SELF_APPROVAL).
- At most 3 normal messages a week per guardian; more go into one summary.
- Worker `send_notices` checks the link and consent again just before each
  email (AC2: skipped_consent) and records delivery status. The email adapter
  writes to the local mail catcher.
- A wrong number report blocks the guardian, stops messages and opens a task.
- The student's 18th birthday pauses guardian links.

Guardian portal CI-S6:
- One column, phone first: child card, fees with "Pay instalment" and receipts,
  timetable, notices, "Change what I receive" (topics and language), reply up
  to 1,000 characters. Another student's page returns 404 (AC3).
"""

from __future__ import annotations

import csv
import io
import json
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import Response

from .auth import CurrentUser, get_current_user, require_permission
from .db import app_connection, audit_denied, connection, write_audit
from .errors import AppError
from .mail import MailDown, send_email
from .parentconnect_engine import (
    REASON_LABELS,
    REPLY_MAX_CHARS,
    SKIP_STATUS,
    check_template_body,
    evaluate_recipients,
    mask_email,
    mask_mobile,
    quiet_hours_send_at,
    render_body,
    reply_error,
    weekly_allows,
)
from .pdf_tools import simple_pdf
from .permissions import has_permission

router = APIRouter(prefix="/parentconnect")

DEFAULT_TOPICS = [
    ("fees", "Fees", "Fee reminders and receipts", False),
    ("timetable", "Timetable", "Timetable changes and room changes", False),
    ("attendance", "Attendance", "Attendance alerts", False),
    ("exams", "Examinations", "Examination notices", False),
    ("general", "General", "General announcements", False),
    ("emergency", "Urgent safety", "Safety and urgent notices (legal duty)", True),
]
LARGE_AUDIENCE = 100
OFFICE_KEYWORDS = (
    ("accounts", ("fee", "fees", "payment", "instalment", "receipt", "refund", "money")),
    ("admissions", ("admission", "application", "document", "offer", "seat", "enquiry")),
    ("examinations", ("exam", "result", "hall ticket", "marks", "grade")),
)


def require_any(*permissions: str):
    def dependency(request: Request, user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not any(has_permission(user.role_code, p) for p in permissions):
            audit_denied(user, request, " or ".join(permissions))
            raise AppError(403, "FORBIDDEN", "Your role cannot do this action.")
        return user

    return dependency


def staff_read() -> Any:
    return require_any("admissions.write", "application.approve")


def staff_write() -> Any:
    return require_permission("admissions.write")


def registrar() -> Any:
    return require_permission("application.approve")


def portal_user() -> Any:
    return require_any("messages.consent_own", "portal.read_own")


# ---------- small helpers ----------


def _ip(request: Request | None) -> str | None:
    if request is None:
        return None
    return request.client.host if request.client else None


def _request_id(request: Request | None) -> str | None:
    if request is None:
        return None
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


def _audit(
    conn, user: CurrentUser, request: Request | None, action: str, entity_type: str, entity_id: Any,
    summary: str, data: dict | None = None,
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


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _rupees(paise: int) -> str:
    return f"{paise // 100:,}.{paise % 100:02d}"


# ---------- guardian links, consents, topics ----------


def _guardian_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "full_name": row["full_name"],
        "mobile": row["mobile"],
        "mobile_masked": mask_mobile(row["mobile"]),
        "email": str(row["email"]) if row["email"] else None,
        "email_masked": mask_email(str(row["email"]) if row["email"] else None),
        "preferred_language": row["preferred_language"],
        "user_id": str(row["user_id"]) if row["user_id"] else None,
        "status": row["status"],
        "blocked_reason": row["blocked_reason"],
        "blocked_at": _iso(row["blocked_at"]),
        "version": int(row["version"]),
    }


def _link_out(row, guardian=None, student=None) -> dict:
    out = {
        "id": str(row["id"]),
        "student_id": str(row["student_id"]),
        "guardian_id": str(row["guardian_id"]),
        "relationship": row["relationship"],
        "status": row["status"],
        "verified_at": _iso(row["verified_at"]),
        "revoked_at": _iso(row["revoked_at"]),
        "revoked_reason": row["revoked_reason"],
        "paused_at": _iso(row["paused_at"]),
        "pause_reason": row["pause_reason"],
        "version": int(row["version"]),
    }
    if student is not None:
        out["student_name"] = student.get("full_name") or student.get("student_name")
        out["student_no"] = student.get("student_no")
    if guardian is not None:
        out["guardian_name"] = guardian.get("full_name") or guardian.get("guardian_name")
    return out


def _latest_consents(conn, link_ids: list[str], topic: str | None = None) -> list[dict]:
    if not link_ids:
        return []
    if topic:
        rows = conn.execute(
            "SELECT DISTINCT ON (link_id) link_id, topic, granted, note, created_at FROM guardian_consent "
            "WHERE link_id = ANY(%s) AND topic = %s ORDER BY link_id, created_at DESC, id DESC",
            (link_ids, topic),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT DISTINCT ON (link_id, topic) link_id, topic, granted, note, created_at FROM guardian_consent "
            "WHERE link_id = ANY(%s) ORDER BY link_id, topic, created_at DESC, id DESC",
            (link_ids,),
        ).fetchall()
    return [
        {"link_id": str(r["link_id"]), "topic": r["topic"], "granted": bool(r["granted"]), "note": r["note"], "created_at": _iso(r["created_at"])}
        for r in rows
    ]


@router.get("/topics")
def list_topics(user: CurrentUser = Depends(staff_read())) -> dict:
    with app_connection(user.organization_id) as conn:
        rows = conn.execute("SELECT * FROM notice_topic WHERE is_active ORDER BY legal_duty, lower(name)").fetchall()
    return {
        "items": [
            {
                "id": str(r["id"]),
                "code": str(r["code"]),
                "name": r["name"],
                "description": r["description"],
                "legal_duty": bool(r["legal_duty"]),
            }
            for r in rows
        ]
    }


@router.get("/students")
def list_students(search: str | None = None, user: CurrentUser = Depends(staff_read())) -> dict:
    with app_connection(user.organization_id) as conn:
        args: list[Any] = [user.organization_id]
        where = "s.organization_id = %s AND s.status = 'enrolled'"
        if search:
            where += " AND (s.full_name ILIKE %s OR s.student_no ILIKE %s)"
            args += [f"%{search}%", f"%{search}%"]
        rows = conn.execute(
            "SELECT s.id, s.student_no, s.full_name, s.email, s.section_id, sec.name AS section_name, p.code AS programme_code "
            "FROM student s LEFT JOIN section sec ON sec.id = s.section_id JOIN programme p ON p.id = s.programme_id "
            f"WHERE {where} ORDER BY s.full_name, s.id LIMIT 100",
            args,
        ).fetchall()
    return {
        "items": [
            {
                "id": str(r["id"]),
                "student_no": r["student_no"],
                "full_name": r["full_name"],
                "section_id": str(r["section_id"]) if r["section_id"] else None,
                "section_name": r["section_name"],
                "programme_code": str(r["programme_code"]),
            }
            for r in rows
        ]
    }


@router.get("/guardians")
def list_guardians(search: str | None = None, user: CurrentUser = Depends(staff_read())) -> dict:
    with app_connection(user.organization_id) as conn:
        args: list[Any] = [user.organization_id]
        where = "g.organization_id = %s"
        if search:
            where += " AND (g.full_name ILIKE %s OR g.mobile ILIKE %s OR g.email ILIKE %s)"
            args += [f"%{search}%", f"%{search}%", f"%{search}%"]
        rows = conn.execute(f"SELECT g.* FROM guardian g WHERE {where} ORDER BY lower(g.full_name), g.id", args).fetchall()
        links = conn.execute(
            "SELECT l.*, s.full_name AS student_name, s.student_no AS student_no, g.full_name AS guardian_name "
            "FROM guardian_link l JOIN student s ON s.id = l.student_id JOIN guardian g ON g.id = l.guardian_id "
            "WHERE l.organization_id = %s ORDER BY s.full_name, l.created_at",
            (user.organization_id,),
        ).fetchall()
        consents = _latest_consents(conn, [str(l["id"]) for l in links])
        tasks = conn.execute(
            "SELECT * FROM guardian_task WHERE organization_id = %s AND status = 'open' ORDER BY created_at DESC",
            (user.organization_id,),
        ).fetchall()
    by_link: dict[str, list[dict]] = defaultdict(list)
    for c in consents:
        by_link[c["link_id"]].append({"topic": c["topic"], "granted": c["granted"], "changed_at": c["created_at"]})
    links_by_guardian: dict[str, list[dict]] = defaultdict(list)
    for l in links:
        links_by_guardian[str(l["guardian_id"])].append(
            {**_link_out(l, guardian=l, student=l), "consents": by_link.get(str(l["id"]), [])}
        )
    return {
        "items": [{**_guardian_out(r), "links": links_by_guardian.get(str(r["id"]), [])} for r in rows],
        "tasks": [
            {
                "id": str(t["id"]),
                "guardian_id": str(t["guardian_id"]),
                "kind": t["kind"],
                "note": t["note"],
                "status": t["status"],
                "created_at": _iso(t["created_at"]),
            }
            for t in tasks
        ],
    }


@router.post("/guardians", status_code=201)
def create_guardian(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    allowed = {"full_name", "mobile", "email", "preferred_language", "user_id"}
    for key in payload:
        if key not in allowed:
            errors[key] = "Unknown field."
    full_name = str(payload.get("full_name") or "").strip()
    if len(full_name) < 2 or len(full_name) > 120:
        errors["full_name"] = "Use 2 to 120 characters."
    mobile = "".join(ch for ch in str(payload.get("mobile") or "") if ch.isdigit() or ch == "+")
    if len(mobile) < 10 or len(mobile) > 15:
        errors["mobile"] = "Use 10 to 15 digits."
    email = str(payload.get("email") or "").strip().lower() or None
    if email is not None and ("@" not in email or len(email) > 254):
        errors["email"] = "Use a valid email address."
    language = str(payload.get("preferred_language") or "en").lower()
    if language not in ("en", "hi"):
        errors["preferred_language"] = "Choose English or Hindi."
    user_id = payload.get("user_id")
    if user_id is not None:
        user_id = _uuid_path(str(user_id), "User")
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    with app_connection(user.organization_id) as conn:
        existing = conn.execute("SELECT id FROM guardian WHERE mobile = %s", (mobile,)).fetchone()
        if existing is not None:
            raise AppError(409, "DUPLICATE", "This mobile number is already registered.", fields={"mobile": "already exists"})
        row = conn.execute(
            "INSERT INTO guardian (organization_id, full_name, mobile, email, preferred_language, user_id, created_by, updated_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (user.organization_id, full_name, mobile, email, language, user_id, user.user_id, user.user_id),
        ).fetchone()
        _audit(conn, user, request, "parentconnect.guardian.created", "guardian", row["id"], f"Added guardian {full_name}", {"guardian_id": str(row["id"])})
    return {"item": _guardian_out(row), "message": f"Guardian {full_name} added."}


@router.post("/guardians/{guardian_id}/block")
def block_guardian(
    guardian_id: str,
    request: Request,
    payload: dict = Body(default_factory=dict),
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    """Wrong number report: one click stops all messages and opens a task to verify."""
    gid = _uuid_path(guardian_id, "Guardian")
    reason = str((payload or {}).get("reason") or "Wrong number reported").strip()[:200]
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM guardian WHERE id = %s FOR UPDATE", (gid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Guardian not found.")
        if row["status"] == "blocked":
            raise AppError(409, "ALREADY_BLOCKED", "This guardian is already blocked.")
        conn.execute(
            "UPDATE guardian SET status = 'blocked', blocked_reason = %s, blocked_at = now(), version = version + 1, updated_by = %s WHERE id = %s",
            (reason, user.user_id, gid),
        )
        conn.execute(
            "UPDATE notice_delivery SET status = 'skipped_guardian_blocked', reason = %s, version = version + 1 "
            "WHERE guardian_id = %s AND status IN ('pending', 'scheduled', 'email_delayed')",
            (reason, gid),
        )
        task = conn.execute(
            "INSERT INTO guardian_task (organization_id, guardian_id, kind, note) VALUES (%s, %s, 'verify_contact', %s) RETURNING *",
            (user.organization_id, gid, reason),
        ).fetchone()
        _audit(
            conn, user, request, "parentconnect.guardian.blocked", "guardian", gid,
            f"Blocked messages to {row['full_name']}: {reason}", {"task_id": str(task["id"])},
        )
    return {
        "item": _guardian_out({**row, "status": "blocked", "blocked_reason": reason}),
        "task_id": str(task["id"]),
        "message": f"Messages to {row['full_name']} are stopped. A task was opened to check the number.",
    }


@router.post("/tasks/{task_id}/done")
def finish_task(
    task_id: str,
    request: Request,
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    tid = _uuid_path(task_id, "Task")
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM guardian_task WHERE id = %s FOR UPDATE", (tid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Task not found.")
        if row["status"] == "done":
            raise AppError(409, "ALREADY_DONE", "This task is already done.")
        conn.execute(
            "UPDATE guardian_task SET status = 'done', done_by = %s, done_at = now(), version = version + 1 WHERE id = %s",
            (user.user_id, tid),
        )
        _audit(conn, user, request, "parentconnect.task.done", "guardian_task", tid, "Closed a guardian contact task")
    return {"message": "Task closed."}


@router.post("/links", status_code=201)
def create_link(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key not in {"student_id", "guardian_id", "relationship"}:
            errors[key] = "Unknown field."
    for field in ("student_id", "guardian_id"):
        if not payload.get(field):
            errors[field] = "This field is required."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    sid = _uuid_path(str(payload["student_id"]), "Student")
    gid = _uuid_path(str(payload["guardian_id"]), "Guardian")
    relationship = str(payload.get("relationship") or "guardian").strip()[:40] or "guardian"
    with app_connection(user.organization_id) as conn:
        student = conn.execute("SELECT * FROM student WHERE id = %s", (sid,)).fetchone()
        if student is None:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"student_id": "Student not found."})
        guardian = conn.execute("SELECT * FROM guardian WHERE id = %s", (gid,)).fetchone()
        if guardian is None:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"guardian_id": "Guardian not found."})
        existing = conn.execute("SELECT * FROM guardian_link WHERE student_id = %s AND guardian_id = %s", (sid, gid)).fetchone()
        if existing is not None:
            raise AppError(409, "DUPLICATE", "This guardian is already linked to this student.", fields={"guardian_id": "already linked"})
        row = conn.execute(
            "INSERT INTO guardian_link (organization_id, student_id, guardian_id, relationship, created_by, updated_by) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
            (user.organization_id, sid, gid, relationship, user.user_id, user.user_id),
        ).fetchone()
        _audit(conn, user, request, "parentconnect.link.created", "guardian_link", row["id"], f"Linked guardian {guardian['full_name']} to {student['full_name']}")
        item = _link_out(row, guardian=guardian, student=student)
    return {"item": item, "message": "Link added. Verify it before messages can go out."}


@router.post("/links/{link_id}/verify")
def verify_link(
    link_id: str,
    request: Request,
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    lid = _uuid_path(link_id, "Link")
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM guardian_link WHERE id = %s FOR UPDATE", (lid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Link not found.")
        if row["status"] == "verified":
            raise AppError(409, "ALREADY_VERIFIED", "This link is already verified.")
        if row["status"] == "revoked":
            raise AppError(409, "REVOKED", "This link was revoked. Add a new link instead.")
        conn.execute(
            "UPDATE guardian_link SET status = 'verified', verified_at = now(), verified_by = %s, revoked_at = NULL, "
            "revoked_reason = NULL, version = version + 1, updated_by = %s WHERE id = %s",
            (user.user_id, user.user_id, lid),
        )
        student = conn.execute("SELECT full_name FROM student WHERE id = %s", (row["student_id"],)).fetchone()
        _audit(conn, user, request, "parentconnect.link.verified", "guardian_link", lid, f"Verified a guardian link for {student['full_name'] if student else 'a student'}")
    return {"message": "Link verified."}


@router.post("/links/{link_id}/revoke")
def revoke_link(
    link_id: str,
    request: Request,
    payload: dict = Body(default_factory=dict),
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    lid = _uuid_path(link_id, "Link")
    reason = str((payload or {}).get("reason") or "Revoked by staff").strip()[:200]
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM guardian_link WHERE id = %s FOR UPDATE", (lid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Link not found.")
        if row["status"] == "revoked":
            raise AppError(409, "ALREADY_REVOKED", "This link is already revoked.")
        conn.execute(
            "UPDATE guardian_link SET status = 'revoked', revoked_at = now(), revoked_reason = %s, version = version + 1, updated_by = %s WHERE id = %s",
            (reason, user.user_id, lid),
        )
        _audit(conn, user, request, "parentconnect.link.revoked", "guardian_link", lid, f"Revoked a guardian link: {reason}")
    return {"message": "Link revoked. No further messages go to this guardian for this student."}


@router.get("/guardians/{guardian_id}/consents")
def guardian_consents(guardian_id: str, user: CurrentUser = Depends(staff_read())) -> dict:
    gid = _uuid_path(guardian_id, "Guardian")
    with app_connection(user.organization_id) as conn:
        guardian = conn.execute("SELECT * FROM guardian WHERE id = %s", (gid,)).fetchone()
        if guardian is None:
            raise AppError(404, "NOT_FOUND", "Guardian not found.")
        links = conn.execute(
            "SELECT l.*, s.full_name AS student_name, s.student_no AS student_no FROM guardian_link l JOIN student s ON s.id = l.student_id "
            "WHERE l.guardian_id = %s ORDER BY s.full_name",
            (gid,),
        ).fetchall()
        topics = conn.execute("SELECT code, name FROM notice_topic WHERE is_active ORDER BY lower(name)").fetchall()
        out = []
        for link in links:
            history = conn.execute(
                "SELECT c.*, u.full_name AS changed_by_name FROM guardian_consent c LEFT JOIN app_user u ON u.id = c.changed_by "
                "WHERE c.link_id = %s ORDER BY c.created_at DESC, c.id DESC",
                (link["id"],),
            ).fetchall()
            latest = {}
            for h in history:
                latest.setdefault(h["topic"], bool(h["granted"]))
            out.append(
                {
                    "link": _link_out(link, student=link),
                    "current": {str(t["code"]): latest.get(str(t["code"]), False) for t in topics},
                    "history": [
                        {
                            "id": str(h["id"]),
                            "topic": h["topic"],
                            "granted": bool(h["granted"]),
                            "note": h["note"],
                            "changed_by_name": h["changed_by_name"],
                            "created_at": _iso(h["created_at"]),
                        }
                        for h in history
                    ],
                }
            )
        return {
            "guardian": _guardian_out(guardian),
            "topics": [{"code": str(t["code"]), "name": t["name"]} for t in topics],
            "links": out,
        }


@router.post("/links/{link_id}/consents")
def record_consent(
    link_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    lid = _uuid_path(link_id, "Link")
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    topic = str(payload.get("topic") or "").strip()
    granted = payload.get("granted")
    if not topic:
        errors["topic"] = "This field is required."
    if not isinstance(granted, bool):
        errors["granted"] = "Must be true or false."
    note = str(payload.get("note") or "").strip()[:200] or None
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    with app_connection(user.organization_id) as conn:
        link = conn.execute("SELECT * FROM guardian_link WHERE id = %s", (lid,)).fetchone()
        if link is None:
            raise AppError(404, "NOT_FOUND", "Link not found.")
        topic_row = conn.execute("SELECT * FROM notice_topic WHERE code = %s AND is_active", (topic,)).fetchone()
        if topic_row is None:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"topic": "Topic not found."})
        row = conn.execute(
            "INSERT INTO guardian_consent (organization_id, link_id, topic, granted, note, changed_by) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
            (user.organization_id, lid, topic, granted, note, user.user_id),
        ).fetchone()
        _audit(conn, user, request, "parentconnect.consent.recorded", "guardian_link", lid, f"Recorded consent for {topic}: {'yes' if granted else 'no'}", {"topic": topic, "granted": granted})
    return {"message": "Consent history updated.", "item": {"id": str(row["id"]), "topic": topic, "granted": granted, "created_at": _iso(row["created_at"])}}


# ---------- templates ----------


def _template_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "code": str(row["code"]),
        "name": row["name"],
        "topic": row["topic"],
        "language": row["language"],
        "version_no": int(row["version_no"]),
        "title": row["title"],
        "body": row["body"],
        "status": row["status"],
        "approved_at": _iso(row["approved_at"]),
        "is_approved": row["status"] == "approved",
    }


@router.get("/templates")
def list_templates(user: CurrentUser = Depends(staff_read())) -> dict:
    with app_connection(user.organization_id) as conn:
        rows = conn.execute(
            "SELECT * FROM notice_template ORDER BY lower(code), language, version_no DESC"
        ).fetchall()
    return {"items": [_template_out(r) for r in rows]}


@router.post("/templates", status_code=201)
def create_template(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    allowed = {"code", "name", "topic", "language", "title", "body"}
    for key in payload:
        if key not in allowed:
            errors[key] = "Unknown field."
    code = str(payload.get("code") or "").strip().upper()
    if len(code) < 3 or len(code) > 30 or not all(ch.isalnum() or ch in "-_" for ch in code):
        errors["code"] = "Use 3 to 30 letters, digits, dash or underscore."
    name = str(payload.get("name") or "").strip()
    if len(name) < 2 or len(name) > 120:
        errors["name"] = "Use 2 to 120 characters."
    title = str(payload.get("title") or "").strip()
    if len(title) < 2 or len(title) > 120:
        errors["title"] = "Use 2 to 120 characters."
    body = str(payload.get("body") or "").strip()
    body_error = check_template_body(body)
    if body_error:
        errors["body"] = body_error
    language = str(payload.get("language") or "en").lower()
    if language not in ("en", "hi"):
        errors["language"] = "Choose English or Hindi."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    with app_connection(user.organization_id) as conn:
        topic = str(payload.get("topic") or "").strip()
        if not conn.execute("SELECT 1 FROM notice_topic WHERE code = %s AND is_active", (topic,)).fetchone():
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"topic": "Topic not found."})
        version_no = int(
            conn.execute(
                "SELECT COALESCE(max(version_no), 0) + 1 AS n FROM notice_template WHERE code = %s AND language = %s",
                (code, language),
            ).fetchone()["n"]
        )
        row = conn.execute(
            "INSERT INTO notice_template (organization_id, code, name, topic, language, version_no, title, body, created_by, updated_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (user.organization_id, code, name, topic, language, version_no, title, body, user.user_id, user.user_id),
        ).fetchone()
        _audit(conn, user, request, "parentconnect.template.created", "notice_template", row["id"], f"Added template {code} version {version_no} ({language})")
    return {"item": _template_out(row), "message": f"Template {code} version {version_no} saved as draft. It needs approval before use."}


@router.post("/templates/{template_id}/approve")
def approve_template(
    template_id: str,
    request: Request,
    user: CurrentUser = Depends(registrar()),
) -> dict:
    tid = _uuid_path(template_id, "Template")
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM notice_template WHERE id = %s FOR UPDATE", (tid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Template not found.")
        if row["status"] == "approved":
            raise AppError(409, "ALREADY_APPROVED", "This template version is already approved.")
        if row["status"] == "retired":
            raise AppError(409, "RETIRED", "This template version is retired.")
        conn.execute(
            "UPDATE notice_template SET status = 'retired', version = version + 1 WHERE code = %s AND language = %s "
            "AND status = 'approved' AND id <> %s",
            (row["code"], row["language"], tid),
        )
        updated = conn.execute(
            "UPDATE notice_template SET status = 'approved', approved_by = %s, approved_at = now(), version = version + 1, updated_by = %s "
            "WHERE id = %s RETURNING *",
            (user.user_id, user.user_id, tid),
        ).fetchone()
        _audit(conn, user, request, "parentconnect.template.approved", "notice_template", tid, f"Approved template {row['code']} version {row['version_no']}")
    return {"item": _template_out(updated), "message": f"Template {row['code']} version {row['version_no']} approved."}


# ---------- notice preview and queue ----------


def _audience_students(conn, org_id: str, audience: dict) -> list[dict]:
    where = "s.organization_id = %s AND s.status = 'enrolled'"
    args: list[Any] = [org_id]
    if audience.get("student_ids"):
        where += " AND s.id = ANY(%s)"
        args.append([str(x) for x in audience["student_ids"]])
    if audience.get("section_id"):
        where += " AND s.section_id = %s"
        args.append(str(audience["section_id"]))
    if audience.get("programme_id"):
        where += " AND s.programme_id = %s"
        args.append(str(audience["programme_id"]))
    if audience.get("intake_id"):
        where += " AND s.intake_id = %s"
        args.append(str(audience["intake_id"]))
    rows = conn.execute(
        f"SELECT s.id AS student_id, s.full_name, s.student_no, s.user_id, s.section_id FROM student s WHERE {where} ORDER BY s.full_name, s.id",
        args,
    ).fetchall()
    return [
        {
            "student_id": str(r["student_id"]),
            "full_name": r["full_name"],
            "student_no": r["student_no"],
            "user_id": str(r["user_id"]) if r["user_id"] else None,
            "section_id": str(r["section_id"]) if r["section_id"] else None,
        }
        for r in rows
    ]


def _evaluate_notice(conn, org_id: str, notice) -> dict:
    topic_row = conn.execute("SELECT * FROM notice_topic WHERE code = %s", (notice["topic"],)).fetchone()
    legal_duty = bool(topic_row["legal_duty"]) if topic_row else False
    students = _audience_students(conn, org_id, notice["audience"] or {})
    student_ids = [s["student_id"] for s in students]
    links: list[dict] = []
    guardians: dict[str, dict] = {}
    consents: dict[tuple[str, str], bool] = {}
    if student_ids:
        raw_links = conn.execute(
            "SELECT id, student_id, guardian_id, status FROM guardian_link WHERE organization_id = %s AND student_id = ANY(%s)",
            (org_id, student_ids),
        ).fetchall()
        links = [
            {"id": str(r["id"]), "student_id": str(r["student_id"]), "guardian_id": str(r["guardian_id"]), "status": r["status"]}
            for r in raw_links
        ]
        gids = sorted({l["guardian_id"] for l in links})
        if gids:
            for g in conn.execute("SELECT * FROM guardian WHERE organization_id = %s AND id = ANY(%s)", (org_id, gids)).fetchall():
                guardians[str(g["id"])] = {
                    "id": str(g["id"]),
                    "full_name": g["full_name"],
                    "email": str(g["email"]) if g["email"] else None,
                    "mobile": g["mobile"],
                    "preferred_language": g["preferred_language"],
                    "status": g["status"],
                    "user_id": str(g["user_id"]) if g["user_id"] else None,
                }
        link_ids = [l["id"] for l in links]
        if link_ids:
            for c in _latest_consents(conn, link_ids, topic=notice["topic"]):
                consents[(c["link_id"], c["topic"])] = bool(c["granted"])
    result = evaluate_recipients(students, links, guardians, consents, notice["topic"], legal_duty=legal_duty, urgency=notice["urgency"])
    result["students_detail"] = students
    return result


def _preview_payload(conn, org_id: str, notice, institution: str) -> dict:
    evaluation = _evaluate_notice(conn, org_id, notice)
    counts = evaluation["counts"]
    template = (
        conn.execute("SELECT * FROM notice_template WHERE id = %s", (notice["template_id"],)).fetchone()
        if notice["template_id"]
        else None
    )
    samples = []
    for recipient in evaluation["send"][:5]:
        samples.append(
            {
                "language": recipient["preferred_language"],
                "guardian_name": recipient["guardian_name"],
                "student_name": recipient["student_name"],
                "title": notice["title"],
                "text": render_body(notice["body"], recipient["student_name"], institution),
                "channels": recipient["channels"],
            }
        )
    approval_reasons: list[str] = []
    if counts["to_send"] > LARGE_AUDIENCE:
        approval_reasons.append(f"More than {LARGE_AUDIENCE} recipients")
    if notice["urgency"] == "urgent":
        approval_reasons.append("Urgent messages need a second person")
    return {
        "notice_id": str(notice["id"]),
        "topic": notice["topic"],
        "urgency": notice["urgency"],
        "template": _template_out(template) if template is not None else None,
        "counts": counts,
        "to_send": counts["to_send"],
        "not_sent": counts["not_sent"],
        "students_portal": counts["students"],
        "not_sent_list": evaluation["not_sent"],
        "samples": samples,
        "needs_approval": bool(approval_reasons),
        "approval_reasons": approval_reasons,
        "message": f"{counts['to_send']} to send, {counts['not_sent']} not sent.",
    }


def _notice_out(row, preview: dict | None = None) -> dict:
    return {
        "id": str(row["id"]),
        "topic": row["topic"],
        "template_id": str(row["template_id"]) if row["template_id"] else None,
        "template_code": row["template_code"],
        "template_version": row["template_version"],
        "language": row["language"],
        "title": row["title"],
        "body": row["body"],
        "urgency": row["urgency"],
        "audience": row["audience"] or {},
        "status": row["status"],
        "preview": preview if preview is not None else row["preview"],
        "is_summary": bool(row["is_summary"]),
        "requested_by": str(row["requested_by"]) if row["requested_by"] else None,
        "approved_by": str(row["approved_by"]) if row["approved_by"] else None,
        "approved_at": _iso(row["approved_at"]),
        "scheduled_for": _iso(row["scheduled_for"]),
        "sent_at": _iso(row["sent_at"]),
        "created_at": _iso(row["created_at"]),
        "version": int(row["version"]),
    }


@router.post("/notices", status_code=201)
def create_notice(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    allowed = {"topic", "template_id", "urgency", "audience"}
    for key in payload:
        if key not in allowed:
            errors[key] = "Unknown field."
    topic = str(payload.get("topic") or "").strip()
    template_id = str(payload.get("template_id") or "").strip()
    if not topic:
        errors["topic"] = "Choose a topic."
    if not template_id:
        errors["template_id"] = "Choose an approved template."
    urgency = str(payload.get("urgency") or "normal").lower()
    if urgency not in ("normal", "urgent"):
        errors["urgency"] = "Choose normal or urgent."
    audience = payload.get("audience")
    if not isinstance(audience, dict):
        errors["audience"] = "Choose who receives this notice."
    else:
        extra = set(audience.keys()) - {"section_id", "programme_id", "intake_id", "student_ids"}
        for key in extra:
            errors[f"audience.{key}"] = "Unknown field."
        if not any(audience.get(k) for k in ("section_id", "programme_id", "intake_id", "student_ids")):
            errors["audience"] = "Choose a section, programme, intake or students."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    with app_connection(user.organization_id) as conn:
        if not conn.execute("SELECT 1 FROM notice_topic WHERE code = %s AND is_active", (topic,)).fetchone():
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"topic": "Topic not found."})
        tid = _uuid_path(template_id, "Template")
        template = conn.execute("SELECT * FROM notice_template WHERE id = %s", (tid,)).fetchone()
        if template is None:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"template_id": "Template not found."})
        if template["status"] != "approved":
            raise AppError(422, "TEMPLATE_NOT_APPROVED", "This template is not approved. Choose an approved template.", fields={"template_id": "not approved"})
        if template["topic"] != topic:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"template_id": "Template is for another topic."})
        clean_audience = {k: v for k, v in audience.items() if v}
        row = conn.execute(
            "INSERT INTO notice (organization_id, topic, template_id, template_code, template_version, language, title, body, "
            "urgency, audience, requested_by, created_by, updated_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s) RETURNING *",
            (
                user.organization_id, topic, tid, str(template["code"]), int(template["version_no"]),
                template["language"], template["title"], template["body"], urgency,
                json.dumps(clean_audience), user.user_id, user.user_id, user.user_id,
            ),
        ).fetchone()
        _audit(conn, user, request, "parentconnect.notice.created", "notice", row["id"], f"Prepared notice {row['title']} ({topic}, {urgency})")
    return {"item": _notice_out(row), "message": "Notice draft saved. Open the preview to see who receives it."}


def _notice_row(conn, notice_id: str):
    row = conn.execute("SELECT * FROM notice WHERE id = %s", (notice_id,)).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Notice not found.")
    return row


@router.post("/notices/{notice_id}/preview")
def preview_notice(
    notice_id: str,
    request: Request,
    user: CurrentUser = Depends(staff_read()),
) -> dict:
    nid = _uuid_path(notice_id, "Notice")
    with app_connection(user.organization_id) as conn:
        row = _notice_row(conn, nid)
        if row["status"] not in ("draft", "awaiting_approval"):
            raise AppError(409, "INVALID_STATE", "This notice is already queued or sent.")
        org = conn.execute("SELECT name FROM organization WHERE id = %s", (user.organization_id,)).fetchone()
        preview = _preview_payload(conn, user.organization_id, row, org["name"] if org else "the institution")
        conn.execute(
            "UPDATE notice SET preview = %s::jsonb, version = version + 1, updated_by = %s WHERE id = %s",
            (json.dumps(preview, default=str), user.user_id, nid),
        )
        _audit(
            conn, user, request, "parentconnect.notice.previewed", "notice", nid,
            f"Preview for {row['title']}: {preview['to_send']} to send, {preview['not_sent']} not sent",
            {"counts": preview["counts"]},
        )
    return preview


def _recent_normal_count(conn, guardian_id: str, now: datetime) -> int:
    return int(
        conn.execute(
            "SELECT count(DISTINCT d.notice_id) AS n FROM notice_delivery d JOIN notice n ON n.id = d.notice_id "
            "WHERE d.guardian_id = %s AND n.urgency = 'normal' AND n.is_summary = false "
            "AND n.status IN ('queued', 'sending', 'sent', 'partially_sent') "
            "AND d.status NOT IN ('combined_summary', 'cancelled') AND n.created_at >= %s",
            (guardian_id, now - timedelta(days=7)),
        ).fetchone()["n"]
    )


def _summary_notice(conn, org_id: str, guardian, now: datetime):
    """One summary notice per guardian per week for messages above the weekly limit."""
    existing = conn.execute(
        "SELECT * FROM notice WHERE organization_id = %s AND is_summary AND audience->>'guardian_id' = %s "
        "AND created_at >= %s ORDER BY created_at DESC LIMIT 1",
        (org_id, str(guardian["id"]), now - timedelta(days=7)),
    ).fetchone()
    if existing is not None:
        return existing
    body = "You have more than 3 updates this week. Please sign in to the parent portal to read them."
    return conn.execute(
        "INSERT INTO notice (organization_id, topic, language, title, body, urgency, audience, status, is_summary, sent_at) "
        "VALUES (%s, 'general', 'en', 'Your weekly summary', %s, 'normal', %s::jsonb, 'sent', true, %s) RETURNING *",
        (org_id, body, json.dumps({"guardian_id": str(guardian["id"]), "student_id": str(guardian.get("student_id")) if guardian.get("student_id") else None}), now),
    ).fetchone()


def _queue_notice(conn, org_id: str, notice, institution: str, user: CurrentUser | None, now: datetime) -> dict:
    """Create deliveries for a notice. Consent and links are checked again here."""
    evaluation = _evaluate_notice(conn, org_id, notice)
    topic_row = conn.execute("SELECT * FROM notice_topic WHERE code = %s", (notice["topic"],)).fetchone()
    topic_name = topic_row["name"] if topic_row else notice["topic"]
    urgent = notice["urgency"] == "urgent"
    send_at = quiet_hours_send_at(now, notice["urgency"])
    counts = {"portal": 0, "email_queued": 0, "email_skipped": 0, "combined": 0, "students_portal": 0}
    template_code = notice["template_code"]
    language = notice["language"]

    # Every student in the audience sees the notice in their own portal (PRD 6.3 D).
    for student in evaluation["students_detail"]:
        text = render_body(notice["body"], student["full_name"], institution)
        conn.execute(
            "INSERT INTO notice_delivery (organization_id, notice_id, student_id, recipient_type, channel, recipient_user_id, "
            "language, title, body, status, scheduled_for, sent_at) "
            "VALUES (%s, %s, %s, 'student', 'portal', %s, %s, %s, %s, 'sent', %s, %s) "
            "ON CONFLICT (notice_id, recipient_type, student_id, guardian_key, channel) DO NOTHING",
            (org_id, notice["id"], student["student_id"], student["user_id"], language, notice["title"], text, send_at, now),
        )
        counts["students_portal"] += 1

    for recipient in evaluation["send"]:
        guardian = conn.execute("SELECT * FROM guardian WHERE id = %s", (recipient["guardian_id"],)).fetchone()
        text = render_body(notice["body"], recipient["student_name"], institution)
        # Weekly limit for normal notices: 3 a week, more go into one summary.
        combined = False
        if not urgent and not notice["is_summary"]:
            recent = _recent_normal_count(conn, recipient["guardian_id"], now)
            combined = not weekly_allows(recent)
        if combined:
            summary = _summary_notice(conn, org_id, guardian, now)
            summary_text = render_body(summary["body"], recipient["student_name"], institution)
            conn.execute(
                "INSERT INTO notice_delivery (organization_id, notice_id, student_id, guardian_id, recipient_type, channel, recipient_user_id, "
                "language, title, body, status, scheduled_for, sent_at) "
                "VALUES (%s, %s, %s, %s, 'guardian', 'portal', %s, %s, %s, %s, 'sent', %s, %s) "
                "ON CONFLICT (notice_id, recipient_type, student_id, guardian_key, channel) DO NOTHING",
                (org_id, summary["id"], recipient["student_id"], recipient["guardian_id"], guardian["user_id"], language,
                 summary["title"], summary_text, send_at, now),
            )
            if guardian["email"]:
                conn.execute(
                    "INSERT INTO notice_delivery (organization_id, notice_id, student_id, guardian_id, recipient_type, channel, recipient_email, "
                    "recipient_user_id, language, title, body, status, scheduled_for) "
                    "VALUES (%s, %s, %s, %s, 'guardian', 'email', %s, %s, %s, %s, %s, 'scheduled', %s) "
                    "ON CONFLICT (notice_id, recipient_type, student_id, guardian_key, channel) DO NOTHING",
                    (org_id, summary["id"], recipient["student_id"], recipient["guardian_id"], guardian["email"], guardian["user_id"],
                     language, summary["title"], summary_text, send_at),
                )
            conn.execute(
                "INSERT INTO notice_delivery (organization_id, notice_id, student_id, guardian_id, recipient_type, channel, recipient_email, "
                "recipient_user_id, language, title, body, status, reason, scheduled_for) "
                "VALUES (%s, %s, %s, %s, 'guardian', 'email', %s, %s, %s, %s, %s, 'combined_summary', %s, %s) "
                "ON CONFLICT (notice_id, recipient_type, student_id, guardian_key, channel) DO NOTHING",
                (org_id, notice["id"], recipient["student_id"], recipient["guardian_id"], guardian["email"], guardian["user_id"],
                 language, notice["title"], text, "Weekly limit of 3 normal messages reached. Combined into one summary.", send_at),
            )
            counts["combined"] += 1
            continue
        if guardian["user_id"]:
            conn.execute(
                "INSERT INTO notice_delivery (organization_id, notice_id, student_id, guardian_id, recipient_type, channel, recipient_user_id, "
                "language, title, body, status, scheduled_for, sent_at) "
                "VALUES (%s, %s, %s, %s, 'guardian', 'portal', %s, %s, %s, %s, 'sent', %s, %s) "
                "ON CONFLICT (notice_id, recipient_type, student_id, guardian_key, channel) DO NOTHING",
                (org_id, notice["id"], recipient["student_id"], recipient["guardian_id"], guardian["user_id"], language,
                 notice["title"], text, send_at, now),
            )
            counts["portal"] += 1
        if guardian["email"]:
            conn.execute(
                "INSERT INTO notice_delivery (organization_id, notice_id, student_id, guardian_id, recipient_type, channel, recipient_email, "
                "recipient_user_id, language, title, body, status, scheduled_for) "
                "VALUES (%s, %s, %s, %s, 'guardian', 'email', %s, %s, %s, %s, %s, 'scheduled', %s) "
                "ON CONFLICT (notice_id, recipient_type, student_id, guardian_key, channel) DO NOTHING",
                (org_id, notice["id"], recipient["student_id"], recipient["guardian_id"], guardian["email"], guardian["user_id"],
                 language, notice["title"], text, send_at),
            )
            counts["email_queued"] += 1
        else:
            conn.execute(
                "INSERT INTO notice_delivery (organization_id, notice_id, student_id, guardian_id, recipient_type, channel, "
                "recipient_user_id, language, title, body, status, reason, scheduled_for) "
                "VALUES (%s, %s, %s, %s, 'guardian', 'email', %s, %s, %s, %s, 'skipped_no_channel', %s, %s) "
                "ON CONFLICT (notice_id, recipient_type, student_id, guardian_key, channel) DO NOTHING",
                (org_id, notice["id"], recipient["student_id"], recipient["guardian_id"], guardian["user_id"], language,
                 notice["title"], text, "No email address.", send_at),
            )
            counts["email_skipped"] += 1

    for item in evaluation["not_sent"]:
        conn.execute(
            "INSERT INTO notice_delivery (organization_id, notice_id, student_id, guardian_id, recipient_type, channel, language, title, body, "
            "status, reason, scheduled_for) "
            "VALUES (%s, %s, %s, %s, 'guardian', 'email', %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (notice_id, recipient_type, student_id, guardian_key, channel) DO NOTHING",
            (
                org_id, notice["id"], item["student_id"], item["guardian_id"], language, notice["title"], notice["body"],
                SKIP_STATUS.get(item["reason"], "cancelled"), item["reason_text"], send_at,
            ),
        )

    has_pending = conn.execute(
        "SELECT 1 FROM notice_delivery WHERE notice_id = %s AND status IN ('pending', 'scheduled') LIMIT 1", (notice["id"],)
    ).fetchone() is not None
    new_status = "queued" if has_pending else "sent"
    updated = conn.execute(
        "UPDATE notice SET status = %s, scheduled_for = %s, sent_at = CASE WHEN %s = 'sent' THEN %s ELSE sent_at END, "
        "approved_by = COALESCE(approved_by, CASE WHEN %s THEN %s ELSE approved_by END), approved_at = COALESCE(approved_at, CASE WHEN %s THEN %s ELSE approved_at END), "
        "version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
        (
            new_status, send_at, new_status, now,
            urgent, user.user_id if user else None,
            urgent, now,
            user.user_id if user else None, notice["id"],
        ),
    ).fetchone()
    preview = notice["preview"]
    return {
        "notice": _notice_out(updated, preview),
        "counts": counts,
        "scheduled_for": _iso(send_at),
        "quiet_hours": send_at > now,
    }


@router.post("/notices/{notice_id}/send")
def send_notice(
    notice_id: str,
    request: Request,
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    nid = _uuid_path(notice_id, "Notice")
    with app_connection(user.organization_id) as conn:
        row = _notice_row(conn, nid)
        if row["status"] not in ("draft", "awaiting_approval"):
            raise AppError(409, "INVALID_STATE", "This notice is already queued or sent.")
        org = conn.execute("SELECT name FROM organization WHERE id = %s", (user.organization_id,)).fetchone()
        institution = org["name"] if org else "the institution"
        preview = _preview_payload(conn, user.organization_id, row, institution)
        row = conn.execute("UPDATE notice SET preview = %s::jsonb WHERE id = %s RETURNING *", (json.dumps(preview, default=str), nid)).fetchone()
        if preview["needs_approval"] and row["approved_by"] is None:
            updated = conn.execute(
                "UPDATE notice SET status = 'awaiting_approval', version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
                (user.user_id, nid),
            ).fetchone()
            _audit(
                conn, user, request, "parentconnect.notice.awaiting_approval", "notice", nid,
                f"Notice needs approval: {', '.join(preview['approval_reasons'])}", {"to_send": preview["to_send"]},
            )
            return {
                "item": _notice_out(updated, preview),
                "status": "awaiting_approval",
                "needs_approval": True,
                "approval_reasons": preview["approval_reasons"],
                "message": f"This notice goes to {preview['to_send']} people and needs the registrar's approval.",
            }
        result = _queue_notice(conn, user.organization_id, row, institution, user, _now())
        _audit(
            conn, user, request, "parentconnect.notice.queued", "notice", nid,
            f"Queued {row['title']}: {result['counts']['email_queued']} emails, {result['counts']['portal']} portal, {result['counts']['combined']} combined",
            {"counts": result["counts"], "scheduled_for": result["scheduled_for"]},
        )
    message = f"Notice queued for {result['counts']['email_queued'] + result['counts']['portal']} guardians."
    if result["quiet_hours"]:
        message += f" Quiet hours: it will be sent at {result['scheduled_for'][11:16]} next morning."
    return {
        "item": result["notice"],
        "status": result["notice"]["status"],
        "counts": result["counts"],
        "scheduled_for": result["scheduled_for"],
        "quiet_hours": result["quiet_hours"],
        "message": message,
    }


@router.post("/notices/{notice_id}/approve")
def approve_notice(
    notice_id: str,
    request: Request,
    user: CurrentUser = Depends(registrar()),
) -> dict:
    nid = _uuid_path(notice_id, "Notice")
    with app_connection(user.organization_id) as conn:
        row = _notice_row(conn, nid)
        if row["status"] != "awaiting_approval":
            raise AppError(409, "INVALID_STATE", "Only a notice that is waiting for approval can be approved.")
        if row["requested_by"] is not None and str(row["requested_by"]) == str(user.user_id):
            raise AppError(403, "SELF_APPROVAL", "You prepared this notice. Another person must approve it.")
        org = conn.execute("SELECT name FROM organization WHERE id = %s", (user.organization_id,)).fetchone()
        institution = org["name"] if org else "the institution"
        approved = conn.execute(
            "UPDATE notice SET approved_by = %s, approved_at = now(), version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
            (user.user_id, user.user_id, nid),
        ).fetchone()
        result = _queue_notice(conn, user.organization_id, approved, institution, user, _now())
        _audit(conn, user, request, "parentconnect.notice.approved", "notice", nid, f"Approved and queued notice {row['title']}", {"counts": result["counts"]})
    return {
        "item": result["notice"],
        "status": result["notice"]["status"],
        "counts": result["counts"],
        "scheduled_for": result["scheduled_for"],
        "message": "Notice approved and queued.",
    }


@router.get("/notices")
def list_notices(status: str | None = None, topic: str | None = None, user: CurrentUser = Depends(staff_read())) -> dict:
    with app_connection(user.organization_id) as conn:
        where = "organization_id = %s AND is_summary = false"
        args: list[Any] = [user.organization_id]
        if status:
            where += " AND status = %s"
            args.append(status)
        if topic:
            where += " AND topic = %s"
            args.append(topic)
        rows = conn.execute(f"SELECT * FROM notice WHERE {where} ORDER BY created_at DESC, id DESC LIMIT 100", args).fetchall()
        out = []
        for r in rows:
            counts = conn.execute(
                "SELECT status, count(*) AS n FROM notice_delivery WHERE notice_id = %s GROUP BY status", (r["id"],)
            ).fetchall()
            out.append({**_notice_out(r, r["preview"]), "delivery_counts": {row["status"]: int(row["n"]) for row in counts}})
    return {"items": out}


@router.get("/notices/{notice_id}")
def get_notice(notice_id: str, user: CurrentUser = Depends(staff_read())) -> dict:
    nid = _uuid_path(notice_id, "Notice")
    with app_connection(user.organization_id) as conn:
        row = _notice_row(conn, nid)
        deliveries = conn.execute(
            "SELECT d.*, s.full_name AS student_name, s.student_no, g.full_name AS guardian_name "
            "FROM notice_delivery d JOIN student s ON s.id = d.student_id LEFT JOIN guardian g ON g.id = d.guardian_id "
            "WHERE d.notice_id = %s ORDER BY d.recipient_type, s.full_name, d.channel",
            (nid,),
        ).fetchall()
    items = [
        {
            "id": str(d["id"]),
            "student_id": str(d["student_id"]),
            "student_name": d["student_name"],
            "student_no": d["student_no"],
            "guardian_id": str(d["guardian_id"]) if d["guardian_id"] else None,
            "guardian_name": d["guardian_name"],
            "recipient_type": d["recipient_type"],
            "channel": d["channel"],
            "contact_masked": mask_email(str(d["recipient_email"])) if d["recipient_email"] else "",
            "language": d["language"],
            "title": d["title"],
            "status": d["status"],
            "reason": d["reason"],
            "scheduled_for": _iso(d["scheduled_for"]),
            "sent_at": _iso(d["sent_at"]),
            "attempts": int(d["attempts"]),
        }
        for d in deliveries
    ]
    summary: dict[str, int] = defaultdict(int)
    for item in items:
        summary[item["status"]] += 1
    return {"item": _notice_out(row, row["preview"]), "deliveries": items, "delivery_counts": dict(sorted(summary.items()))}


@router.get("/notices.csv")
def notices_csv(notice_id: str | None = None, user: CurrentUser = Depends(staff_read())) -> Response:
    """Delivery report with masked contacts (PRD 6.3 H)."""
    with app_connection(user.organization_id) as conn:
        where = "d.organization_id = %s"
        args: list[Any] = [user.organization_id]
        if notice_id:
            where += " AND d.notice_id = %s"
            args.append(_uuid_path(notice_id, "Notice"))
        rows = conn.execute(
            "SELECT n.topic, n.title AS notice_title, s.student_no, s.full_name AS student_name, d.recipient_type, "
            "g.full_name AS guardian_name, d.channel, d.recipient_email, d.status, d.reason, d.scheduled_for, d.sent_at "
            "FROM notice_delivery d JOIN notice n ON n.id = d.notice_id JOIN student s ON s.id = d.student_id "
            "LEFT JOIN guardian g ON g.id = d.guardian_id "
            f"WHERE {where} ORDER BY n.created_at DESC, s.full_name LIMIT 5000",
            args,
        ).fetchall()
        _audit(
            conn, user, None, "parentconnect.delivery_report.exported", "notice", notice_id,
            "Exported the delivery report with masked contacts", {"rows": len(rows)},
        )
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["topic", "notice", "student_no", "student", "recipient_type", "guardian", "channel", "contact_masked", "status", "reason", "scheduled_for", "sent_at"])
    for r in rows:
        contact = mask_email(str(r["recipient_email"])) if r["recipient_email"] else ""
        writer.writerow(
            [
                r["topic"], r["notice_title"], r["student_no"], r["student_name"], r["recipient_type"],
                r["guardian_name"] or "", r["channel"], contact, r["status"], r["reason"] or "",
                _iso(r["scheduled_for"]) or "", _iso(r["sent_at"]) or "",
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="parentconnect_deliveries.csv"'},
    )


# ---------- worker: birthday pause and send ----------


def apply_birthday_pauses(conn, today: date | None = None, org_id: str | None = None) -> int:
    """On the student's 18th birthday, guardian access is paused (PRD 6.3 G)."""
    today = today or date.today()
    args: list[Any] = [today]
    where = ""
    if org_id:
        where = " AND l.organization_id = %s"
        args.append(org_id)
    rows = conn.execute(
        "UPDATE guardian_link l SET status = 'paused', paused_at = now(), pause_reason = 'Student turned 18', "
        "version = l.version + 1 "
        "FROM student s WHERE s.id = l.student_id AND l.status = 'verified' "
        "AND s.date_of_birth IS NOT NULL AND (s.date_of_birth + interval '18 years') <= %s" + where + " "
        "RETURNING l.id, l.organization_id, l.student_id, l.guardian_id",
        args,
    ).fetchall()
    for r in rows:
        conn.execute(
            "INSERT INTO audit_event (organization_id, actor_role, action, entity_type, entity_id, summary, data) "
            "VALUES (%s, 'system', 'parentconnect.link.paused', 'guardian_link', %s, %s, %s::jsonb)",
            (
                r["organization_id"], r["id"],
                "Guardian access paused: the student turned 18",
                json.dumps({"student_id": str(r["student_id"]), "guardian_id": str(r["guardian_id"])}),
            ),
        )
    return len(rows)


def _latest_consent_granted(conn, link_id: str, topic: str) -> bool:
    row = conn.execute(
        "SELECT granted FROM guardian_consent WHERE link_id = %s AND topic = %s ORDER BY created_at DESC, id DESC LIMIT 1",
        (link_id, topic),
    ).fetchone()
    return bool(row["granted"]) if row else False


def _recompute_notice_status(conn, notice_id: str, now: datetime) -> None:
    rows = conn.execute(
        "SELECT status, attempts, count(*) AS n FROM notice_delivery WHERE notice_id = %s GROUP BY status, attempts", (notice_id,)
    ).fetchall()
    counts: dict[str, int] = {}
    pending = 0
    delayed_final = 0
    for r in rows:
        n = int(r["n"])
        counts[r["status"]] = counts.get(r["status"], 0) + n
        if r["status"] in ("pending", "scheduled"):
            pending += n
        elif r["status"] == "email_delayed":
            if int(r["attempts"]) < 3:
                pending += n  # provider down: the email retries
            else:
                delayed_final += n
    skipped = sum(v for k, v in counts.items() if k.startswith("skipped") or k in ("cancelled", "combined_summary"))
    if pending and not (counts.get("sent", 0) or delayed_final or skipped):
        status = "queued"
    elif pending:
        status = "sending"
    elif skipped or delayed_final:
        status = "partially_sent"
    else:
        status = "sent"
    conn.execute(
        "UPDATE notice SET status = %s, sent_at = CASE WHEN %s IN ('sent', 'partially_sent') THEN COALESCE(sent_at, %s) ELSE sent_at END, "
        "version = version + 1 WHERE id = %s AND is_summary = false",
        (status, status, now, notice_id),
    )


def send_notices(now: datetime | None = None, org_id: str | None = None, limit: int = 200) -> dict:
    """Worker: send queued emails. Re-check link and consent just before each one (AC2)."""
    now = now or _now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    result = {"processed": 0, "sent": 0, "skipped": 0, "delayed": 0, "paused_links": 0}
    with connection() as conn:
        result["paused_links"] = apply_birthday_pauses(conn, today=now.date(), org_id=org_id)
        args: list[Any] = [now]
        org_filter = ""
        if org_id:
            org_filter = " AND d.organization_id = %s"
            args.append(org_id)
        args.append(limit)
        rows = conn.execute(
            "SELECT d.*, n.topic, n.urgency, n.is_summary, n.organization_id AS notice_org "
            "FROM notice_delivery d JOIN notice n ON n.id = d.notice_id "
            "WHERE (d.status IN ('pending', 'scheduled') OR (d.status = 'email_delayed' AND d.attempts < 3)) "
            "AND d.channel = 'email' AND d.scheduled_for <= %s AND n.status IN ('queued', 'sending')" + org_filter + " "
            "ORDER BY d.scheduled_for, d.id LIMIT %s FOR UPDATE OF d SKIP LOCKED",
            args,
        ).fetchall()
        touched: set[str] = set()
        for d in rows:
            result["processed"] += 1
            touched.add(str(d["notice_id"]))
            status = None
            reason = None
            if d["guardian_id"] is None:
                status, reason = "skipped_no_channel", "No guardian contact."
            else:
                guardian = conn.execute("SELECT * FROM guardian WHERE id = %s", (d["guardian_id"],)).fetchone()
                link = conn.execute(
                    "SELECT * FROM guardian_link WHERE guardian_id = %s AND student_id = %s",
                    (d["guardian_id"], d["student_id"]),
                ).fetchone()
                topic = conn.execute("SELECT legal_duty FROM notice_topic WHERE organization_id = %s AND code = %s", (d["notice_org"], d["topic"])).fetchone()
                legal_duty = bool(topic["legal_duty"]) if topic else False
                if guardian is None:
                    status, reason = "skipped_guardian_blocked", "Guardian not found."
                elif guardian["status"] == "blocked":
                    status, reason = "skipped_guardian_blocked", "Contact reported as wrong number."
                elif link is None or link["status"] in ("pending", "revoked"):
                    status, reason = "skipped_link_unverified", "Link is not verified."
                elif link["status"] == "paused":
                    status, reason = "skipped_link_paused", "Guardian access is paused (student is 18)."
                elif not legal_duty and not _latest_consent_granted(conn, str(link["id"]), d["topic"]):
                    status, reason = "skipped_consent", "Consent withdrawn before sending."
                elif not guardian["email"]:
                    status, reason = "skipped_no_channel", "No email address."
            if status is not None:
                conn.execute(
                    "UPDATE notice_delivery SET status = %s, reason = %s, version = version + 1, updated_at = now() WHERE id = %s",
                    (status, reason, d["id"]),
                )
                result["skipped"] += 1
                continue
            try:
                send_email(conn, str(d["notice_org"]), str(d["recipient_email"]), d["title"], d["body"], str(d["id"]))
                conn.execute(
                    "UPDATE notice_delivery SET status = 'sent', sent_at = %s, attempts = attempts + 1, reason = NULL, version = version + 1 WHERE id = %s",
                    (now, d["id"]),
                )
                result["sent"] += 1
            except MailDown:
                conn.execute(
                    "UPDATE notice_delivery SET status = 'email_delayed', attempts = attempts + 1, "
                    "reason = 'Email provider is down. The message stays in the portal and retries.', version = version + 1 WHERE id = %s",
                    (d["id"],),
                )
                result["delayed"] += 1
        for notice_id in touched:
            _recompute_notice_status(conn, notice_id, now)
    return result


# ---------- conversations (staff) ----------


def _assign_office(text: str) -> str:
    lowered = (text or "").lower()
    for office, words in OFFICE_KEYWORDS:
        if any(word in lowered for word in words):
            return office
    return "general"


def _message_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "sender": row["sender"],
        "body": row["body"],
        "created_at": _iso(row["created_at"]),
    }


def _conversation_out(row, messages: list | None = None) -> dict:
    out = {
        "id": str(row["id"]),
        "guardian_id": str(row["guardian_id"]),
        "guardian_name": row.get("guardian_name"),
        "student_id": str(row["student_id"]),
        "student_name": row.get("student_name"),
        "subject": row["subject"],
        "office": row["office"],
        "status": row["status"],
        "due_at": _iso(row["due_at"]),
        "overdue": False,
        "closed_at": _iso(row["closed_at"]),
        "created_at": _iso(row["created_at"]),
        "version": int(row["version"]),
    }
    if row.get("due_at") is not None:
        due = row["due_at"]
        if isinstance(due, datetime):
            if due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
            out["overdue"] = row["status"] != "closed" and due < _now()
    if messages is not None:
        out["messages"] = [_message_out(m) for m in messages]
    return out


@router.get("/conversations")
def list_conversations(
    office: str | None = None,
    status: str | None = None,
    user: CurrentUser = Depends(staff_read()),
) -> dict:
    with app_connection(user.organization_id) as conn:
        where = "c.organization_id = %s"
        args: list[Any] = [user.organization_id]
        if office:
            where += " AND c.office = %s"
            args.append(office)
        if status:
            where += " AND c.status = %s"
            args.append(status)
        rows = conn.execute(
            "SELECT c.*, g.full_name AS guardian_name, s.full_name AS student_name "
            "FROM conversation c JOIN guardian g ON g.id = c.guardian_id JOIN student s ON s.id = c.student_id "
            f"WHERE {where} ORDER BY CASE WHEN c.status = 'closed' THEN 1 ELSE 0 END, c.due_at, c.created_at DESC LIMIT 100",
            args,
        ).fetchall()
        out = []
        for r in rows:
            messages = conn.execute(
                "SELECT * FROM conversation_message WHERE conversation_id = %s ORDER BY created_at, id", (r["id"],)
            ).fetchall()
            out.append(_conversation_out(r, messages))
    return {"items": out}


@router.post("/conversations/{conversation_id}/reply")
def staff_reply(
    conversation_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    cid = _uuid_path(conversation_id, "Conversation")
    error = reply_error((payload or {}).get("body"))
    if error:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"body": error})
    body = str(payload.get("body")).strip()
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM conversation WHERE id = %s FOR UPDATE", (cid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Conversation not found.")
        if row["status"] == "closed":
            raise AppError(409, "CLOSED", "This conversation is closed.")
        msg = conn.execute(
            "INSERT INTO conversation_message (organization_id, conversation_id, sender, body, created_by) "
            "VALUES (%s, %s, 'staff', %s, %s) RETURNING *",
            (user.organization_id, cid, body, user.user_id),
        ).fetchone()
        conn.execute(
            "UPDATE conversation SET status = 'answered', version = version + 1, updated_by = %s WHERE id = %s",
            (user.user_id, cid),
        )
        _audit(conn, user, request, "parentconnect.conversation.replied", "conversation", cid, "Replied to a guardian conversation")
    return {"item": _message_out(msg), "message": "Reply saved."}


@router.post("/conversations/{conversation_id}/close")
def close_conversation(
    conversation_id: str,
    request: Request,
    user: CurrentUser = Depends(staff_write()),
) -> dict:
    cid = _uuid_path(conversation_id, "Conversation")
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM conversation WHERE id = %s FOR UPDATE", (cid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Conversation not found.")
        if row["status"] == "closed":
            raise AppError(409, "CLOSED", "This conversation is already closed.")
        conn.execute(
            "UPDATE conversation SET status = 'closed', closed_at = now(), version = version + 1, updated_by = %s WHERE id = %s",
            (user.user_id, cid),
        )
        _audit(conn, user, request, "parentconnect.conversation.closed", "conversation", cid, "Closed a guardian conversation")
    return {"message": "Conversation closed."}


# ---------- guardian portal (CI-S6) ----------


def _own_guardian(conn, user: CurrentUser):
    row = conn.execute("SELECT * FROM guardian WHERE user_id = %s ORDER BY id LIMIT 1", (user.user_id,)).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Your account is not linked to a guardian record.")
    return row


def _portal_children(conn, org_id: str, guardian) -> list[dict]:
    rows = conn.execute(
        "SELECT l.id AS link_id, l.status AS link_status, s.id AS student_id, s.full_name, s.student_no, "
        "s.section_id, s.programme_id, sec.name AS section_name, p.code AS programme_code "
        "FROM guardian_link l JOIN student s ON s.id = l.student_id "
        "LEFT JOIN section sec ON sec.id = s.section_id JOIN programme p ON p.id = s.programme_id "
        "WHERE l.organization_id = %s AND l.guardian_id = %s AND l.status IN ('verified', 'paused') "
        "AND s.status = 'enrolled' ORDER BY s.full_name, s.id",
        (org_id, guardian["id"]),
    ).fetchall()
    return [
        {
            "link_id": str(r["link_id"]),
            "link_status": r["link_status"],
            "paused": r["link_status"] == "paused",
            "student_id": str(r["student_id"]),
            "full_name": r["full_name"],
            "student_no": r["student_no"],
            "section_id": str(r["section_id"]) if r["section_id"] else None,
            "section_name": r["section_name"],
            "programme_code": str(r["programme_code"]),
        }
        for r in rows
    ]


def _portal_fees(conn, org_id: str, student_id: str) -> dict | None:
    plan = conn.execute(
        "SELECT * FROM fee_plan WHERE organization_id = %s AND student_id = %s ORDER BY created_at DESC LIMIT 1",
        (org_id, student_id),
    ).fetchone()
    if plan is None:
        return None
    instalments = conn.execute(
        "SELECT * FROM fee_plan_instalment WHERE fee_plan_id = %s ORDER BY sequence", (plan["id"],)
    ).fetchall()
    paid = sum(int(i["paid_paise"]) + int(i["waived_paise"]) for i in instalments)
    total = int(plan["total_paise"])
    next_due = next((i for i in instalments if i["status"] != "paid"), None)
    bank = conn.execute(
        "SELECT * FROM bank_account WHERE organization_id = %s AND is_active ORDER BY created_at LIMIT 1", (org_id,)
    ).fetchone()
    student = conn.execute("SELECT student_no, application_id, full_name FROM student WHERE id = %s", (student_id,)).fetchone()
    app_row = conn.execute("SELECT application_no FROM application WHERE id = %s", (student["application_id"],)).fetchone() if student else None
    return {
        "plan_id": str(plan["id"]),
        "name": plan["name"],
        "currency": plan["currency"],
        "total_paise": total,
        "paid_paise": paid,
        "outstanding_paise": max(0, total - paid),
        "instalments": [
            {
                "sequence": int(i["sequence"]),
                "label": i["label"],
                "amount_paise": int(i["amount_paise"]),
                "paid_paise": int(i["paid_paise"]),
                "waived_paise": int(i["waived_paise"]),
                "due_on": _iso(i["due_on"]),
                "status": i["status"],
            }
            for i in instalments
        ],
        "next_due": {
            "sequence": int(next_due["sequence"]),
            "label": next_due["label"],
            "amount_paise": int(next_due["amount_paise"]) - int(next_due["paid_paise"]) - int(next_due["waived_paise"]),
            "due_on": _iso(next_due["due_on"]),
        }
        if next_due is not None
        else None,
        "pay_online": False,
        "pay_note": "Online payment comes later. Pay by bank transfer and use your reference.",
        "payment_instructions": {
            "bank_name": bank["bank_name"] if bank else None,
            "account_name": bank["name"] if bank else None,
            "account_number": bank["account_number"] if bank else None,
            "reference": app_row["application_no"] if app_row else (student["student_no"] if student else None),
            "amount_note": "Use the due amount shown here.",
        },
    }


def _portal_receipts(conn, org_id: str, student_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM receipt WHERE organization_id = %s AND student_id = %s ORDER BY issued_on DESC, created_at DESC",
        (org_id, student_id),
    ).fetchall()
    return [
        {
            "id": str(r["id"]),
            "receipt_no": r["receipt_no"],
            "amount_paise": int(r["amount_paise"]),
            "issued_on": _iso(r["issued_on"]),
            "url": f"/api/v1/parentconnect/portal/receipts/{r['id']}/pdf",
        }
        for r in rows
    ]


def _portal_timetable(conn, org_id: str, section_id: str | None) -> list[dict]:
    if not section_id:
        return []
    from .timetable import _meeting_dicts, _published_for, _snapshot
    from .timetable_engine import slot_label

    published = _published_for(conn, org_id)
    if published is None:
        return []
    snap = _snapshot(conn, org_id, str(published["term_id"]))
    meetings = _meeting_dicts(conn, org_id, str(published["id"]), section_id=section_id)
    out = []
    for m in meetings:
        slot = snap["slots"].get(m["slot_ids"][0]) or {}
        out.append(
            {
                "course_code": m["course_code"],
                "course_name": m["course_name"],
                "day_of_week": int(slot.get("day_of_week", 0)),
                "day_name": slot.get("day_name"),
                "start_time": slot.get("start_time"),
                "end_time": snap["slots"].get(m["slot_ids"][-1], {}).get("end_time"),
                "slot_label": slot_label(snap, m["slot_ids"][0]),
                "room_name": m["room_name"],
                "teacher_name": m["teacher_name"],
                "group": m["group"],
            }
        )
    out.sort(key=lambda x: (x["day_of_week"], x["start_time"] or ""))
    return out


def _portal_notices(conn, org_id: str, guardian_id: str, student_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT d.*, n.topic, n.created_at AS notice_created_at FROM notice_delivery d JOIN notice n ON n.id = d.notice_id "
        "WHERE d.organization_id = %s AND d.guardian_id = %s AND d.student_id = %s AND d.channel = 'portal' "
        "AND n.status IN ('queued', 'sending', 'sent', 'partially_sent') AND d.status NOT IN ('cancelled', 'combined_summary') "
        "ORDER BY n.created_at DESC, d.id DESC LIMIT 30",
        (org_id, guardian_id, student_id),
    ).fetchall()
    return [
        {
            "notice_id": str(r["notice_id"]),
            "topic": r["topic"],
            "title": r["title"],
            "body": r["body"],
            "status": r["status"],
            "created_at": _iso(r["notice_created_at"]),
        }
        for r in rows
    ]


def _portal_consents(conn, org_id: str, link_id: str) -> list[dict]:
    topics = conn.execute("SELECT code, name, description FROM notice_topic WHERE is_active ORDER BY legal_duty, lower(name)").fetchall()
    latest = {c["topic"]: c["granted"] for c in _latest_consents(conn, [link_id])}
    return [
        {
            "topic": str(t["code"]),
            "name": t["name"],
            "description": t["description"],
            "granted": bool(latest.get(str(t["code"]), False)),
        }
        for t in topics
    ]


@router.get("/portal")
def guardian_portal(
    student_id: str | None = None,
    user: CurrentUser = Depends(portal_user()),
) -> dict:
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        guardian = _own_guardian(conn, user)
        apply_birthday_pauses(conn, org_id=org_id)
        children = _portal_children(conn, org_id, guardian)
        if not children:
            return {
                "guardian": _guardian_out(guardian),
                "children": [],
                "student": None,
                "cards": None,
                "consents": [],
                "languages": {"en": "English", "hi": "Hindi"},
                "reply_max_chars": REPLY_MAX_CHARS,
                "message": "No linked students yet. Please contact the office.",
            }
        chosen = None
        if student_id:
            sid = _uuid_path(student_id, "Student")
            chosen = next((c for c in children if c["student_id"] == sid), None)
            if chosen is None:
                # AC3: another student's page returns 404.
                raise AppError(404, "NOT_FOUND", "Student not found.")
        else:
            chosen = children[0]
        base: dict[str, Any] = {
            "guardian": _guardian_out(guardian),
            "children": children,
            "student": chosen,
            "cards": None,
            "consents": [],
            "languages": {"en": "English", "hi": "Hindi"},
            "reply_max_chars": REPLY_MAX_CHARS,
            "message": None,
        }
        if chosen["paused"]:
            base["message"] = "Access is paused because the student is 18. The student can choose what to share."
            return base
        cards_error = None
        try:
            fees = _portal_fees(conn, org_id, chosen["student_id"])
        except Exception:  # noqa: BLE001 - the portal keeps working without fees
            fees = None
            cards_error = "We cannot show fees at the moment. Please try again later"
        base["cards"] = {
            "fees": fees,
            "fees_error": cards_error,
            "receipts": _portal_receipts(conn, org_id, chosen["student_id"]),
            "timetable": _portal_timetable(conn, org_id, chosen["section_id"]),
            "notices": _portal_notices(conn, org_id, str(guardian["id"]), chosen["student_id"]),
        }
        base["consents"] = _portal_consents(conn, org_id, chosen["link_id"])
        base["message"] = None if base["cards"]["notices"] else "No new messages"
        return base


def _portal_link(conn, org_id: str, guardian, student_id: str):
    sid = _uuid_path(student_id, "Student")
    row = conn.execute(
        "SELECT l.*, s.full_name, s.date_of_birth FROM guardian_link l JOIN student s ON s.id = l.student_id "
        "WHERE l.organization_id = %s AND l.guardian_id = %s AND l.student_id = %s AND l.status IN ('verified', 'paused')",
        (org_id, guardian["id"], sid),
    ).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Student not found.")
    return row


@router.post("/portal/consent")
def portal_set_consent(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(portal_user()),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    topic = str(payload.get("topic") or "").strip()
    granted = payload.get("granted")
    student_id = str(payload.get("student_id") or "").strip()
    if not student_id:
        errors["student_id"] = "This field is required."
    if not topic:
        errors["topic"] = "Choose a topic."
    if not isinstance(granted, bool):
        errors["granted"] = "Must be true or false."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    with app_connection(user.organization_id) as conn:
        guardian = _own_guardian(conn, user)
        link = _portal_link(conn, user.organization_id, guardian, student_id)
        if link["status"] == "paused":
            raise AppError(409, "PAUSED", "Guardian access is paused because the student is 18.")
        if not conn.execute("SELECT 1 FROM notice_topic WHERE code = %s AND is_active", (topic,)).fetchone():
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"topic": "Topic not found."})
        conn.execute(
            "INSERT INTO guardian_consent (organization_id, link_id, topic, granted, note, changed_by) "
            "VALUES (%s, %s, %s, %s, 'Changed in the guardian portal', %s)",
            (user.organization_id, link["id"], topic, granted, user.user_id),
        )
        _audit(conn, user, request, "parentconnect.consent.changed", "guardian_link", link["id"], f"Guardian changed consent for {topic}: {'yes' if granted else 'no'}", {"topic": topic, "granted": granted})
    return {"message": "Your choice is saved. You can change it at any time"}


@router.post("/portal/language")
def portal_set_language(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(portal_user()),
) -> dict:
    language = str((payload or {}).get("language") or "").lower()
    if language not in ("en", "hi"):
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"language": "Choose English or Hindi."})
    with app_connection(user.organization_id) as conn:
        guardian = _own_guardian(conn, user)
        conn.execute(
            "UPDATE guardian SET preferred_language = %s, version = version + 1, updated_by = %s WHERE id = %s",
            (language, user.user_id, guardian["id"]),
        )
        _audit(conn, user, request, "parentconnect.language.changed", "guardian", guardian["id"], f"Guardian changed language to {language}")
    return {"message": "Your choice is saved. You can change it at any time", "language": language}


@router.post("/portal/reply")
def portal_reply(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(portal_user()),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    student_id = str(payload.get("student_id") or "").strip()
    if not student_id:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"student_id": "This field is required."})
    error = reply_error(payload.get("body"))
    if error:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"body": error})
    body = str(payload.get("body")).strip()
    subject = str(payload.get("subject") or "").strip()[:120] or body[:60]
    with app_connection(user.organization_id) as conn:
        guardian = _own_guardian(conn, user)
        link = _portal_link(conn, user.organization_id, guardian, student_id)
        if link["status"] == "paused":
            raise AppError(409, "PAUSED", "Guardian access is paused because the student is 18.")
        office = _assign_office(body)
        due_at = _now() + timedelta(days=1)
        conv = conn.execute(
            "INSERT INTO conversation (organization_id, guardian_id, student_id, subject, office, due_at, created_by, updated_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (user.organization_id, guardian["id"], student_id, subject, office, due_at, user.user_id, user.user_id),
        ).fetchone()
        msg = conn.execute(
            "INSERT INTO conversation_message (organization_id, conversation_id, sender, body, created_by) "
            "VALUES (%s, %s, 'guardian', %s, %s) RETURNING *",
            (user.organization_id, conv["id"], body, user.user_id),
        ).fetchone()
        _audit(conn, user, request, "parentconnect.conversation.created", "conversation", conv["id"], f"Guardian reply assigned to {office}", {"office": office})
    return {
        "conversation_id": str(conv["id"]),
        "office": office,
        "due_at": _iso(due_at),
        "item": _message_out(msg),
        "message": "Your reply was sent. The office will answer.",
    }


@router.get("/portal/conversations")
def portal_conversations(user: CurrentUser = Depends(portal_user())) -> dict:
    with app_connection(user.organization_id) as conn:
        guardian = _own_guardian(conn, user)
        rows = conn.execute(
            "SELECT c.*, s.full_name AS student_name FROM conversation c JOIN student s ON s.id = c.student_id "
            "WHERE c.organization_id = %s AND c.guardian_id = %s ORDER BY c.created_at DESC LIMIT 50",
            (user.organization_id, guardian["id"]),
        ).fetchall()
        out = []
        for r in rows:
            messages = conn.execute(
                "SELECT * FROM conversation_message WHERE conversation_id = %s ORDER BY created_at, id", (r["id"],)
            ).fetchall()
            out.append(_conversation_out(r, messages))
    return {"items": out}


@router.get("/portal/conversations/{conversation_id}")
def portal_conversation(conversation_id: str, user: CurrentUser = Depends(portal_user())) -> dict:
    cid = _uuid_path(conversation_id, "Conversation")
    with app_connection(user.organization_id) as conn:
        guardian = _own_guardian(conn, user)
        row = conn.execute(
            "SELECT c.*, s.full_name AS student_name FROM conversation c JOIN student s ON s.id = c.student_id "
            "WHERE c.id = %s AND c.organization_id = %s AND c.guardian_id = %s",
            (cid, user.organization_id, guardian["id"]),
        ).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Conversation not found.")
        messages = conn.execute(
            "SELECT * FROM conversation_message WHERE conversation_id = %s ORDER BY created_at, id", (row["id"],)
        ).fetchall()
    return {"item": _conversation_out(row, messages)}


@router.get("/portal/receipts/{receipt_id}/pdf")
def portal_receipt_pdf(
    receipt_id: str,
    request: Request,
    user: CurrentUser = Depends(portal_user()),
) -> Response:
    rid = _uuid_path(receipt_id, "Receipt")
    with app_connection(user.organization_id) as conn:
        guardian = _own_guardian(conn, user)
        row = conn.execute("SELECT * FROM receipt WHERE id = %s", (rid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Receipt not found.")
        link = conn.execute(
            "SELECT * FROM guardian_link WHERE organization_id = %s AND guardian_id = %s AND student_id = %s "
            "AND status IN ('verified', 'paused')",
            (user.organization_id, guardian["id"], row["student_id"]),
        ).fetchone()
        if link is None:
            raise AppError(404, "NOT_FOUND", "Receipt not found.")
        student = conn.execute("SELECT full_name, student_no FROM student WHERE id = %s", (row["student_id"],)).fetchone()
        lines = [
            f"Receipt: {row['receipt_no']}",
            f"Date: {_iso(row['issued_on'])}",
            f"Student: {student['full_name']} ({student['student_no']})",
            f"Amount: INR {_rupees(int(row['amount_paise']))}",
            f"Note: {row['note'] or 'Fee payment'}",
            "This receipt was issued by the accounts office.",
        ]
        pdf = simple_pdf("Fee Receipt", lines)
        _audit(conn, user, request, "parentconnect.receipt.opened", "receipt", rid, f"Guardian opened receipt {row['receipt_no']}")
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{row["receipt_no"]}.pdf"'},
    )


def run_worker(interval: int = 60) -> None:  # pragma: no cover - CLI loop
    import time

    while True:
        try:
            result = send_notices()
            if result["processed"]:
                print(result)
        except Exception as exc:  # noqa: BLE001 - the worker keeps running
            print(f"parentconnect worker error: {exc}")
        time.sleep(interval)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="ParentConnect worker")
    parser.add_argument("--once", action="store_true", help="send due notices once and exit")
    args = parser.parse_args()
    if args.once:
        print(send_notices())
    else:
        run_worker(int(os.environ.get("PARENTCONNECT_INTERVAL_SECONDS", "60")))
