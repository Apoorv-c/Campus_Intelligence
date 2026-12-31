"""Faculty Intelligence (PRD 6.7 CI-M7, 9.5 CI-S5).

Workload board for the Head of Department: what each teacher can teach, how many
hours they carry and which course groups still need a teacher.

Rules kept here:
- Total load = teaching hours + other duties. Remaining = allowed - total load,
  where allowed = weekly limit + extra hours from an approved, unexpired load
  exception. One exception (the latest end date) applies at a time.
- Assign checks qualification first (422 NOT_QUALIFIED), then the limit
  (422 LOAD_LIMIT with the new total and the limit). The database also keeps
  UNIQUE (term, course, group) so one group never has two main teachers.
- Proposal rule: for each open group choose the qualified teacher with the
  largest remaining hours. If equal, prefer the one who already teaches this
  section. The board shows this option and a "share first" option.
- Nobody qualified: show the gap and the options (guest teacher, training, move
  the course).
- A load exception needs a reason and an end date. When the end date passes,
  the exception no longer counts and the board lists the teacher as above the
  limit again.
- The head sees only their own department. A teacher sees only their own data.
- No ranking of teachers and no student feedback (PRD 6.7 G).
- Approving the allocation writes the `allocation_approved` outbox event in the
  same transaction, and the approved allocation is ready for TimeTable.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime
from typing import Any
from uuid import UUID

import psycopg
from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import Response

from .auth import CurrentUser, require_permission
from .db import app_connection, write_audit
from .errors import AppError
from .versioning import check_version, parse_if_match

router = APIRouter(prefix="/faculty")

UNAVAILABLE_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
UNAVAILABLE_REASONS = {
    "official_duty": "Official duty",
    "examination_duty": "Examination duty",
    "training": "Training",
    "medical": "Medical",
    "family": "Family",
    "other": "Other",
}
GAP_OPTIONS = [
    "Invite a guest teacher",
    "Plan training for a teacher",
    "Move the course to another term",
]
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
GROUP_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,9}$")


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


def _hod_department(conn, user: CurrentUser) -> str:
    """The department of the teacher record linked to this head of department."""
    row = conn.execute(
        "SELECT department FROM teacher WHERE user_id = %s ORDER BY is_active DESC, id LIMIT 1",
        (user.user_id,),
    ).fetchone()
    if row is None or not (row["department"] or "").strip():
        raise AppError(
            403,
            "NO_DEPARTMENT",
            "Your account is not linked to a teacher record with a department.",
        )
    return str(row["department"]).strip()


def _term_row(conn, term_id: str):
    term_uuid = _uuid_path(term_id, "Term")
    term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (term_uuid,)).fetchone()
    if term is None:
        raise AppError(404, "NOT_FOUND", "Term not found.")
    return term


def _term_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "starts_on": _iso(row["starts_on"]),
        "ends_on": _iso(row["ends_on"]),
        "is_active": bool(row["is_active"]),
        "version": int(row["version"]),
    }


def _exception_out(row, teacher_name: str | None = None) -> dict | None:
    if row is None:
        return None
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "teacher_id": str(row["teacher_id"]),
        "term_id": str(row["term_id"]) if row["term_id"] else None,
        "extra_hours": int(row["extra_hours"]),
        "reason": row["reason"],
        "ends_on": _iso(row["ends_on"]),
        "status": row["status"],
        "decision_note": row["decision_note"],
        "decided_at": _iso(row["decided_at"]),
        "created_at": _iso(row["created_at"]),
        "expired": row["ends_on"] < date.today(),
    }
    if teacher_name is not None:
        out["teacher_name"] = teacher_name
    if row.get("requested_by_name") is not None:
        out["requested_by_name"] = row["requested_by_name"]
    if row.get("decided_by_name") is not None:
        out["decided_by_name"] = row["decided_by_name"]
    return out


def _teacher_profile(row) -> dict:
    return {
        "teacher_id": str(row["id"]),
        "employee_code": str(row["employee_code"]),
        "full_name": row["full_name"],
        "email": str(row["email"]) if row["email"] else None,
        "is_active": bool(row["is_active"]),
        "department": row["department"],
        "weekly_limit_hours": int(row["weekly_limit_hours"]),
        "other_duties_hours": int(row["other_duties_hours"]),
        "other_duties_note": row["other_duties_note"],
        "unavailable": row["unavailable"] or [],
        "version": int(row["version"]),
        "updated_at": _iso(row["updated_at"]),
    }


_ASSIGNMENT_SELECT = """
    SELECT a.*, c.code AS course_code, c.name AS course_name,
           s.name AS section_name, t.full_name AS teacher_name, t.employee_code AS teacher_code
    FROM teaching_assignment a
    JOIN course c ON c.id = a.course_id
    LEFT JOIN section s ON s.id = a.section_id
    LEFT JOIN teacher t ON t.id = a.teacher_id
"""


def _assignment_out(row) -> dict:
    return {
        "id": str(row["id"]),
        "term_id": str(row["term_id"]),
        "department": row["department"],
        "course_id": str(row["course_id"]),
        "course_code": str(row["course_code"]),
        "course_name": row["course_name"],
        "section_id": str(row["section_id"]) if row["section_id"] else None,
        "section_name": row["section_name"],
        "group_label": row["group_label"],
        "hours": int(row["hours"]),
        "teacher_id": str(row["teacher_id"]) if row["teacher_id"] else None,
        "teacher_name": row["teacher_name"],
        "teacher_code": str(row["teacher_code"]) if row["teacher_code"] else None,
        "status": row["status"],
        "version": int(row["version"]),
    }


def _assignment_view(conn, assignment_id: str) -> dict:
    row = conn.execute(_ASSIGNMENT_SELECT + " WHERE a.id = %s", (assignment_id,)).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Course group not found.")
    return _assignment_out(row)


def _exception_view(conn, exception_id: str) -> dict:
    row = conn.execute(
        """
        SELECT e.*, t.full_name AS teacher_name, ru.full_name AS requested_by_name,
               du.full_name AS decided_by_name
        FROM load_exception e
        JOIN teacher t ON t.id = e.teacher_id
        LEFT JOIN app_user ru ON ru.id = e.requested_by
        LEFT JOIN app_user du ON du.id = e.decided_by
        WHERE e.id = %s
        """,
        (exception_id,),
    ).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Load exception not found.")
    return _exception_out(row, row["teacher_name"]) or {}


# ---------- proposal rule (pure function) ----------


def propose_allocations(
    groups: list[dict],
    teachers: list[dict],
    gap_options: list[str] | None = None,
) -> list[dict]:
    """Two allocation options for the open course groups (PRD 6.7, CI-S5).

    groups: assignment_id, course_id, course_name, section_id, group_label, hours
    teachers: teacher_id, name, weekly_limit_hours, teaching_hours,
              other_duties_hours, extra_hours, qualified_course_ids,
              taught_course_sections, taught_sections
    Returns two options in order: the rule (largest remaining, tie to the same
    section) and share first (smallest remaining that fits).
    """
    gaps = list(gap_options or GAP_OPTIONS)
    specs = (
        (
            "rule",
            "Rule result (largest remaining)",
            "Largest remaining hours first. If equal, prefer the teacher who already teaches this section.",
        ),
        (
            "share",
            "Share first (smallest remaining that fits)",
            "Give the group to the qualified teacher with the smallest remaining hours that still fits, so the work is shared.",
        ),
    )
    options: list[dict] = []
    for key, title, note in specs:
        state: dict[str, dict] = {}
        for t in teachers:
            total = int(t.get("teaching_hours", 0)) + int(t.get("other_duties_hours", 0))
            allowed = int(t["weekly_limit_hours"]) + int(t.get("extra_hours", 0))
            state[str(t["teacher_id"])] = {
                "teacher_id": str(t["teacher_id"]),
                "name": t["name"],
                "total_hours": total,
                "allowed_hours": allowed,
                "remaining_hours": allowed - total,
                "qualified": {str(c) for c in (t.get("qualified_course_ids") or [])},
                "course_sections": {tuple(x) for x in (t.get("taught_course_sections") or [])},
                "sections": {str(x) for x in (t.get("taught_sections") or []) if x},
            }
        lines: list[dict] = []
        unassigned: list[dict] = []
        for g in groups:
            hours = int(g["hours"])
            course_id = str(g["course_id"])
            section_id = str(g["section_id"]) if g.get("section_id") else None
            base = {
                "assignment_id": str(g["assignment_id"]),
                "course_id": course_id,
                "course_code": g.get("course_code"),
                "course_name": g["course_name"],
                "section_id": section_id,
                "section_name": g.get("section_name"),
                "group_label": g["group_label"],
                "hours": hours,
            }
            pool = [s for s in state.values() if course_id in s["qualified"]]
            if not pool:
                unassigned.append(
                    {
                        **base,
                        "reason": "NOT_QUALIFIED",
                        "message": f"Nobody is qualified for {g['course_name']}.",
                        "gap_options": gaps,
                    }
                )
                continue
            fits = [s for s in pool if s["remaining_hours"] >= hours]
            if not fits:
                best = sorted(pool, key=lambda s: (-s["remaining_hours"], s["name"].lower()))[0]
                unassigned.append(
                    {
                        **base,
                        "reason": "LOAD_LIMIT",
                        "message": (
                            f"No qualified teacher has enough remaining hours for group {g['group_label']} "
                            f"of {g['course_name']} ({hours} h). The closest is {best['name']} with "
                            f"{best['remaining_hours']} h left."
                        ),
                        "closest_teacher_id": best["teacher_id"],
                        "closest_teacher_name": best["name"],
                        "closest_remaining_hours": best["remaining_hours"],
                    }
                )
                continue

            def tie_key(s: dict) -> tuple:
                same_course_section = 0 if (course_id, section_id) in s["course_sections"] else 1
                same_section = 0 if (section_id is None or section_id in s["sections"]) else 1
                return (same_course_section, same_section, s["name"].lower(), s["teacher_id"])

            if key == "rule":
                chosen = sorted(fits, key=lambda s: (-s["remaining_hours"], *tie_key(s)))[0]
            else:
                chosen = sorted(fits, key=lambda s: (s["remaining_hours"], *tie_key(s)))[0]
            chosen["total_hours"] += hours
            chosen["remaining_hours"] -= hours
            chosen["course_sections"].add((course_id, section_id))
            if section_id:
                chosen["sections"].add(section_id)
            lines.append(
                {
                    **base,
                    "teacher_id": chosen["teacher_id"],
                    "teacher_name": chosen["name"],
                    "total_after_hours": chosen["total_hours"],
                    "remaining_after_hours": chosen["remaining_hours"],
                    "allowed_hours": chosen["allowed_hours"],
                }
            )
        options.append({"key": key, "title": title, "note": note, "lines": lines, "unassigned": unassigned})
    return options


# ---------- shared builders ----------


def _load_context(conn, user: CurrentUser, term, today: date) -> tuple[str, list[dict], list]:
    """Teachers of the head's department with load data, and the term's groups."""
    department = _hod_department(conn, user)
    teachers = conn.execute(
        "SELECT * FROM teacher WHERE department = %s ORDER BY is_active DESC, lower(full_name), id",
        (department,),
    ).fetchall()
    assignments = conn.execute(
        """
        SELECT a.*, c.code AS course_code, c.name AS course_name, s.name AS section_name
        FROM teaching_assignment a
        JOIN course c ON c.id = a.course_id
        LEFT JOIN section s ON s.id = a.section_id
        WHERE a.term_id = %s
        ORDER BY lower(c.code), a.group_label
        """,
        (term["id"],),
    ).fetchall()

    # Load counts every assignment of the teacher in the term, in any department.
    teaching_hours: dict[str, int] = {}
    for a in assignments:
        if a["teacher_id"] is not None:
            key = str(a["teacher_id"])
            teaching_hours[key] = teaching_hours.get(key, 0) + int(a["hours"])

    rows: list[dict] = []
    for t in teachers:
        tid = str(t["id"])
        quals = conn.execute(
            """
            SELECT q.course_id, c.code, c.name
            FROM teacher_qualification q
            JOIN course c ON c.id = q.course_id
            WHERE q.teacher_id = %s AND q.revoked_at IS NULL
            ORDER BY lower(c.code)
            """,
            (tid,),
        ).fetchall()
        active = conn.execute(
            """
            SELECT * FROM load_exception
            WHERE teacher_id = %s AND term_id = %s AND status = 'approved' AND ends_on >= %s
            ORDER BY ends_on DESC, extra_hours DESC LIMIT 1
            """,
            (tid, term["id"], today),
        ).fetchone()
        pending = conn.execute(
            """
            SELECT * FROM load_exception
            WHERE teacher_id = %s AND term_id = %s AND status = 'pending'
            ORDER BY created_at DESC LIMIT 1
            """,
            (tid, term["id"]),
        ).fetchone()
        mine = [
            a
            for a in assignments
            if a["department"] == department
            and a["teacher_id"] is not None
            and str(a["teacher_id"]) == tid
        ]
        teaching = teaching_hours.get(tid, 0)
        duties = int(t["other_duties_hours"])
        total = teaching + duties
        limit = int(t["weekly_limit_hours"])
        extra = int(active["extra_hours"]) if active else 0
        allowed = limit + extra
        rows.append(
            {
                "teacher_id": tid,
                "employee_code": str(t["employee_code"]),
                "full_name": t["full_name"],
                "is_active": bool(t["is_active"]),
                "department": t["department"],
                "version": int(t["version"]),
                "weekly_limit_hours": limit,
                "other_duties_hours": duties,
                "other_duties_note": t["other_duties_note"],
                "unavailable": t["unavailable"] or [],
                "teaching_hours": teaching,
                "total_hours": total,
                "allowed_hours": allowed,
                "remaining_hours": allowed - total,
                "above_limit": total > allowed,
                "over_by_hours": max(0, total - allowed),
                "active_exception": _exception_out(active),
                "pending_exception": _exception_out(pending),
                "qualified_courses": [
                    {"course_id": str(q["course_id"]), "code": str(q["code"]), "name": q["name"]}
                    for q in quals
                ],
                "assignments": [
                    {
                        "assignment_id": str(a["id"]),
                        "course_id": str(a["course_id"]),
                        "course_code": str(a["course_code"]),
                        "course_name": a["course_name"],
                        "section_id": str(a["section_id"]) if a["section_id"] else None,
                        "section_name": a["section_name"],
                        "group_label": a["group_label"],
                        "hours": int(a["hours"]),
                        "status": a["status"],
                    }
                    for a in mine
                ],
            }
        )
    dept_assignments = [a for a in assignments if a["department"] == department]
    return department, rows, dept_assignments


def _candidates_for(rows: list[dict], course_id: str, hours: int) -> list[dict]:
    out: list[dict] = []
    for t in rows:
        if not any(q["course_id"] == course_id for q in t["qualified_courses"]):
            continue
        after = t["total_hours"] + hours
        out.append(
            {
                "teacher_id": t["teacher_id"],
                "full_name": t["full_name"],
                "employee_code": t["employee_code"],
                "teaching_hours": t["teaching_hours"],
                "other_duties_hours": t["other_duties_hours"],
                "total_hours": t["total_hours"],
                "allowed_hours": t["allowed_hours"],
                "remaining_hours": t["remaining_hours"],
                "total_after_hours": after,
                "remaining_after_hours": t["allowed_hours"] - after,
                "fits": after <= t["allowed_hours"],
                "needs_extra_hours": max(0, after - t["allowed_hours"]),
                "is_active": t["is_active"],
            }
        )
    out.sort(key=lambda c: (-c["remaining_hours"], c["full_name"].lower(), c["teacher_id"]))
    return out


def _open_group_out(a, rows: list[dict]) -> dict:
    hours = int(a["hours"])
    candidates = _candidates_for(rows, str(a["course_id"]), hours)
    nobody = len(candidates) == 0
    none_fits = bool(candidates) and not any(c["fits"] for c in candidates)
    message = None
    if nobody:
        message = f"Nobody is qualified for {a['course_name']}."
    elif none_fits:
        message = "No qualified teacher has enough remaining hours. Request an exception or share the load."
    return {
        "assignment_id": str(a["id"]),
        "course_id": str(a["course_id"]),
        "course_code": str(a["course_code"]),
        "course_name": a["course_name"],
        "section_id": str(a["section_id"]) if a["section_id"] else None,
        "section_name": a["section_name"],
        "group_label": a["group_label"],
        "hours": hours,
        "candidates": candidates,
        "nobody_qualified": nobody,
        "none_fits": none_fits,
        "message": message,
        "gap_options": GAP_OPTIONS if nobody else [],
    }


def _exceptions_query(extra_where: str = "") -> str:
    return f"""
        SELECT e.*, t.full_name AS teacher_name, ru.full_name AS requested_by_name,
               du.full_name AS decided_by_name
        FROM load_exception e
        JOIN teacher t ON t.id = e.teacher_id
        LEFT JOIN app_user ru ON ru.id = e.requested_by
        LEFT JOIN app_user du ON du.id = e.decided_by
        WHERE {extra_where}
        ORDER BY e.created_at DESC, e.id DESC
    """


# ---------- input validation ----------


def _uuid_field(raw: Any, field: str, errors: dict[str, str], *, label: str = "id") -> str | None:
    if isinstance(raw, bool) or raw is None or str(raw).strip() == "":
        errors[field] = "This field is required."
        return None
    try:
        return str(UUID(str(raw).strip()))
    except ValueError:
        errors[field] = f"Not a valid {label}."
        return None


def _int_field(
    raw: Any,
    field: str,
    errors: dict[str, str],
    *,
    minimum: int,
    maximum: int,
    required: bool = True,
    default: int | None = None,
) -> int | None:
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if required:
            errors[field] = "This field is required."
            return None
        return default
    if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
        errors[field] = "Must be a whole number."
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        errors[field] = "Must be a whole number."
        return None
    if value < minimum or value > maximum:
        errors[field] = f"Must be between {minimum} and {maximum}."
        return None
    return value


def _date_field(raw: Any, field: str, errors: dict[str, str]) -> date | None:
    if raw is None or str(raw).strip() == "":
        errors[field] = "This field is required."
        return None
    try:
        return date.fromisoformat(str(raw).strip())
    except ValueError:
        errors[field] = "Use a date like 2027-01-31."
        return None


def _parse_unavailable(raw: Any) -> list[dict]:
    """Days or times the teacher is not available. Reason category only."""
    if not isinstance(raw, list):
        raise ValueError("Send a list of unavailable times.")
    if len(raw) > 12:
        raise ValueError("Add at most 12 unavailable times.")
    out: list[dict] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Entry {index} must be an object.")
        extra = set(item.keys()) - {"day", "from", "to", "reason_category"}
        if extra:
            raise ValueError(f"Entry {index}: reason category only. Do not add details.")
        day = str(item.get("day") or "").strip().capitalize()
        if day not in UNAVAILABLE_DAYS:
            raise ValueError(f"Entry {index}: choose a day from Monday to Sunday.")
        start = str(item.get("from") or "").strip()
        end = str(item.get("to") or "").strip()
        if not TIME_RE.match(start) or not TIME_RE.match(end):
            raise ValueError(f"Entry {index}: use times like 14:00.")
        if end <= start:
            raise ValueError(f"Entry {index}: the end time must be after the start time.")
        category = str(item.get("reason_category") or "").strip().lower()
        if category not in UNAVAILABLE_REASONS:
            raise ValueError(
                f"Entry {index}: choose a reason category (" + ", ".join(UNAVAILABLE_REASONS) + ")."
            )
        out.append({"day": day, "from": start, "to": end, "reason_category": category})
    return out


def _active_exception(conn, teacher_id: str, term_id: str, today: date):
    return conn.execute(
        """
        SELECT * FROM load_exception
        WHERE teacher_id = %s AND term_id = %s AND status = 'approved' AND ends_on >= %s
        ORDER BY ends_on DESC, extra_hours DESC LIMIT 1
        """,
        (teacher_id, term_id, today),
    ).fetchone()


# ---------- terms ----------


@router.get("/terms")
def list_terms(user: CurrentUser = Depends(require_permission("faculty.read"))) -> dict:
    with app_connection(user.organization_id) as conn:
        rows = conn.execute("SELECT * FROM academic_term ORDER BY starts_on DESC, lower(name)").fetchall()
    return {"items": [_term_out(row) for row in rows]}


@router.post("/terms", status_code=201)
def create_term(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key not in {"name", "starts_on", "ends_on"}:
            errors[key] = "Unknown field."
    name_raw = payload.get("name")
    name = str(name_raw).strip() if name_raw is not None else ""
    if len(name) < 2 or len(name) > 60:
        errors["name"] = "Use a name of 2 to 60 characters."
    starts_on = _date_field(payload.get("starts_on"), "starts_on", errors)
    ends_on = _date_field(payload.get("ends_on"), "ends_on", errors)
    if starts_on and ends_on and ends_on <= starts_on:
        errors["ends_on"] = "Must be after the start date."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    with app_connection(user.organization_id) as conn:
        duplicate = conn.execute(
            "SELECT 1 FROM academic_term WHERE lower(name) = lower(%s)", (name,)
        ).fetchone()
        if duplicate is not None:
            raise AppError(
                409, "DUPLICATE", "A term with this name already exists.", fields={"name": "already used"}
            )
        row = conn.execute(
            "INSERT INTO academic_term (organization_id, name, starts_on, ends_on, created_by, updated_by) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
            (user.organization_id, name, starts_on, ends_on, user.user_id, user.user_id),
        ).fetchone()
        _audit(
            conn, user, request, "faculty.term.created", "academic_term", row["id"],
            f"Added term {name}", {"starts_on": starts_on.isoformat(), "ends_on": ends_on.isoformat()},
        )
    return {"item": _term_out(row)}


# ---------- workload board (CI-S5) ----------


@router.get("/terms/{term_id}/workload")
def workload_board(
    term_id: str, user: CurrentUser = Depends(require_permission("faculty.read"))
) -> dict:
    today = date.today()
    with app_connection(user.organization_id) as conn:
        term = _term_row(conn, term_id)
        department, rows, dept_assignments = _load_context(conn, user, term, today)
        open_groups = [_open_group_out(a, rows) for a in dept_assignments if a["teacher_id"] is None]
        exceptions = conn.execute(
            _exceptions_query("t.department = %s AND (e.term_id = %s OR e.term_id IS NULL)") + " LIMIT 100",
            (department, term["id"]),
        ).fetchall()
        courses = conn.execute(
            "SELECT id, code, name, weekly_hours FROM course WHERE is_active ORDER BY lower(code), id"
        ).fetchall()
        sections = conn.execute(
            """
            SELECT s.id, s.name, p.code AS programme_code, i.name AS intake_name
            FROM section s
            JOIN intake i ON i.id = s.intake_id
            JOIN programme p ON p.id = i.programme_id
            WHERE s.is_active AND i.is_active AND p.is_active
            ORDER BY lower(p.code), lower(i.name), lower(s.name)
            """
        ).fetchall()
    approved = bool(dept_assignments) and all(a["status"] == "approved" for a in dept_assignments)
    return {
        "term": _term_out(term),
        "department": department,
        "hod": user.full_name,
        "today": today.isoformat(),
        "teachers": rows,
        "open_groups": open_groups,
        "group_count": len(dept_assignments),
        "open_group_count": len(open_groups),
        "all_groups_assigned": len(dept_assignments) > 0 and not open_groups,
        "allocation_approved": approved,
        "exceptions": [_exception_out(e, e["teacher_name"]) for e in exceptions],
        "courses": [
            {"course_id": str(c["id"]), "code": str(c["code"]), "name": c["name"], "weekly_hours": int(c["weekly_hours"])}
            for c in courses
        ],
        "sections": [
            {
                "section_id": str(s["id"]),
                "name": s["name"],
                "programme_code": str(s["programme_code"]),
                "intake_name": s["intake_name"],
                "label": f"{s['programme_code']} · {s['intake_name']} · Section {s['name']}",
            }
            for s in sections
        ],
        "gap_options": GAP_OPTIONS,
        "unavailable_reasons": UNAVAILABLE_REASONS,
    }


@router.get("/terms/{term_id}/proposal")
def allocation_proposal(
    term_id: str, user: CurrentUser = Depends(require_permission("faculty.read"))
) -> dict:
    today = date.today()
    with app_connection(user.organization_id) as conn:
        term = _term_row(conn, term_id)
        department, rows, dept_assignments = _load_context(conn, user, term, today)
    groups = [
        {
            "assignment_id": str(a["id"]),
            "course_id": str(a["course_id"]),
            "course_code": str(a["course_code"]),
            "course_name": a["course_name"],
            "section_id": str(a["section_id"]) if a["section_id"] else None,
            "section_name": a["section_name"],
            "group_label": a["group_label"],
            "hours": int(a["hours"]),
        }
        for a in dept_assignments
        if a["teacher_id"] is None
    ]
    teachers = [
        {
            "teacher_id": t["teacher_id"],
            "name": t["full_name"],
            "weekly_limit_hours": t["weekly_limit_hours"],
            "teaching_hours": t["teaching_hours"],
            "other_duties_hours": t["other_duties_hours"],
            "extra_hours": int(t["active_exception"]["extra_hours"]) if t["active_exception"] else 0,
            "qualified_course_ids": [q["course_id"] for q in t["qualified_courses"]],
            "taught_course_sections": [
                (a["course_id"], a["section_id"]) for a in t["assignments"] if a["section_id"]
            ],
            "taught_sections": [a["section_id"] for a in t["assignments"] if a["section_id"]],
        }
        for t in rows
    ]
    options = propose_allocations(groups, teachers, GAP_OPTIONS)
    return {
        "term_id": str(term["id"]),
        "term": _term_out(term),
        "department": department,
        "open_group_count": len(groups),
        "options": options,
        "gap_options": GAP_OPTIONS,
    }


@router.post("/terms/{term_id}/assignments", status_code=201)
def add_group(
    term_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    """Add one course group that needs a teacher."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key not in {"course_id", "section_id", "group_label", "hours"}:
            errors[key] = "Unknown field."
    course_uuid = _uuid_field(payload.get("course_id"), "course_id", errors, label="course id")
    section_uuid: str | None = None
    raw_section = payload.get("section_id")
    if raw_section is not None and str(raw_section).strip() != "":
        try:
            section_uuid = str(UUID(str(raw_section).strip()))
        except ValueError:
            errors["section_id"] = "Not a valid section id."
    label_raw = payload.get("group_label")
    label = str(label_raw).strip().upper() if label_raw is not None else ""
    if not GROUP_RE.match(label):
        errors["group_label"] = "Use 1 to 10 letters or digits, like B1."
    hours = _int_field(payload.get("hours"), "hours", errors, minimum=1, maximum=20, required=False)
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    try:
        with app_connection(user.organization_id) as conn:
            term = _term_row(conn, term_id)
            department = _hod_department(conn, user)
            course = conn.execute(
                "SELECT id, code, name, weekly_hours FROM course WHERE id = %s AND is_active", (course_uuid,)
            ).fetchone()
            if course is None:
                raise AppError(
                    422, "VALIDATION_ERROR", "Some fields are not valid.",
                    fields={"course_id": "Course not found."},
                )
            if section_uuid is not None:
                section = conn.execute("SELECT 1 FROM section WHERE id = %s AND is_active", (section_uuid,)).fetchone()
                if section is None:
                    raise AppError(
                        422, "VALIDATION_ERROR", "Some fields are not valid.",
                        fields={"section_id": "Section not found."},
                    )
            if hours is None:
                hours = int(course["weekly_hours"])
            stats = conn.execute(
                "SELECT count(*) AS n, bool_and(status = 'approved') AS all_approved "
                "FROM teaching_assignment WHERE term_id = %s AND department = %s",
                (term["id"], department),
            ).fetchone()
            if stats["n"] > 0 and stats["all_approved"]:
                raise AppError(
                    409,
                    "ALLOCATION_APPROVED",
                    "The allocation for this term is approved. It cannot change.",
                )
            existing = conn.execute(
                "SELECT 1 FROM teaching_assignment WHERE term_id = %s AND course_id = %s AND group_label = %s",
                (term["id"], course["id"], label),
            ).fetchone()
            if existing is not None:
                raise AppError(
                    409, "DUPLICATE", "This course already has a group with this label in the term.",
                    fields={"group_label": "already used"},
                )
            row = conn.execute(
                """
                INSERT INTO teaching_assignment
                    (organization_id, term_id, department, course_id, section_id, group_label, hours,
                     status, created_by, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'open', %s, %s)
                RETURNING id
                """,
                (
                    user.organization_id, term["id"], department, course["id"], section_uuid,
                    label, hours, user.user_id, user.user_id,
                ),
            ).fetchone()
            _audit(
                conn, user, request, "faculty.assignment.created", "teaching_assignment", row["id"],
                f"Added open group {course['code']} {label} ({hours} h)",
                {"term_id": str(term["id"]), "course_id": str(course["id"]), "hours": hours},
            )
            item = _assignment_view(conn, str(row["id"]))
    except psycopg.errors.UniqueViolation as exc:
        raise AppError(
            409, "DUPLICATE", "This course already has a group with this label in the term.",
            fields={"group_label": "already used"},
        ) from exc
    return {"assignment": item, "message": f"Added group {label} for {course['name']} ({hours} h)."}


@router.post("/assignments/{assignment_id}/assign")
def assign_teacher(
    assignment_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    """Assign one teacher to one course group. Checks qualification and load."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key != "teacher_id":
            errors[key] = "Unknown field."
    teacher_uuid = _uuid_field(payload.get("teacher_id"), "teacher_id", errors, label="teacher id")
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    today = date.today()
    target = _uuid_path(assignment_id, "Course group")
    with app_connection(user.organization_id) as conn:
        department = _hod_department(conn, user)
        assignment = conn.execute(
            "SELECT * FROM teaching_assignment WHERE id = %s FOR UPDATE", (target,)
        ).fetchone()
        if assignment is None or assignment["department"] != department:
            raise AppError(404, "NOT_FOUND", "Course group not found.")
        if assignment["status"] == "approved":
            raise AppError(
                409, "ALLOCATION_APPROVED", "The allocation for this term is approved. It cannot change."
            )
        teacher = conn.execute("SELECT * FROM teacher WHERE id = %s", (teacher_uuid,)).fetchone()
        if teacher is None:
            raise AppError(
                422, "VALIDATION_ERROR", "Some fields are not valid.",
                fields={"teacher_id": "Teacher not found."},
            )
        if teacher["department"] != department:
            raise AppError(403, "OUT_OF_DEPARTMENT", "You can assign only teachers of your department.")
        if not teacher["is_active"]:
            raise AppError(
                422, "VALIDATION_ERROR", "Some fields are not valid.",
                fields={"teacher_id": "This teacher is not active."},
            )
        course = conn.execute(
            "SELECT code, name FROM course WHERE id = %s", (assignment["course_id"],)
        ).fetchone()
        qualified = conn.execute(
            "SELECT 1 FROM teacher_qualification WHERE teacher_id = %s AND course_id = %s "
            "AND revoked_at IS NULL",
            (teacher["id"], assignment["course_id"]),
        ).fetchone()
        if qualified is None:
            raise AppError(
                422,
                "NOT_QUALIFIED",
                f"{teacher['full_name']} is not qualified for {course['name']}.",
                fields={"teacher": teacher["full_name"], "course": course["name"]},
            )

        taught = conn.execute(
            "SELECT COALESCE(SUM(hours), 0) AS h FROM teaching_assignment "
            "WHERE term_id = %s AND teacher_id = %s AND id <> %s",
            (assignment["term_id"], teacher["id"], assignment["id"]),
        ).fetchone()["h"]
        duties = int(teacher["other_duties_hours"])
        limit = int(teacher["weekly_limit_hours"])
        active = _active_exception(conn, str(teacher["id"]), str(assignment["term_id"]), today)
        extra = int(active["extra_hours"]) if active else 0
        allowed = limit + extra
        current = int(taught) + duties
        hours = int(assignment["hours"])
        new_total = current + hours
        if new_total > allowed:
            pending = conn.execute(
                "SELECT id FROM load_exception WHERE teacher_id = %s AND term_id = %s AND status = 'pending' "
                "ORDER BY created_at DESC LIMIT 1",
                (teacher["id"], assignment["term_id"]),
            ).fetchone()
            fields = {
                "teacher": teacher["full_name"],
                "current_hours": str(current),
                "requested_hours": str(hours),
                "new_total_hours": str(new_total),
                "limit_hours": str(allowed),
                "weekly_limit_hours": str(limit),
                "exception_extra_hours": str(extra),
            }
            message = f"{teacher['full_name']} would have {new_total} hours. The limit is {allowed}."
            if pending is not None:
                fields["pending_exception_id"] = str(pending["id"])
                message += " A load exception is waiting for approval."
            else:
                message += " Request an exception with a reason and an end date, or choose another teacher."
            raise AppError(422, "LOAD_LIMIT", message, fields=fields)

        conn.execute(
            "UPDATE teaching_assignment SET teacher_id = %s, status = 'assigned', "
            "version = version + 1, updated_by = %s WHERE id = %s",
            (teacher["id"], user.user_id, assignment["id"]),
        )
        _audit(
            conn, user, request, "faculty.assignment.assigned", "teaching_assignment", assignment["id"],
            f"Assigned {teacher['full_name']} to {course['code']} group {assignment['group_label']} ({hours} h)",
            {
                "teacher_id": str(teacher["id"]),
                "hours": hours,
                "new_total_hours": new_total,
                "allowed_hours": allowed,
            },
        )
        item = _assignment_view(conn, str(assignment["id"]))
        message = f"{teacher['full_name']} assigned to {assignment['group_label']}. New total {new_total} hours"
        if active is not None and new_total > limit:
            message += f" (exception until {active['ends_on'].isoformat()})"
        return {
            "assignment": item,
            "teacher": {
                "teacher_id": str(teacher["id"]),
                "full_name": teacher["full_name"],
                "teaching_hours": int(taught) + hours,
                "other_duties_hours": duties,
                "total_hours": new_total,
                "allowed_hours": allowed,
                "remaining_hours": allowed - new_total,
                "above_limit": new_total > allowed,
            },
            "message": message,
        }


@router.post("/terms/{term_id}/allocation/approve")
def approve_allocation(
    term_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    """Approve the department allocation for the term and publish allocation_approved."""
    today = date.today()
    with app_connection(user.organization_id) as conn:
        term = _term_row(conn, term_id)
        department = _hod_department(conn, user)
        rows = conn.execute(
            """
            SELECT a.*, c.code AS course_code, c.name AS course_name, s.name AS section_name
            FROM teaching_assignment a
            JOIN course c ON c.id = a.course_id
            LEFT JOIN section s ON s.id = a.section_id
            WHERE a.term_id = %s AND a.department = %s
            ORDER BY lower(c.code), a.group_label
            FOR UPDATE OF a
            """,
            (term["id"], department),
        ).fetchall()
        if not rows:
            raise AppError(422, "NO_ASSIGNMENTS", "There are no course groups for this term in your department.")
        if all(r["status"] == "approved" for r in rows):
            raise AppError(409, "ALREADY_APPROVED", "The allocation for this term is already approved.")
        open_rows = [r for r in rows if r["teacher_id"] is None]
        if open_rows:
            fields = {f"{r['course_code']} {r['group_label']}": "no teacher" for r in open_rows}
            raise AppError(
                422, "OPEN_GROUPS", f"{len(open_rows)} course group(s) still have no teacher.", fields=fields
            )
        assigned_ids = {str(r["teacher_id"]) for r in rows}
        overloaded: dict[str, str] = {}
        for tid in sorted(assigned_ids):
            t = conn.execute("SELECT * FROM teacher WHERE id = %s", (tid,)).fetchone()
            if t is None:
                continue
            taught = conn.execute(
                "SELECT COALESCE(SUM(hours), 0) AS h FROM teaching_assignment "
                "WHERE term_id = %s AND teacher_id = %s",
                (term["id"], tid),
            ).fetchone()["h"]
            total = int(taught) + int(t["other_duties_hours"])
            active = _active_exception(conn, tid, str(term["id"]), today)
            allowed = int(t["weekly_limit_hours"]) + (int(active["extra_hours"]) if active else 0)
            if total > allowed:
                overloaded[f"{t['full_name']} ({t['employee_code']})"] = f"{total} hours, limit {allowed}"
        if overloaded:
            first = next(iter(overloaded))
            raise AppError(
                422, "LOAD_LIMIT", f"{first} is above the weekly limit. Fix the load or request an exception.",
                fields=overloaded,
            )
        ids = [r["id"] for r in rows]
        conn.execute(
            "UPDATE teaching_assignment SET status = 'approved', version = version + 1, updated_by = %s "
            "WHERE id = ANY(%s)",
            (user.user_id, ids),
        )
        event_assignments = []
        for r in rows:
            t = conn.execute(
                "SELECT full_name, employee_code FROM teacher WHERE id = %s", (r["teacher_id"],)
            ).fetchone()
            event_assignments.append(
                {
                    "assignment_id": str(r["id"]),
                    "course_id": str(r["course_id"]),
                    "course_code": str(r["course_code"]),
                    "course_name": r["course_name"],
                    "section_id": str(r["section_id"]) if r["section_id"] else None,
                    "section_name": r["section_name"],
                    "group_label": r["group_label"],
                    "hours": int(r["hours"]),
                    "teacher_id": str(r["teacher_id"]),
                    "teacher_name": t["full_name"] if t else None,
                    "teacher_code": str(t["employee_code"]) if t else None,
                }
            )
        _outbox(
            conn, user.organization_id, "allocation_approved", "academic_term", str(term["id"]),
            {
                "term_id": str(term["id"]),
                "term_name": term["name"],
                "department": department,
                "approved_by": str(user.user_id),
                "assignments": event_assignments,
            },
        )
        _audit(
            conn, user, request, "faculty.allocation.approved", "academic_term", term["id"],
            f"Approved the {department} allocation for {term['name']}: {len(rows)} groups",
            {"department": department, "assignment_ids": [str(i) for i in ids]},
        )
    return {
        "term_id": str(term["id"]),
        "department": department,
        "approved": len(rows),
        "event": "allocation_approved",
        "assignment_ids": [str(i) for i in ids],
        "message": f"Allocation approved for {department} ({term['name']}): {len(rows)} groups.",
    }


@router.get("/assignments.csv")
def assignments_csv(
    request: Request,
    term_id: str | None = None,
    purpose: str | None = None,
    user: CurrentUser = Depends(require_permission("faculty.read")),
) -> Response:
    """Allocation list by department. The export is logged with its purpose."""
    today = date.today()
    purpose_text = (purpose or "").strip()[:120] or "Workload board export"
    with app_connection(user.organization_id) as conn:
        if term_id:
            term = _term_row(conn, term_id)
        else:
            term = conn.execute(
                "SELECT * FROM academic_term ORDER BY starts_on DESC, lower(name) LIMIT 1"
            ).fetchone()
            if term is None:
                raise AppError(404, "NOT_FOUND", "No term exists yet.")
        department, rows, dept_assignments = _load_context(conn, user, term, today)
        by_id = {t["teacher_id"]: t for t in rows}
        lines: list[list[Any]] = [
            [
                "term", "department", "course_code", "course_name", "section", "group_label", "hours",
                "teacher_code", "teacher_name", "teacher_total_hours", "weekly_limit_hours",
                "exception_until", "status",
            ]
        ]
        for a in dept_assignments:
            t = by_id.get(str(a["teacher_id"])) if a["teacher_id"] is not None else None
            lines.append(
                [
                    term["name"],
                    department,
                    str(a["course_code"]),
                    a["course_name"],
                    a["section_name"] or "",
                    a["group_label"],
                    int(a["hours"]),
                    t["employee_code"] if t else "",
                    t["full_name"] if t else "",
                    t["total_hours"] if t else "",
                    t["weekly_limit_hours"] if t else "",
                    t["active_exception"]["ends_on"] if t and t["active_exception"] else "",
                    a["status"],
                ]
            )
        _audit(
            conn, user, request, "faculty.assignments.exported", "academic_term", term["id"],
            f"Exported the {department} assignment list for {term['name']}",
            {
                "term_id": str(term["id"]),
                "department": department,
                "rows": len(dept_assignments),
                "purpose": purpose_text,
            },
        )
    slug = re.sub(r"[^a-z0-9]+", "_", term["name"].lower()).strip("_") or "term"
    return _csv_response(f"faculty_assignments_{slug}.csv", lines)


# ---------- teacher records (head of department) ----------


@router.patch("/teachers/{teacher_id}")
def update_teacher(
    teacher_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    """Set other duties and unavailability (reason category only) for a teacher."""
    if not isinstance(payload, dict) or not payload:
        raise AppError(
            422, "VALIDATION_ERROR", "Send at least one field to change.",
            fields={"body": "send the fields to change"},
        )
    errors: dict[str, str] = {}
    allowed = {"other_duties_hours", "other_duties_note", "unavailable"}
    for key in payload:
        if key not in allowed:
            errors[key] = "Unknown field."
    changes: dict[str, Any] = {}
    if "other_duties_hours" in payload:
        hours = _int_field(payload.get("other_duties_hours"), "other_duties_hours", errors, minimum=0, maximum=20)
        if "other_duties_hours" not in errors:
            changes["other_duties_hours"] = hours
    if "other_duties_note" in payload:
        raw_note = payload.get("other_duties_note")
        note = None if raw_note is None else str(raw_note).strip()
        if note == "":
            note = None
        if note is not None and len(note) > 120:
            errors["other_duties_note"] = "Use at most 120 characters."
        else:
            changes["other_duties_note"] = note
    if "unavailable" in payload:
        try:
            changes["unavailable"] = _parse_unavailable(payload.get("unavailable"))
        except ValueError as exc:
            errors["unavailable"] = str(exc)
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    if not changes:
        raise AppError(
            422, "VALIDATION_ERROR", "Send at least one field to change.", fields={"body": "no known fields"}
        )

    expected = parse_if_match(request)
    target = _uuid_path(teacher_id, "Teacher")
    with app_connection(user.organization_id) as conn:
        department = _hod_department(conn, user)
        row = conn.execute("SELECT * FROM teacher WHERE id = %s FOR UPDATE", (target,)).fetchone()
        if row is None or row["department"] != department:
            raise AppError(404, "NOT_FOUND", "Teacher not found.")
        check_version(expected, row["version"], entity="Teacher")
        sets: list[str] = []
        args: list[Any] = []
        for col, value in changes.items():
            sets.append(f"{col} = %s")
            args.append(json.dumps(value) if col == "unavailable" else value)
        sets += ["version = version + 1", "updated_by = %s"]
        args += [user.user_id, target]
        updated = conn.execute(
            f"UPDATE teacher SET {', '.join(sets)} WHERE id = %s RETURNING *", args
        ).fetchone()
        _audit(
            conn, user, request, "faculty.teacher.updated", "teacher", target,
            f"Changed {row['full_name']}: {', '.join(changes.keys())}",
            {"changed": {k: changes[k] for k in changes}},
        )
    return {"item": _teacher_profile(updated), "message": f"Saved teacher data for {updated['full_name']}."}


@router.post("/teachers/{teacher_id}/qualifications", status_code=201)
def add_qualification(
    teacher_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    """Approve one course for one teacher (qualified list)."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key != "course_id":
            errors[key] = "Unknown field."
    course_uuid = _uuid_field(payload.get("course_id"), "course_id", errors, label="course id")
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    target = _uuid_path(teacher_id, "Teacher")
    with app_connection(user.organization_id) as conn:
        department = _hod_department(conn, user)
        teacher = conn.execute("SELECT * FROM teacher WHERE id = %s", (target,)).fetchone()
        if teacher is None or teacher["department"] != department:
            raise AppError(404, "NOT_FOUND", "Teacher not found.")
        course = conn.execute("SELECT id, code, name FROM course WHERE id = %s", (course_uuid,)).fetchone()
        if course is None:
            raise AppError(
                422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"course_id": "Course not found."}
            )
        existing = conn.execute(
            "SELECT * FROM teacher_qualification WHERE teacher_id = %s AND course_id = %s FOR UPDATE",
            (target, course_uuid),
        ).fetchone()
        if existing is not None and existing["revoked_at"] is None:
            raise AppError(
                409, "DUPLICATE", "This teacher is already qualified for this course.",
                fields={"course_id": "already approved"},
            )
        if existing is not None:
            row = conn.execute(
                "UPDATE teacher_qualification SET revoked_at = NULL, revoked_by = NULL, approved_by = %s, "
                "approved_at = now(), version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
                (user.user_id, user.user_id, existing["id"]),
            ).fetchone()
        else:
            row = conn.execute(
                "INSERT INTO teacher_qualification "
                "(organization_id, teacher_id, course_id, approved_by, approved_at, created_by, updated_by) "
                "VALUES (%s, %s, %s, %s, now(), %s, %s) RETURNING *",
                (user.organization_id, target, course_uuid, user.user_id, user.user_id, user.user_id),
            ).fetchone()
        _audit(
            conn, user, request, "faculty.qualification.approved", "teacher_qualification", row["id"],
            f"Approved {teacher['full_name']} for {course['name']}",
            {"teacher_id": target, "course_id": course_uuid},
        )
        item = {
            "teacher_id": target,
            "course_id": course_uuid,
            "code": str(course["code"]),
            "name": course["name"],
            "approved_at": _iso(row["approved_at"]),
        }
    return {"item": item, "message": f"{teacher['full_name']} is qualified for {course['name']}."}


@router.post("/teachers/{teacher_id}/qualifications/{course_id}/revoke")
def revoke_qualification(
    teacher_id: str,
    course_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    target = _uuid_path(teacher_id, "Teacher")
    course_uuid = _uuid_path(course_id, "Course")
    with app_connection(user.organization_id) as conn:
        department = _hod_department(conn, user)
        teacher = conn.execute("SELECT * FROM teacher WHERE id = %s", (target,)).fetchone()
        if teacher is None or teacher["department"] != department:
            raise AppError(404, "NOT_FOUND", "Teacher not found.")
        row = conn.execute(
            "SELECT * FROM teacher_qualification WHERE teacher_id = %s AND course_id = %s FOR UPDATE",
            (target, course_uuid),
        ).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Qualification not found.")
        if row["revoked_at"] is not None:
            raise AppError(409, "ALREADY_REVOKED", "This qualification is already removed.")
        conn.execute(
            "UPDATE teacher_qualification SET revoked_at = now(), revoked_by = %s, version = version + 1, "
            "updated_by = %s WHERE id = %s",
            (user.user_id, user.user_id, row["id"]),
        )
        course = conn.execute("SELECT code FROM course WHERE id = %s", (course_uuid,)).fetchone()
        code = str(course["code"]) if course else "the course"
        _audit(
            conn, user, request, "faculty.qualification.revoked", "teacher_qualification", row["id"],
            f"Removed qualification of {teacher['full_name']} for {code}",
            {"teacher_id": target, "course_id": course_uuid},
        )
    return {"message": f"Qualification removed: {teacher['full_name']} can no longer be assigned {code}."}


# ---------- load exceptions ----------


@router.get("/load-exceptions")
def list_exceptions(
    request: Request,
    term_id: str | None = None,
    status: str | None = None,
    user: CurrentUser = Depends(require_permission("faculty.read")),
) -> dict:
    with app_connection(user.organization_id) as conn:
        department = _hod_department(conn, user)
        where = ["t.department = %s"]
        args: list[Any] = [department]
        if term_id:
            args.append(_uuid_path(term_id, "Term"))
            where.append("e.term_id = %s")
        if status:
            value = status.strip().lower()
            if value not in ("pending", "approved", "rejected"):
                raise AppError(
                    400, "INVALID_FILTER", "status must be pending, approved or rejected.",
                    fields={"status": "choose pending, approved or rejected"},
                )
            args.append(value)
            where.append("e.status = %s")
        rows = conn.execute(
            _exceptions_query(" AND ".join(where)) + " LIMIT 100", tuple(args)
        ).fetchall()
    return {"items": [_exception_out(r, r["teacher_name"]) for r in rows]}


@router.post("/load-exceptions", status_code=201)
def create_exception(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    """Request extra hours above the weekly limit, with a reason and an end date."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key not in {"teacher_id", "term_id", "extra_hours", "reason", "ends_on"}:
            errors[key] = "Unknown field."
    teacher_uuid = _uuid_field(payload.get("teacher_id"), "teacher_id", errors, label="teacher id")
    term_uuid = _uuid_field(payload.get("term_id"), "term_id", errors, label="term id")
    extra = _int_field(payload.get("extra_hours"), "extra_hours", errors, minimum=1, maximum=20)
    reason_raw = payload.get("reason")
    reason = str(reason_raw).strip() if reason_raw is not None else ""
    if len(reason) < 3 or len(reason) > 300:
        errors["reason"] = "Use a reason of 3 to 300 characters."
    ends_on = _date_field(payload.get("ends_on"), "ends_on", errors)
    today = date.today()
    if ends_on is not None and ends_on < today:
        errors["ends_on"] = "The end date cannot be in the past."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    with app_connection(user.organization_id) as conn:
        department = _hod_department(conn, user)
        teacher = conn.execute("SELECT * FROM teacher WHERE id = %s", (teacher_uuid,)).fetchone()
        if teacher is None or teacher["department"] != department:
            raise AppError(404, "NOT_FOUND", "Teacher not found.")
        term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (term_uuid,)).fetchone()
        if term is None:
            raise AppError(404, "NOT_FOUND", "Term not found.")
        row = conn.execute(
            """
            INSERT INTO load_exception
                (organization_id, teacher_id, term_id, extra_hours, reason, ends_on, status,
                 requested_by, created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s, %s, %s)
            RETURNING id
            """,
            (
                user.organization_id, teacher_uuid, term_uuid, extra, reason, ends_on,
                user.user_id, user.user_id, user.user_id,
            ),
        ).fetchone()
        _audit(
            conn, user, request, "faculty.exception.requested", "load_exception", row["id"],
            f"Requested a load exception for {teacher['full_name']}: +{extra} h until {ends_on.isoformat()}",
            {
                "teacher_id": teacher_uuid, "term_id": term_uuid, "extra_hours": extra,
                "ends_on": ends_on.isoformat(), "reason": reason,
            },
        )
        item = _exception_view(conn, str(row["id"]))
    return {
        "item": item,
        "message": (
            f"Exception requested for {teacher['full_name']}: +{extra} hours until {ends_on.isoformat()}. "
            "Approve it before you assign above the limit."
        ),
    }


@router.post("/load-exceptions/{exception_id}/decision")
def decide_exception(
    exception_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("faculty.assign")),
) -> dict:
    """Approve or reject a load exception (the department head decides)."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key not in {"decision", "note"}:
            errors[key] = "Unknown field."
    decision = str(payload.get("decision") or "").strip().lower()
    if decision not in ("approve", "reject"):
        errors["decision"] = "Choose approve or reject."
    note_raw = payload.get("note")
    note = None if note_raw is None else str(note_raw).strip()
    if note == "":
        note = None
    if note is not None and len(note) > 300:
        errors["note"] = "Use at most 300 characters."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    target = _uuid_path(exception_id, "Load exception")
    today = date.today()
    with app_connection(user.organization_id) as conn:
        department = _hod_department(conn, user)
        row = conn.execute(
            """
            SELECT e.*, t.department, t.full_name AS teacher_name
            FROM load_exception e
            JOIN teacher t ON t.id = e.teacher_id
            WHERE e.id = %s
            FOR UPDATE OF e
            """,
            (target,),
        ).fetchone()
        if row is None or row["department"] != department:
            raise AppError(404, "NOT_FOUND", "Load exception not found.")
        if row["status"] != "pending":
            raise AppError(409, "ALREADY_DECIDED", "This exception was already decided.")
        if decision == "approve" and row["ends_on"] < today:
            raise AppError(
                422, "END_DATE_PASSED", "The end date has passed. Ask for a new exception with a new end date.",
                fields={"ends_on": "the end date has passed"},
            )
        status = "approved" if decision == "approve" else "rejected"
        conn.execute(
            "UPDATE load_exception SET status = %s, decided_by = %s, decided_at = now(), decision_note = %s, "
            "version = version + 1, updated_by = %s WHERE id = %s",
            (status, user.user_id, note, user.user_id, target),
        )
        _audit(
            conn, user, request, f"faculty.exception.{status}", "load_exception", target,
            f"{status.capitalize()} the load exception for {row['teacher_name']}: "
            f"+{row['extra_hours']} h until {row['ends_on'].isoformat()}",
            {
                "teacher_id": str(row["teacher_id"]),
                "extra_hours": int(row["extra_hours"]),
                "ends_on": row["ends_on"].isoformat(),
                "note": note,
            },
        )
        item = _exception_view(conn, target)
    if status == "approved":
        message = (
            f"Load exception approved for {row['teacher_name']}: +{row['extra_hours']} hours "
            f"until {row['ends_on'].isoformat()}."
        )
    else:
        message = f"Load exception rejected for {row['teacher_name']}."
    return {"item": item, "message": message}


# ---------- teacher: my workload ----------


@router.get("/me")
def my_workload(
    term_id: str | None = None,
    user: CurrentUser = Depends(require_permission("workload.read_own")),
) -> dict:
    """The teacher's own load page. No other teacher is shown."""
    today = date.today()
    with app_connection(user.organization_id) as conn:
        teacher = conn.execute(
            "SELECT * FROM teacher WHERE user_id = %s ORDER BY is_active DESC, id LIMIT 1",
            (user.user_id,),
        ).fetchone()
        if teacher is None:
            raise AppError(404, "NOT_FOUND", "Your account is not linked to a teacher record.")
        terms = conn.execute(
            "SELECT * FROM academic_term ORDER BY starts_on DESC, lower(name)"
        ).fetchall()
        term = None
        if term_id:
            term = _term_row(conn, term_id)
        elif terms:
            term = terms[0]
        tid = str(teacher["id"])
        quals = conn.execute(
            """
            SELECT q.course_id, c.code, c.name, q.approved_at
            FROM teacher_qualification q
            JOIN course c ON c.id = q.course_id
            WHERE q.teacher_id = %s AND q.revoked_at IS NULL
            ORDER BY lower(c.code)
            """,
            (tid,),
        ).fetchall()
        assignments: list[dict] = []
        exceptions: list[dict] = []
        active = None
        if term is not None:
            raw = conn.execute(
                """
                SELECT a.*, c.code AS course_code, c.name AS course_name, s.name AS section_name
                FROM teaching_assignment a
                JOIN course c ON c.id = a.course_id
                LEFT JOIN section s ON s.id = a.section_id
                WHERE a.teacher_id = %s AND a.term_id = %s
                ORDER BY lower(c.code), a.group_label
                """,
                (tid, term["id"]),
            ).fetchall()
            assignments = [
                {
                    "assignment_id": str(a["id"]),
                    "term_id": str(a["term_id"]),
                    "course_id": str(a["course_id"]),
                    "course_code": str(a["course_code"]),
                    "course_name": a["course_name"],
                    "section_id": str(a["section_id"]) if a["section_id"] else None,
                    "section_name": a["section_name"],
                    "group_label": a["group_label"],
                    "hours": int(a["hours"]),
                    "status": a["status"],
                    "department": a["department"],
                }
                for a in raw
            ]
            active = _active_exception(conn, tid, str(term["id"]), today)
            exceptions = conn.execute(
                "SELECT * FROM load_exception WHERE teacher_id = %s AND term_id = %s "
                "ORDER BY created_at DESC, id DESC",
                (tid, term["id"]),
            ).fetchall()
    duties = int(teacher["other_duties_hours"])
    teaching = sum(a["hours"] for a in assignments)
    total = teaching + duties
    limit = int(teacher["weekly_limit_hours"])
    extra = int(active["extra_hours"]) if active else 0
    allowed = limit + extra
    return {
        "teacher": _teacher_profile(teacher),
        "term": _term_out(term) if term is not None else None,
        "terms": [_term_out(t) for t in terms],
        "load": {
            "teaching_hours": teaching,
            "other_duties_hours": duties,
            "total_hours": total,
            "weekly_limit_hours": limit,
            "exception_extra_hours": extra,
            "allowed_hours": allowed,
            "remaining_hours": allowed - total,
            "above_limit": total > allowed,
            "over_by_hours": max(0, total - allowed),
            "active_exception": _exception_out(active),
        },
        "assignments": assignments,
        "exceptions": [_exception_out(e) for e in exceptions],
        "qualifications": [
            {
                "course_id": str(q["course_id"]),
                "code": str(q["code"]),
                "name": q["name"],
                "approved_at": _iso(q["approved_at"]),
            }
            for q in quals
        ],
        "unavailable_reasons": UNAVAILABLE_REASONS,
    }
