"""TimeTable AI (PRD 3.4, 6.2 CI-M2, 9.4 CI-S4, 12.5).

What lives here:
- Timetable versions of a term: draft -> submitted -> approved -> published
  (one published version per term). Teachers see only the published version.
- Meetings and the hour rows (meeting_slot) that the database unique rules guard:
  (version, slot, teacher), (version, slot, room), (version, slot, section, group)
  and the whole-section vs own-group trigger.
- Quick capacity check before generate (AC3): stop before the algorithm with
  "Laboratory hours needed: 34. Available: 30." (422 NOT_SOLVABLE).
- Generate: pure solver in timetable_engine, keeps locked meetings.
- Repair selected conflicts: 202 with a job result and a new draft version
  (AC2: split B1/B2 of 17, 0 conflicts, at most 2 changed meetings). Needs
  Idempotency-Key.
- Manual move: refused with 422 HARD_RULE and the reason.
- Lock, compare versions, submit -> approve (403 SELF_APPROVAL) -> publish.
- ICS and PDF per section, and for the teacher's own published timetable.
- student_enrolled event: capacity check for that section only; store the
  conflict on the published version and open a draft when none exists.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import Response

from .auth import CurrentUser, get_current_user, require_permission
from .db import app_connection, connection, write_audit
from .errors import AppError
from .pdf_tools import simple_pdf
from .permissions import has_permission
from .timetable_engine import (
    KIND_LABELS,
    RepairError,
    capacity_check,
    check_hard_rules,
    generate_schedule,
    largest_room,
    propose_repair,
    room_fits_kind,
    room_size_error,
    slot_label,
    soft_penalty,
    valid_starts,
)
from .versioning import check_version, parse_if_match

router = APIRouter(prefix="/timetables")
jobs_router = APIRouter()

READ_PERMS = ("timetable.read", "timetable.approve", "timetable.publish")
SLOT_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


def require_any(*permissions: str):
    """Dependency: the signed-in user needs at least one of these permissions."""

    def dependency(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not any(has_permission(user.role_code, p) for p in permissions):
            raise AppError(403, "FORBIDDEN", "Your role cannot do this action.")
        return user

    return dependency


def require_read() -> Any:
    return require_any(*READ_PERMS)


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


def _slot_time(value: Any) -> str:
    return str(value)[:5]


# ---------- snapshot and loaders (work with any connection) ----------


def _snapshot(conn, org_id: str, term_id: str | None = None, reference: list[dict] | None = None) -> dict:
    slots: dict[str, dict] = {}
    for r in conn.execute(
        "SELECT * FROM time_slot WHERE organization_id = %s ORDER BY day_of_week, period", (org_id,)
    ).fetchall():
        start = _slot_time(r["start_time"])
        slots[str(r["id"])] = {
            "id": str(r["id"]),
            "day_of_week": int(r["day_of_week"]),
            "day_name": r["day_name"],
            "period": int(r["period"]),
            "start_time": start,
            "end_time": _slot_time(r["end_time"]),
            "label": f"{r['day_name']} {start}",
        }
    slot_grid = {(s["day_of_week"], s["period"]): sid for sid, s in slots.items()}

    rooms: dict[str, dict] = {}
    for r in conn.execute(
        "SELECT * FROM room WHERE organization_id = %s AND is_active ORDER BY code", (org_id,)
    ).fetchall():
        rooms[str(r["id"])] = {
            "id": str(r["id"]),
            "code": str(r["code"]),
            "name": r["name"],
            "capacity": int(r["capacity"]),
            "kind": r["kind"],
            "is_active": bool(r["is_active"]),
        }

    counts = {
        str(r["section_id"]): int(r["n"])
        for r in conn.execute(
            "SELECT section_id, count(*) AS n FROM student WHERE organization_id = %s "
            "AND section_id IS NOT NULL AND status = 'enrolled' GROUP BY section_id",
            (org_id,),
        ).fetchall()
    }
    sections: dict[str, dict] = {}
    for r in conn.execute(
        "SELECT s.id, s.name, s.capacity, i.name AS intake_name, p.code AS programme_code "
        "FROM section s JOIN intake i ON i.id = s.intake_id JOIN programme p ON p.id = i.programme_id "
        "WHERE s.organization_id = %s ORDER BY p.code, s.name",
        (org_id,),
    ).fetchall():
        sid = str(r["id"])
        # Size = enrolled students, never below the section capacity (the planned intake).
        students = max(counts.get(sid, 0), int(r["capacity"]))
        sections[sid] = {
            "id": sid,
            "name": r["name"],
            "capacity": int(r["capacity"]),
            "students": students,
            "intake_name": r["intake_name"],
            "programme_code": str(r["programme_code"]),
            "label": f"{r['programme_code']} Section {r['name']}",
        }

    quals: dict[str, list[str]] = defaultdict(list)
    for r in conn.execute(
        "SELECT teacher_id, course_id FROM teacher_qualification WHERE organization_id = %s AND revoked_at IS NULL",
        (org_id,),
    ).fetchall():
        quals[str(r["teacher_id"])].append(str(r["course_id"]))
    extras: dict[str, int] = {}
    for r in conn.execute(
        "SELECT teacher_id, max(extra_hours) AS extra FROM load_exception WHERE organization_id = %s "
        "AND status = 'approved' AND ends_on >= CURRENT_DATE AND (term_id = %s OR term_id IS NULL) "
        "GROUP BY teacher_id",
        (org_id, term_id),
    ).fetchall():
        extras[str(r["teacher_id"])] = int(r["extra"])

    teachers: dict[str, dict] = {}
    for r in conn.execute(
        "SELECT * FROM teacher WHERE organization_id = %s ORDER BY is_active DESC, lower(full_name), id", (org_id,)
    ).fetchall():
        tid = str(r["id"])
        teachers[tid] = {
            "id": tid,
            "name": r["full_name"],
            "employee_code": str(r["employee_code"]),
            "weekly_limit_hours": int(r["weekly_limit_hours"]),
            "other_duties_hours": int(r["other_duties_hours"]),
            "unavailable": r["unavailable"] or [],
            "is_active": bool(r["is_active"]),
            "department": r["department"],
            "qualified_course_ids": quals.get(tid, []),
            "extra_hours": extras.get(tid, 0),
        }

    courses: dict[str, dict] = {}
    for r in conn.execute(
        "SELECT id, code, name, weekly_hours FROM course WHERE organization_id = %s ORDER BY lower(code)", (org_id,)
    ).fetchall():
        courses[str(r["id"])] = {
            "id": str(r["id"]),
            "code": str(r["code"]),
            "name": r["name"],
            "weekly_hours": int(r["weekly_hours"]),
        }

    return {
        "slots": slots,
        "slot_grid": slot_grid,
        "rooms": rooms,
        "teachers": teachers,
        "sections": sections,
        "courses": courses,
        "reference": reference,
        "term_id": term_id,
        "organization_id": org_id,
    }


_MEETING_SELECT = """
    SELECT m.*, t.full_name AS teacher_name, t.employee_code AS teacher_code,
           r.code AS room_code, r.name AS room_name, r.capacity AS room_capacity, r.kind AS room_type,
           c.code AS course_code, c.name AS course_name, s.name AS section_name
    FROM meeting m
    JOIN teacher t ON t.id = m.teacher_id
    JOIN room r ON r.id = m.room_id
    JOIN course c ON c.id = m.course_id
    JOIN section s ON s.id = m.section_id
"""


def _meeting_dicts(conn, org_id: str, version_id: str, *, teacher_id: str | None = None, section_id: str | None = None) -> list[dict]:
    where = " WHERE m.organization_id = %s AND m.version_id = %s"
    args: list[Any] = [org_id, version_id]
    if teacher_id:
        where += " AND m.teacher_id = %s"
        args.append(teacher_id)
    if section_id:
        where += " AND m.section_id = %s"
        args.append(section_id)
    rows = conn.execute(_MEETING_SELECT + where + " ORDER BY r.code, lower(c.code), c.id, s.name, m.group_key, m.id", args).fetchall()
    slot_map: dict[str, list[str]] = defaultdict(list)
    for r in conn.execute(
        "SELECT ms.meeting_id, ms.slot_id FROM meeting_slot ms JOIN time_slot ts ON ts.id = ms.slot_id "
        "WHERE ms.organization_id = %s AND ms.version_id = %s ORDER BY ts.day_of_week, ts.period",
        (org_id, version_id),
    ).fetchall():
        slot_map[str(r["meeting_id"])].append(str(r["slot_id"]))
    out: list[dict] = []
    for r in rows:
        mid = str(r["id"])
        slot_ids = slot_map.get(mid) or [str(r["slot_id"])]
        out.append(
            {
                "id": mid,
                "section_id": str(r["section_id"]),
                "section_name": r["section_name"],
                "section_label": f"Section {r['section_name']}",
                "course_id": str(r["course_id"]),
                "course_code": str(r["course_code"]),
                "course_name": r["course_name"],
                "teacher_id": str(r["teacher_id"]),
                "teacher_name": r["teacher_name"],
                "teacher_code": str(r["teacher_code"]),
                "room_id": str(r["room_id"]),
                "room_code": str(r["room_code"]),
                "room_name": r["room_name"],
                "room_capacity": int(r["room_capacity"]),
                "room_type": r["room_type"],
                "slot_id": slot_ids[0],
                "slot_ids": slot_ids,
                "kind": r["kind"],
                "room_kind": r["room_kind"],
                "duration_hours": int(r["duration_hours"]),
                "group_label": r["group_label"],
                "group": r["group_label"] or "Whole section",
                "group_key": r["group_key"],
                "students": int(r["students"]),
                "locked": bool(r["locked"]),
                "version": int(r["version"]),
            }
        )
    return out


def _version_row(conn, version_id: str):
    row = conn.execute("SELECT * FROM timetable_version WHERE id = %s", (version_id,)).fetchone()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Timetable version not found.")
    return row


def _term_row(conn, term_id: str):
    term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (term_id,)).fetchone()
    if term is None:
        raise AppError(404, "NOT_FOUND", "Term not found.")
    return term


def _version_summary(conn, row, *, conflicts: list[dict] | None = None, meeting_count: int | None = None) -> dict:
    term = conn.execute("SELECT name FROM academic_term WHERE id = %s", (row["term_id"],)).fetchone()
    names: dict[str, str] = {}
    ids = [row["submitted_by"], row["approved_by"], row["published_by"]]
    for uid in [i for i in ids if i]:
        if uid not in names:
            u = conn.execute("SELECT full_name FROM app_user WHERE id = %s", (uid,)).fetchone()
            names[uid] = u["full_name"] if u else ""
    if conflicts is None:
        conflicts = row["conflicts"] or []
    if meeting_count is None:
        meeting_count = conn.execute(
            "SELECT count(*) AS n FROM meeting WHERE version_id = %s", (row["id"],)
        ).fetchone()["n"]
    return {
        "id": str(row["id"]),
        "term_id": str(row["term_id"]),
        "term_name": term["name"] if term else None,
        "version_no": int(row["version_no"]),
        "status": row["status"],
        "parent_version_id": str(row["parent_version_id"]) if row["parent_version_id"] else None,
        "conflict_count": len(conflicts),
        "hard_conflicts": len([c for c in conflicts if c.get("severity", "hard") == "hard"]),
        "meeting_count": int(meeting_count),
        "submitted_by": str(row["submitted_by"]) if row["submitted_by"] else None,
        "submitted_by_name": names.get(row["submitted_by"]),
        "submitted_at": _iso(row["submitted_at"]),
        "approved_by": str(row["approved_by"]) if row["approved_by"] else None,
        "approved_by_name": names.get(row["approved_by"]),
        "approved_at": _iso(row["approved_at"]),
        "published_by": str(row["published_by"]) if row["published_by"] else None,
        "published_by_name": names.get(row["published_by"]),
        "published_at": _iso(row["published_at"]),
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
        "version": int(row["version"]),
    }


def _view(conn, version_id: str) -> dict:
    row = _version_row(conn, version_id)
    org_id = str(row["organization_id"])
    term_id = str(row["term_id"])
    term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (term_id,)).fetchone()
    published = conn.execute(
        "SELECT id FROM timetable_version WHERE term_id = %s AND status = 'published' AND id <> %s",
        (term_id, row["id"]),
    ).fetchone()
    reference = _meeting_dicts(conn, org_id, str(published["id"])) if published else None
    snap = _snapshot(conn, org_id, term_id, reference=reference)
    meetings = _meeting_dicts(conn, org_id, version_id)
    conflicts = check_hard_rules(meetings, snap)
    soft = soft_penalty(meetings, snap, reference=reference)
    by_meeting: dict[str, list[str]] = defaultdict(list)
    for c in conflicts:
        for mid in c["meeting_ids"]:
            by_meeting[mid].append(c["id"])
    for m in meetings:
        mid = m["id"]
        m["conflict_ids"] = by_meeting.get(mid, [])
        m["has_conflict"] = bool(m["conflict_ids"])
        slot = snap["slots"].get(m["slot_ids"][0]) or {}
        m["day_of_week"] = int(slot.get("day_of_week", 0))
        m["day_name"] = slot.get("day_name")
        m["period"] = int(slot.get("period", 0))
        m["start_time"] = slot.get("start_time")
        m["end_time"] = snap["slots"].get(m["slot_ids"][-1], {}).get("end_time")
        m["slot_label"] = slot_label(snap, m["slot_ids"][0])
    return {
        "version": _version_summary(conn, row, conflicts=conflicts, meeting_count=len(meetings)),
        "term": {
            "id": str(term["id"]),
            "name": term["name"],
            "starts_on": _iso(term["starts_on"]),
            "ends_on": _iso(term["ends_on"]),
        }
        if term
        else None,
        "meetings": meetings,
        "conflicts": conflicts,
        "hard_conflicts": len(conflicts),
        "soft": soft,
        "slots": sorted(snap["slots"].values(), key=lambda s: (s["day_of_week"], s["period"])),
        "rooms": sorted(snap["rooms"].values(), key=lambda r: str(r["code"])),
        "sections": sorted(snap["sections"].values(), key=lambda s: (s["programme_code"], s["name"])),
        "teachers": sorted(snap["teachers"].values(), key=lambda t: str(t["employee_code"])),
        "courses": sorted(snap["courses"].values(), key=lambda c: c["code"]),
    }


# ---------- persistence helpers ----------


def _insert_meeting(conn, org_id: str, version_id: str, m: dict, user_id: str | None = None) -> str:
    slot_ids = [str(s) for s in (m.get("slot_ids") or [m["slot_id"]])]
    try:
        new_id = conn.execute(
            """
            INSERT INTO meeting
                (organization_id, version_id, section_id, course_id, teacher_id, room_id, slot_id,
                 kind, room_kind, duration_hours, group_label, students, locked, created_by, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                org_id,
                version_id,
                str(m["section_id"]),
                str(m["course_id"]),
                str(m["teacher_id"]),
                str(m["room_id"]),
                slot_ids[0],
                m.get("kind", "theory"),
                m.get("room_kind", "classroom"),
                int(m.get("duration_hours", 1)),
                m.get("group_label"),
                int(m.get("students", 0)),
                bool(m.get("locked", False)),
                user_id,
                user_id,
            ),
        ).fetchone()["id"]
        for sid in slot_ids:
            conn.execute(
                """
                INSERT INTO meeting_slot
                    (organization_id, version_id, meeting_id, slot_id, section_id, teacher_id, room_id, group_key)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    org_id,
                    version_id,
                    new_id,
                    sid,
                    str(m["section_id"]),
                    str(m["teacher_id"]),
                    str(m["room_id"]),
                    m.get("group_label") or "*",
                ),
            )
    except psycopg.errors.UniqueViolation as exc:
        raise AppError(
            422,
            "HARD_RULE",
            "This meeting clashes with another meeting in the same slot.",
            fields={"slot": "Teacher, room or section is busy in this slot."},
        ) from exc
    return str(new_id)


def _delete_unlocked_meetings(conn, org_id: str, version_id: str) -> None:
    conn.execute(
        "DELETE FROM meeting_slot WHERE organization_id = %s AND version_id = %s "
        "AND meeting_id IN (SELECT id FROM meeting WHERE version_id = %s AND locked = false)",
        (org_id, version_id, version_id),
    )
    conn.execute(
        "DELETE FROM meeting WHERE organization_id = %s AND version_id = %s AND locked = false",
        (org_id, version_id),
    )


def _copy_version_meetings(conn, org_id: str, source_version_id: str, dest_version_id: str, user_id: str | None = None) -> int:
    meetings = _meeting_dicts(conn, org_id, source_version_id)
    for m in meetings:
        _insert_meeting(conn, org_id, dest_version_id, m, user_id)
    return len(meetings)


def _store_conflicts(conn, version_id: str, conflicts: list[dict]) -> None:
    conn.execute(
        "UPDATE timetable_version SET conflicts = %s::jsonb WHERE id = %s",
        (json.dumps(conflicts, default=str), version_id),
    )


def _next_version_no(conn, term_id: str) -> int:
    return int(
        conn.execute(
            "SELECT COALESCE(max(version_no), 0) + 1 AS n FROM timetable_version WHERE term_id = %s", (term_id,)
        ).fetchone()["n"]
    )


def _fingerprint(m: dict) -> tuple:
    return (
        str(m["section_id"]),
        str(m["course_id"]),
        m.get("group_label") or "*",
        m.get("kind", "theory"),
        int(m.get("duration_hours", 1)),
        tuple(sorted(str(s) for s in (m.get("slot_ids") or [m["slot_id"]]))),
        str(m["room_id"]),
        str(m["teacher_id"]),
        int(m.get("students", 0)),
    )


def _job_out(row) -> dict:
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
    }


# ---------- deriving planned meetings from assignments ----------


def _course_requirements(conn, org_id: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for r in conn.execute(
        "SELECT * FROM course_requirement WHERE organization_id = %s ORDER BY course_id, kind DESC", (org_id,)
    ).fetchall():
        out[str(r["course_id"])].append(
            {
                "kind": r["kind"],
                "weekly_hours": int(r["weekly_hours"]),
                "session_hours": int(r["session_hours"]),
                "room_kind": r["room_kind"],
            }
        )
    return out


def _planned_from_assignments(conn, snap: dict, term_id: str) -> list[dict]:
    org_id = snap["organization_id"]
    reqs = _course_requirements(conn, org_id)
    rows = conn.execute(
        """
        SELECT a.id, a.course_id, a.section_id, a.teacher_id, a.group_label, a.hours,
               c.weekly_hours
        FROM teaching_assignment a JOIN course c ON c.id = a.course_id
        WHERE a.organization_id = %s AND a.term_id = %s AND a.teacher_id IS NOT NULL AND a.section_id IS NOT NULL
        ORDER BY c.code, a.section_id, a.group_label
        """,
        (org_id, term_id),
    ).fetchall()
    if not rows:
        return []
    group_counts: dict[tuple[str, str], int] = {}
    for r in conn.execute(
        "SELECT course_id, section_id, count(DISTINCT group_label) AS n FROM teaching_assignment "
        "WHERE organization_id = %s AND term_id = %s AND section_id IS NOT NULL GROUP BY course_id, section_id",
        (org_id, term_id),
    ).fetchall():
        group_counts[(str(r["course_id"]), str(r["section_id"]))] = int(r["n"])
    planned: list[dict] = []
    for a in rows:
        sid = str(a["section_id"])
        cid = str(a["course_id"])
        section = snap["sections"].get(sid)
        if section is None:
            continue
        students = int(section["students"])
        requirements = reqs.get(cid) or [
            {"kind": "theory", "weekly_hours": int(a["weekly_hours"]), "session_hours": 1, "room_kind": "classroom"}
        ]
        if a["group_label"] == section["name"]:
            for req in requirements:
                duration = int(req["session_hours"])
                count = max(1, int(req["weekly_hours"]) // duration)
                for index in range(count):
                    planned.append(
                        {
                            "key": f"{cid}:{sid}:*:{req['kind']}:{index}",
                            "section_id": sid,
                            "course_id": cid,
                            "teacher_id": str(a["teacher_id"]),
                            "kind": req["kind"],
                            "room_kind": req["room_kind"],
                            "duration_hours": duration,
                            "group_label": None,
                            "students": students,
                        }
                    )
        else:
            n_groups = max(1, group_counts.get((cid, sid), 1))
            size = math.ceil(students / n_groups)
            lab = next((r for r in requirements if r["kind"] == "lab"), None)
            if lab is not None:
                kind, duration, room_kind = "lab", int(lab["session_hours"]), lab["room_kind"]
            else:
                kind, duration, room_kind = "theory", 1, "classroom"
            count = max(1, int(a["hours"]) // duration)
            for index in range(count):
                planned.append(
                    {
                        "key": f"{cid}:{sid}:{a['group_label']}:{kind}:{index}",
                        "section_id": sid,
                        "course_id": cid,
                        "teacher_id": str(a["teacher_id"]),
                        "kind": kind,
                        "room_kind": room_kind,
                        "duration_hours": duration,
                        "group_label": a["group_label"],
                        "students": size,
                    }
                )
    return planned


def _planned_from_version(meetings: list[dict]) -> list[dict]:
    return [
        {
            "key": f"{m['course_id']}:{m['section_id']}:{m.get('group_label') or '*'}:{m.get('kind', 'theory')}:{i}",
            "section_id": str(m["section_id"]),
            "course_id": str(m["course_id"]),
            "teacher_id": str(m["teacher_id"]),
            "kind": m.get("kind", "theory"),
            "room_kind": m.get("room_kind", "classroom"),
            "duration_hours": int(m.get("duration_hours", 1)),
            "group_label": m.get("group_label"),
            "students": int(m.get("students", 0)),
        }
        for i, m in enumerate(meetings)
    ]


def _section_capacity(conn, org_id: str, section_id: str) -> dict | None:
    sec = conn.execute(
        "SELECT id, name, capacity FROM section WHERE organization_id = %s AND id = %s", (org_id, section_id)
    ).fetchone()
    if sec is None:
        return None
    snap = _snapshot(conn, org_id)
    section = snap["sections"][str(sec["id"])]
    students = int(section["students"])
    checks = []
    for kind in ("lab", "classroom"):
        best = largest_room(snap["rooms"], kind)
        if best is None:
            continue
        checks.append(
            {
                "room_kind": kind,
                "needed": students,
                "available": int(best["capacity"]),
                "ok": students <= int(best["capacity"]),
            }
        )
    short = [c for c in checks if not c["ok"]]
    result: dict[str, Any] = {
        "section_id": str(sec["id"]),
        "section_name": sec["name"],
        "section_label": f"Section {sec['name']}",
        "students": students,
        "ok": not short,
        "checks": checks,
        "shortfall": 0,
        "room_kind": None,
        "message": f"Section {sec['name']} fits: {students} students.",
    }
    if short:
        c = short[0]
        result.update(
            {
                "ok": False,
                "room_kind": c["room_kind"],
                "available": c["available"],
                "shortfall": c["needed"] - c["available"],
                "code": "ROOM_CAPACITY",
                "message": room_size_error(snap, str(sec["id"]), students, c["room_kind"]),
            }
        )
    return result


# ---------- terms and versions ----------


@router.get("/terms")
def list_terms(user: CurrentUser = Depends(require_read())) -> dict:
    with app_connection(user.organization_id) as conn:
        rows = conn.execute("SELECT * FROM academic_term ORDER BY starts_on DESC, lower(name)").fetchall()
    return {
        "items": [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "starts_on": _iso(r["starts_on"]),
                "ends_on": _iso(r["ends_on"]),
                "is_active": bool(r["is_active"]),
                "version": int(r["version"]),
            }
            for r in rows
        ]
    }


@router.get("/versions")
def list_versions(term_id: str | None = None, user: CurrentUser = Depends(require_read())) -> dict:
    with app_connection(user.organization_id) as conn:
        if term_id:
            term = _term_row(conn, _uuid_path(term_id, "Term"))
        else:
            term = conn.execute("SELECT * FROM academic_term ORDER BY starts_on DESC, lower(name) LIMIT 1").fetchone()
            if term is None:
                return {"term": None, "items": []}
        rows = conn.execute(
            "SELECT * FROM timetable_version WHERE term_id = %s ORDER BY version_no DESC", (term["id"],)
        ).fetchall()
        items = [_version_summary(conn, r) for r in rows]
    return {
        "term": {"id": str(term["id"]), "name": term["name"], "starts_on": _iso(term["starts_on"]), "ends_on": _iso(term["ends_on"])},
        "items": items,
    }


@router.post("/versions", status_code=201)
def create_version(
    request: Request,
    payload: dict = Body(default_factory=dict),
    user: CurrentUser = Depends(require_permission("timetable.edit")),
) -> dict:
    """New draft version. Copies the source version (latest by default)."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key not in {"term_id", "from_version_id"}:
            errors[key] = "Unknown field."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    with app_connection(user.organization_id) as conn:
        source = None
        term = None
        if payload.get("from_version_id"):
            source = _version_row(conn, _uuid_path(str(payload["from_version_id"]), "Version"))
            term = _term_row(conn, str(source["term_id"]))
        if payload.get("term_id"):
            term = _term_row(conn, _uuid_path(str(payload["term_id"]), "Term"))
        if term is None:
            term = conn.execute("SELECT * FROM academic_term ORDER BY starts_on DESC, lower(name) LIMIT 1").fetchone()
        if term is None:
            raise AppError(422, "VALIDATION_ERROR", "Add a term first.", fields={"term_id": "No term exists."})
        if source is None:
            source = conn.execute(
                "SELECT * FROM timetable_version WHERE term_id = %s ORDER BY version_no DESC LIMIT 1", (term["id"],)
            ).fetchone()
        version_no = _next_version_no(conn, str(term["id"]))
        row = conn.execute(
            "INSERT INTO timetable_version (organization_id, term_id, version_no, status, parent_version_id, created_by, updated_by) "
            "VALUES (%s, %s, %s, 'draft', %s, %s, %s) RETURNING *",
            (user.organization_id, term["id"], version_no, source["id"] if source else None, user.user_id, user.user_id),
        ).fetchone()
        copied = 0
        if source is not None:
            copied = _copy_version_meetings(conn, user.organization_id, str(source["id"]), str(row["id"]), user.user_id)
        snap = _snapshot(conn, user.organization_id, str(term["id"]))
        meetings = _meeting_dicts(conn, user.organization_id, str(row["id"]))
        conflicts = check_hard_rules(meetings, snap)
        _store_conflicts(conn, str(row["id"]), conflicts)
        _audit(
            conn, user, request, "timetable.version.created", "timetable_version", row["id"],
            f"Created timetable version {version_no} for {term['name']} (copied {copied} meetings)",
            {"term_id": str(term["id"]), "source_version_id": str(source["id"]) if source else None},
        )
        view = _view(conn, str(row["id"]))
    view["message"] = f"Version {version_no} draft created."
    return view


@router.get("/versions/{version_id}")
def get_version(version_id: str, user: CurrentUser = Depends(require_read())) -> dict:
    vid = _uuid_path(version_id, "Version")
    with app_connection(user.organization_id) as conn:
        return _view(conn, vid)


@router.post("/versions/{version_id}/check")
def check_version_rules(
    version_id: str,
    request: Request,
    user: CurrentUser = Depends(require_read()),
) -> dict:
    vid = _uuid_path(version_id, "Version")
    with app_connection(user.organization_id) as conn:
        row = _version_row(conn, vid)
        view = _view(conn, vid)
        if row["status"] == "draft":
            _store_conflicts(conn, vid, view["conflicts"])
            conn.execute(
                "UPDATE timetable_version SET version = version + 1, updated_by = %s WHERE id = %s",
                (user.user_id, vid),
            )
    return {
        "version_id": vid,
        "conflicts": view["conflicts"],
        "hard_conflicts": view["hard_conflicts"],
        "soft": view["soft"],
        "message": f"{view['hard_conflicts']} hard conflicts.",
    }


# ---------- generate ----------


@router.post("/versions/{version_id}/generate")
def generate(
    version_id: str,
    request: Request,
    payload: dict = Body(default_factory=dict),
    user: CurrentUser = Depends(require_permission("timetable.generate")),
) -> dict:
    """Check room capacity first (AC3), then place the meetings with the solver."""
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    vid = _uuid_path(version_id, "Version")
    with app_connection(user.organization_id) as conn:
        row = _version_row(conn, vid)
        if row["status"] != "draft":
            raise AppError(409, "INVALID_STATE", "Only a draft version can be generated. Create a new draft first.")
        org_id = user.organization_id
        term_id = str(row["term_id"])
        published = conn.execute(
            "SELECT id FROM timetable_version WHERE term_id = %s AND status = 'published'", (term_id,)
        ).fetchone()
        reference = _meeting_dicts(conn, org_id, str(published["id"])) if published else None
        snap = _snapshot(conn, org_id, term_id, reference=reference)
        existing = _meeting_dicts(conn, org_id, vid)
        locked = [m for m in existing if m["locked"]]
        planned = _planned_from_version([m for m in existing if not m["locked"]])
        if not planned and not locked:
            planned = _planned_from_assignments(conn, snap, term_id)

        # Quick capacity check: stop before the algorithm (AC3).
        shortfall = capacity_check(planned + locked, snap["rooms"])
        if shortfall is not None:
            conn.execute(
                "INSERT INTO timetable_job (organization_id, kind, status, version_id, request, error, created_by, updated_by) "
                "VALUES (%s, 'generate', 'failed', %s, %s::jsonb, %s::jsonb, %s, %s)",
                (org_id, vid, json.dumps({"planned": len(planned)}), json.dumps(shortfall), user.user_id, user.user_id),
            )
            _audit(
                conn, user, request, "timetable.generate.stopped", "timetable_version", vid,
                f"Generate stopped before the algorithm: {shortfall['message']}", shortfall,
            )
            raise AppError(422, "NOT_SOLVABLE", shortfall["message"], fields=shortfall["fields"])

        result = generate_schedule(planned, snap, locked=locked, reference=reference)
        if result["unplaced"]:
            message = f"Placing did not finish within the limit. {len(result['unplaced'])} meetings are not placed."
            conn.execute(
                "INSERT INTO timetable_job (organization_id, kind, status, version_id, request, error, created_by, updated_by) "
                "VALUES (%s, 'generate', 'failed', %s, %s::jsonb, %s::jsonb, %s, %s)",
                (org_id, vid, json.dumps({"planned": len(planned)}), json.dumps({"code": "NOT_SOLVABLE", "message": message}), user.user_id, user.user_id),
            )
            raise AppError(
                422, "NOT_SOLVABLE", message,
                fields={"meetings": f"{len(result['unplaced'])} meetings need a slot, room or teacher."},
            )

        _delete_unlocked_meetings(conn, org_id, vid)
        for m in result["meetings"]:
            if m.get("locked"):
                continue
            _insert_meeting(conn, org_id, vid, m, user.user_id)
        snap_after = _snapshot(conn, org_id, term_id, reference=reference)
        saved = _meeting_dicts(conn, org_id, vid)
        conflicts = check_hard_rules(saved, snap_after)
        conn.execute(
            "UPDATE timetable_version SET conflicts = %s::jsonb, version = version + 1, updated_by = %s WHERE id = %s",
            (json.dumps(conflicts, default=str), user.user_id, vid),
        )
        summary = {
            "placed": len(result["meetings"]),
            "unplaced": 0,
            "steps": result["steps"],
            "stopped": result["stopped"],
            "hard_conflicts": len(conflicts),
        }
        job = conn.execute(
            "INSERT INTO timetable_job (organization_id, kind, status, version_id, request, result, created_by, updated_by) "
            "VALUES (%s, 'generate', 'completed', %s, %s::jsonb, %s::jsonb, %s, %s) RETURNING *",
            (
                org_id, vid, json.dumps({"planned": len(planned)}), json.dumps(summary, default=str), user.user_id, user.user_id,
            ),
        ).fetchone()
        _audit(
            conn, user, request, "timetable.generated", "timetable_version", vid,
            f"Generated version {row['version_no']}: {summary['placed']} meetings placed, {len(conflicts)} hard conflicts",
            summary,
        )
        view = _view(conn, vid)
    return {
        "job": _job_out(job),
        "status": "completed",
        "hard_conflicts": len(conflicts),
        "placed": summary["placed"],
        "message": f"Placed {summary['placed']} meetings. {len(conflicts)} hard conflicts.",
        "view": view,
    }


# ---------- repair (202 + Idempotency-Key) ----------


def _job_by_key(conn, org_id: str, idem_key: str):
    return conn.execute(
        "SELECT * FROM timetable_job WHERE organization_id = %s AND idem_key = %s", (org_id, idem_key)
    ).fetchone()


@router.post("/versions/{version_id}/repairs", status_code=202)
def repair_conflicts(
    version_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("timetable.edit")),
) -> dict:
    """Repair selected conflicts. Returns 202 with the job result and a new draft version."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    allowed = {"conflict_ids", "allow_split", "max_changes"}
    for key in payload:
        if key not in allowed:
            errors[key] = "Unknown field."
    conflict_ids = payload.get("conflict_ids")
    if not isinstance(conflict_ids, list) or not conflict_ids:
        errors["conflict_ids"] = "Choose one or more conflicts."
    allow_split = payload.get("allow_split", True)
    if not isinstance(allow_split, bool):
        errors["allow_split"] = "Must be true or false."
    max_changes = payload.get("max_changes")
    if max_changes is not None:
        if isinstance(max_changes, bool) or not isinstance(max_changes, int) or max_changes < 1 or max_changes > 500:
            errors["max_changes"] = "Must be a whole number from 1 to 500."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    idem_key = (request.headers.get("idempotency-key") or "").strip()
    if not idem_key or len(idem_key) > 100:
        raise AppError(
            422, "VALIDATION_ERROR", "Send an Idempotency-Key header (a short unique text).",
            fields={"Idempotency-Key": "Required, up to 100 characters."},
        )
    vid = _uuid_path(version_id, "Version")
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        existing_job = _job_by_key(conn, org_id, idem_key)
        if existing_job is not None:
            if existing_job["status"] == "failed" and existing_job["error"]:
                err = existing_job["error"]
                raise AppError(422, err.get("code", "NOT_SOLVABLE"), err.get("message", "The repair failed."), fields=err.get("fields"))
            return existing_job["result"]
        row = _version_row(conn, vid)
        if row["status"] != "draft":
            raise AppError(409, "INVALID_STATE", "Only a draft version can be repaired. Create a new draft first.")
        term_id = str(row["term_id"])
        published = conn.execute(
            "SELECT id FROM timetable_version WHERE term_id = %s AND status = 'published'", (term_id,)
        ).fetchone()
        reference = _meeting_dicts(conn, org_id, str(published["id"])) if published else None
        snap = _snapshot(conn, org_id, term_id, reference=reference)
        meetings = _meeting_dicts(conn, org_id, vid)
        try:
            result = propose_repair(
                meetings, snap, [str(c) for c in conflict_ids],
                allow_split=allow_split, max_changes=max_changes,
            )
        except RepairError as exc:
            error = {"code": exc.code, "message": exc.message, "fields": exc.fields}
            conn.execute(
                "INSERT INTO timetable_job (organization_id, kind, status, idem_key, version_id, request, error, created_by, updated_by) "
                "VALUES (%s, 'repair', 'failed', %s, %s, %s::jsonb, %s::jsonb, %s, %s)",
                (org_id, idem_key, vid, json.dumps(payload, default=str), json.dumps(error), user.user_id, user.user_id),
            )
            _audit(
                conn, user, request, "timetable.repair.failed", "timetable_version", vid,
                f"Repair failed: {exc.message}", error,
            )
            raise AppError(422, exc.code, exc.message, fields=exc.fields) from exc

        version_no = _next_version_no(conn, term_id)
        new_row = conn.execute(
            "INSERT INTO timetable_version (organization_id, term_id, version_no, status, parent_version_id, created_by, updated_by) "
            "VALUES (%s, %s, %s, 'draft', %s, %s, %s) RETURNING *",
            (org_id, term_id, version_no, vid, user.user_id, user.user_id),
        ).fetchone()
        id_map: dict[str, str] = {}
        for m in result["meetings"]:
            new_id = _insert_meeting(conn, org_id, str(new_row["id"]), m, user.user_id)
            id_map[str(m.get("id"))] = new_id
        changes = []
        for change in result["changes"]:
            item = dict(change)
            item["meeting_id"] = id_map.get(str(change.get("meeting_id")))
            old_id = str(change.get("meeting_id"))
            if old_id in id_map:
                item["source_meeting_id"] = old_id
            changes.append(item)
        saved = _meeting_dicts(conn, org_id, str(new_row["id"]))
        new_conflicts = check_hard_rules(saved, snap)
        proposal = {
            "source_version_id": vid,
            "repaired_conflict_ids": [str(c) for c in conflict_ids],
            "allow_split": allow_split,
            "max_changes": max_changes,
            "hard_conflicts": len(new_conflicts),
            "changed_meetings": len(changes),
            "changes": changes,
        }
        conn.execute(
            "UPDATE timetable_version SET conflicts = %s::jsonb, repair_proposal = %s::jsonb WHERE id = %s",
            (json.dumps(new_conflicts, default=str), json.dumps(proposal, default=str), new_row["id"]),
        )
        new_row = _version_row(conn, str(new_row["id"]))
        outcome = {
            "status": "completed",
            "new_version": _version_summary(conn, new_row, conflicts=new_conflicts),
            "hard_conflicts": len(new_conflicts),
            "changed_meetings": len(changes),
            "changes": changes,
        }
        job = conn.execute(
            "INSERT INTO timetable_job (organization_id, kind, status, idem_key, version_id, request, result, created_by, updated_by) "
            "VALUES (%s, 'repair', 'completed', %s, %s, %s::jsonb, %s::jsonb, %s, %s) RETURNING *",
            (
                org_id, idem_key, str(new_row["id"]), json.dumps(payload, default=str),
                json.dumps(outcome, default=str), user.user_id, user.user_id,
            ),
        ).fetchone()
        _audit(
            conn, user, request, "timetable.repair.completed", "timetable_version", new_row["id"],
            f"Repaired {len(conflict_ids)} conflicts into version {version_no}: {len(new_conflicts)} hard conflicts, {len(changes)} meetings changed",
            {"source_version_id": vid, "job_id": str(job["id"]), "changes": changes},
        )
        view = _view(conn, str(new_row["id"]))
    return {
        "job_id": str(job["id"]),
        "status": "completed",
        "new_version": outcome["new_version"],
        "hard_conflicts": outcome["hard_conflicts"],
        "changed_meetings": outcome["changed_meetings"],
        "changes": outcome["changes"],
        "message": f"Version {version_no} draft made. {outcome['hard_conflicts']} hard conflicts, {outcome['changed_meetings']} meetings changed.",
        "view": view,
    }


# ---------- meeting move, lock, options ----------


def _slot_ids_for(snap: dict, slot_id: str, duration: int) -> list[str]:
    slot = snap["slots"].get(slot_id)
    if slot is None:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"slot_id": "Slot not found."})
    if duration == 1:
        return [slot_id]
    if int(slot["period"]) not in valid_starts(duration):
        raise AppError(
            422, "SLOT_SPAN",
            "A two-hour meeting needs two back-to-back periods before lunch or after lunch.",
            fields={"slot_id": "Start at period 1, 2, 4 or 5."},
        )
    second = snap["slot_grid"].get((int(slot["day_of_week"]), int(slot["period"]) + 1))
    if second is None:
        raise AppError(
            422, "SLOT_SPAN",
            "A two-hour meeting needs two back-to-back periods before lunch or after lunch.",
            fields={"slot_id": "Start at period 1, 2, 4 or 5."},
        )
    return [slot_id, second]


@router.post("/meetings/{meeting_id}/move")
def move_meeting(
    meeting_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("timetable.edit")),
) -> dict:
    """Manual move. Refused with 422 HARD_RULE and the reason when it breaks a rule."""
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})
    errors: dict[str, str] = {}
    for key in payload:
        if key not in {"slot_id", "room_id"}:
            errors[key] = "Unknown field."
    if not payload.get("slot_id") and not payload.get("room_id"):
        errors["slot_id"] = "Send a slot or a room to move the meeting."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)
    mid = _uuid_path(meeting_id, "Meeting")
    expected = parse_if_match(request)
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        meeting = conn.execute("SELECT * FROM meeting WHERE id = %s FOR UPDATE", (mid,)).fetchone()
        if meeting is None:
            raise AppError(404, "NOT_FOUND", "Meeting not found.")
        check_version(expected, meeting["version"], entity="Meeting")
        if meeting["locked"]:
            raise AppError(409, "MEETING_LOCKED", "This meeting is locked. Unlock it before a move.")
        version = _version_row(conn, str(meeting["version_id"]))
        if version["status"] != "draft":
            raise AppError(409, "INVALID_STATE", "Only a draft version can be edited. Create a new draft first.")
        term_id = str(version["term_id"])
        snap = _snapshot(conn, org_id, term_id)
        meetings = _meeting_dicts(conn, org_id, str(version["id"]))
        current = next((m for m in meetings if m["id"] == mid), None)
        if current is None:
            raise AppError(404, "NOT_FOUND", "Meeting not found.")
        slot_id = _uuid_path(str(payload["slot_id"]), "Slot") if payload.get("slot_id") else current["slot_id"]
        if payload.get("slot_id") and slot_id not in snap["slots"]:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"slot_id": "Slot not found."})
        room_id = _uuid_path(str(payload["room_id"]), "Room") if payload.get("room_id") else current["room_id"]
        if payload.get("room_id") and room_id not in snap["rooms"]:
            raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields={"room_id": "Room not found."})
        slot_ids = _slot_ids_for(snap, slot_id, int(current["duration_hours"]))
        before = check_hard_rules(meetings, snap)
        before_ids = {c["id"] for c in before}
        candidate = dict(current, slot_id=slot_id, slot_ids=slot_ids, room_id=room_id)
        after_meetings = [candidate if m["id"] == mid else m for m in meetings]
        after = check_hard_rules(after_meetings, snap)
        new_for_meeting = [c for c in after if mid in c["meeting_ids"] and c["id"] not in before_ids]
        if new_for_meeting:
            conflict = new_for_meeting[0]
            raise AppError(
                422,
                "HARD_RULE",
                f"Move refused: {conflict['message']} {conflict.get('fix', '')}".strip(),
                fields={
                    "reason": conflict["message"],
                    "code": conflict["code"],
                    "fix": conflict.get("fix", ""),
                },
            )
        conn.execute(
            "UPDATE meeting SET room_id = %s, slot_id = %s, version = version + 1, updated_by = %s WHERE id = %s",
            (room_id, slot_id, user.user_id, mid),
        )
        conn.execute("DELETE FROM meeting_slot WHERE meeting_id = %s", (mid,))
        for sid in slot_ids:
            conn.execute(
                "INSERT INTO meeting_slot (organization_id, version_id, meeting_id, slot_id, section_id, teacher_id, room_id, group_key) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (org_id, version["id"], mid, sid, meeting["section_id"], meeting["teacher_id"], room_id, meeting["group_key"]),
            )
        conn.execute(
            "UPDATE timetable_version SET conflicts = %s::jsonb, version = version + 1, updated_by = %s WHERE id = %s",
            (json.dumps(after, default=str), user.user_id, version["id"]),
        )
        room_name = snap["rooms"][room_id]["name"]
        slot_text = slot_label(snap, slot_id)
        _audit(
            conn, user, request, "timetable.meeting.moved", "meeting", mid,
            f"Moved {current['course_code']} ({current['section_label']}) to {slot_text}, {room_name}",
            {"from": {"slot_id": current["slot_id"], "room_id": current["room_id"]}, "to": {"slot_id": slot_id, "room_id": room_id}},
        )
        saved = _meeting_dicts(conn, org_id, str(version["id"]))
        updated = next((m for m in saved if m["id"] == mid), None)
    return {
        "item": updated,
        "conflicts": after,
        "message": f"Meeting moved to {slot_text} in {room_name}.",
    }


@router.post("/meetings/{meeting_id}/lock")
def lock_meeting(
    meeting_id: str,
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("timetable.edit")),
) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("locked"), bool):
        raise AppError(422, "VALIDATION_ERROR", "Send locked: true or false.", fields={"locked": "Must be true or false."})
    mid = _uuid_path(meeting_id, "Meeting")
    expected = parse_if_match(request)
    locked = bool(payload["locked"])
    with app_connection(user.organization_id) as conn:
        meeting = conn.execute("SELECT * FROM meeting WHERE id = %s FOR UPDATE", (mid,)).fetchone()
        if meeting is None:
            raise AppError(404, "NOT_FOUND", "Meeting not found.")
        check_version(expected, meeting["version"], entity="Meeting")
        version = _version_row(conn, str(meeting["version_id"]))
        if version["status"] != "draft":
            raise AppError(409, "INVALID_STATE", "Only a draft version can be edited. Create a new draft first.")
        conn.execute(
            "UPDATE meeting SET locked = %s, version = version + 1, updated_by = %s WHERE id = %s",
            (locked, user.user_id, mid),
        )
        _audit(
            conn, user, request, "timetable.meeting.locked" if locked else "timetable.meeting.unlocked",
            "meeting", mid, f"{'Locked' if locked else 'Unlocked'} a meeting of version {version['version_no']}",
            {"locked": locked},
        )
        saved = _meeting_dicts(conn, user.organization_id, str(version["id"]))
        updated = next((m for m in saved if m["id"] == mid), None)
    return {"item": updated, "message": "Meeting locked." if locked else "Meeting unlocked."}


@router.get("/meetings/{meeting_id}/options")
def meeting_options(meeting_id: str, user: CurrentUser = Depends(require_read())) -> dict:
    """Possible cells for a manual move (no hard rule breaks)."""
    mid = _uuid_path(meeting_id, "Meeting")
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        meeting = conn.execute("SELECT * FROM meeting WHERE id = %s", (mid,)).fetchone()
        if meeting is None:
            raise AppError(404, "NOT_FOUND", "Meeting not found.")
        version = _version_row(conn, str(meeting["version_id"]))
        term_id = str(version["term_id"])
        snap = _snapshot(conn, org_id, term_id)
        meetings = _meeting_dicts(conn, org_id, str(version["id"]))
        current = next((m for m in meetings if m["id"] == mid), None)
        if current is None:
            raise AppError(404, "NOT_FOUND", "Meeting not found.")
        duration = int(current["duration_hours"])
        options: list[dict] = []
        for day in range(1, 6):
            for start in valid_starts(duration):
                slot_ids = [snap["slot_grid"].get((day, start + k)) for k in range(duration)]
                if any(s is None for s in slot_ids):
                    continue
                slot_ids = [str(s) for s in slot_ids]
                for room in sorted(snap["rooms"].values(), key=lambda r: (int(r["capacity"]), str(r["code"]))):
                    if not room_fits_kind(current["room_kind"], room["kind"]):
                        continue
                    if int(room["capacity"]) < int(current["students"]):
                        continue
                    if slot_ids == current["slot_ids"] and room["id"] == current["room_id"]:
                        continue
                    candidate = dict(current, slot_ids=slot_ids, slot_id=slot_ids[0], room_id=room["id"])
                    after_meetings = [candidate if m["id"] == mid else m for m in meetings]
                    after = check_hard_rules(after_meetings, snap)
                    if any(mid in c["meeting_ids"] for c in after):
                        continue
                    options.append(
                        {
                            "room_id": room["id"],
                            "room_code": room["code"],
                            "room_name": room["name"],
                            "slot_id": slot_ids[0],
                            "slot_ids": slot_ids,
                            "label": f"{slot_label(snap, slot_ids[0])} · {room['name']}",
                        }
                    )
                    if len(options) >= 24:
                        break
                if len(options) >= 24:
                    break
            if len(options) >= 24:
                break
    return {"meeting_id": mid, "options": options, "count": len(options)}


# ---------- submit, approve, publish ----------


@router.post("/versions/{version_id}/submit")
def submit_version(
    version_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("timetable.submit")),
) -> dict:
    vid = _uuid_path(version_id, "Version")
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        row = _version_row(conn, vid)
        if row["status"] != "draft":
            raise AppError(409, "INVALID_STATE", "Only a draft version can be submitted.")
        term_id = str(row["term_id"])
        snap = _snapshot(conn, org_id, term_id)
        meetings = _meeting_dicts(conn, org_id, vid)
        conflicts = check_hard_rules(meetings, snap)
        if conflicts:
            fields = {c["id"]: c["message"] for c in conflicts[:20]}
            conn.execute(
                "UPDATE timetable_version SET conflicts = %s::jsonb, version = version + 1 WHERE id = %s",
                (json.dumps(conflicts, default=str), vid),
            )
            raise AppError(
                422, "HARD_CONFLICTS",
                f"Version {row['version_no']} has {len(conflicts)} hard conflicts. Repair them before submit.",
                fields=fields,
            )
        # Changed meetings compared with the parent (or the previous version).
        parent_id = row["parent_version_id"]
        if parent_id is None:
            prev = conn.execute(
                "SELECT id FROM timetable_version WHERE term_id = %s AND version_no < %s ORDER BY version_no DESC LIMIT 1",
                (term_id, row["version_no"]),
            ).fetchone()
            parent_id = prev["id"] if prev else None
        parent_prints: set[tuple] = set()
        if parent_id is not None:
            parent_prints = {_fingerprint(m) for m in _meeting_dicts(conn, org_id, str(parent_id))}
        changed = len([m for m in meetings if _fingerprint(m) not in parent_prints]) if parent_id is not None else len(meetings)
        inserted = conn.execute(
            "UPDATE timetable_version SET status = 'submitted', submitted_by = %s, submitted_at = now(), conflicts = '[]'::jsonb, "
            "version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
            (user.user_id, user.user_id, vid),
        ).fetchone()
        _outbox(
            conn, org_id, "timetable_submitted", "timetable_version", vid,
            {
                "version_id": vid,
                "version_no": int(row["version_no"]),
                "term_id": term_id,
                "submitted_by": user.user_id,
                "hard_conflicts": 0,
                "changed_meetings": changed,
            },
        )
        _audit(
            conn, user, request, "timetable.version.submitted", "timetable_version", vid,
            f"Submitted timetable version {row['version_no']}: 0 hard conflicts, {changed} meetings changed",
            {"changed_meetings": changed},
        )
        summary = _version_summary(conn, inserted, conflicts=[], meeting_count=len(meetings))
    return {
        "version": summary,
        "hard_conflicts": 0,
        "changed_meetings": changed,
        "message": f"Version {row['version_no']} submitted. 0 hard conflicts, {changed} meetings changed",
    }


@router.post("/versions/{version_id}/approve")
def approve_version(
    version_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("timetable.approve")),
) -> dict:
    vid = _uuid_path(version_id, "Version")
    with app_connection(user.organization_id) as conn:
        row = _version_row(conn, vid)
        if row["status"] != "submitted":
            raise AppError(409, "INVALID_STATE", "Only a submitted version can be approved.")
        if row["submitted_by"] is not None and str(row["submitted_by"]) == str(user.user_id):
            raise AppError(
                403, "SELF_APPROVAL", "You submitted this version. Another registrar must approve it.",
            )
        updated = conn.execute(
            "UPDATE timetable_version SET status = 'approved', approved_by = %s, approved_at = now(), "
            "version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
            (user.user_id, user.user_id, vid),
        ).fetchone()
        _audit(
            conn, user, request, "timetable.version.approved", "timetable_version", vid,
            f"Approved timetable version {row['version_no']}",
        )
        summary = _version_summary(conn, updated)
    return {"version": summary, "message": f"Version {row['version_no']} approved."}


@router.post("/versions/{version_id}/publish")
def publish_version(
    version_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("timetable.publish")),
) -> dict:
    vid = _uuid_path(version_id, "Version")
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        row = _version_row(conn, vid)
        if row["status"] != "approved":
            raise AppError(409, "INVALID_STATE", "Only an approved version can be published.")
        term_id = str(row["term_id"])
        previous = conn.execute(
            "SELECT id, version_no FROM timetable_version WHERE term_id = %s AND status = 'published'", (term_id,)
        ).fetchone()
        if previous is not None:
            conn.execute(
                "UPDATE timetable_version SET status = 'archived', version = version + 1, updated_by = %s WHERE id = %s",
                (user.user_id, previous["id"]),
            )
        updated = conn.execute(
            "UPDATE timetable_version SET status = 'published', published_by = %s, published_at = now(), "
            "version = version + 1, updated_by = %s WHERE id = %s RETURNING *",
            (user.user_id, user.user_id, vid),
        ).fetchone()
        meetings = _meeting_dicts(conn, org_id, vid)
        section_ids = sorted({m["section_id"] for m in meetings})
        teacher_ids = sorted({m["teacher_id"] for m in meetings})
        sections_out = [{"section_id": s, "section_name": m["section_name"]} for s in section_ids for m in meetings if m["section_id"] == s][: len(section_ids)]
        teachers_out = [{"teacher_id": t, "teacher_name": m["teacher_name"]} for t in teacher_ids for m in meetings if m["teacher_id"] == t][: len(teacher_ids)]
        _outbox(
            conn, org_id, "timetable_published", "timetable_version", vid,
            {
                "version_id": vid,
                "version_no": int(row["version_no"]),
                "term_id": term_id,
                "published_by": user.user_id,
                "sections": sections_out,
                "teachers": teachers_out,
            },
        )
        _audit(
            conn, user, request, "timetable.version.published", "timetable_version", vid,
            f"Published timetable version {row['version_no']} for {len(sections_out)} sections and {len(teachers_out)} teachers",
            {"sections": sections_out, "teachers": teachers_out, "archived_version_id": str(previous["id"]) if previous else None},
        )
        summary = _version_summary(conn, updated)
    return {
        "version": summary,
        "sections": sections_out,
        "teachers": teachers_out,
        "message": f"Version {row['version_no']} published.",
    }


# ---------- compare ----------


@router.get("/versions/{version_id}/compare")
def compare_versions(version_id: str, other: str, user: CurrentUser = Depends(require_read())) -> dict:
    vid = _uuid_path(version_id, "Version")
    oid = _uuid_path(other, "Version")
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        left = _version_row(conn, vid)
        right = _version_row(conn, oid)
        if str(left["term_id"]) != str(right["term_id"]):
            raise AppError(422, "VALIDATION_ERROR", "Compare two versions of the same term.", fields={"other": "Another term."})
        a = _meeting_dicts(conn, org_id, vid)
        b = _meeting_dicts(conn, org_id, oid)
        snap = _snapshot(conn, org_id, str(left["term_id"]))

        def describe(m: dict) -> str:
            return (
                f"{m['course_code']} {m['course_name']} · Section {m['section_name']} · {m['group']} · "
                f"{m['duration_hours']} h with {m['teacher_name']} in {m['room_name']}, {slot_label(snap, m['slot_ids'][0])}"
            )

        def full_key(m: dict) -> tuple:
            return (
                m["section_id"], m["course_id"], m["group_key"], m["kind"], m["duration_hours"],
                tuple(sorted(m["slot_ids"])), m["room_id"], m["teacher_id"], m["students"],
            )

        def ident(m: dict) -> tuple:
            return (m["section_id"], m["course_id"], m["group_key"], m["kind"], m["duration_hours"])

        left_by_full = {full_key(m) for m in a}
        right_by_full = {full_key(m) for m in b}
        right_ident = {ident(m) for m in b}
        left_ident = {ident(m) for m in a}
        added = [describe(m) for m in b if full_key(m) not in left_by_full and ident(m) not in left_ident]
        removed = [describe(m) for m in a if full_key(m) not in right_by_full and ident(m) not in right_ident]
        changed = [describe(m) for m in b if full_key(m) not in left_by_full and ident(m) in left_ident]
        unchanged = len([m for m in b if full_key(m) in left_by_full])
        return {
            "from": _version_summary(conn, left),
            "to": _version_summary(conn, right),
            "added": added,
            "removed": removed,
            "changed": changed,
            "unchanged": unchanged,
            "summary": {"added": len(added), "removed": len(removed), "changed": len(changed), "unchanged": unchanged},
            "message": f"{len(added)} added, {len(removed)} removed, {len(changed)} changed, {unchanged} unchanged.",
        }


# ---------- ICS and PDF ----------


def _ics_bytes(term, meetings: list[dict], snap: dict) -> bytes:
    start_date = term["starts_on"] if term is not None else date.today()
    monday = start_date - timedelta(days=start_date.weekday())
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Campus Intelligence//Timetable//EN",
        "CALSCALE:GREGORIAN",
    ]
    for m in meetings:
        slot = snap["slots"].get(m["slot_ids"][0]) or {}
        if not slot:
            continue
        event_day = monday + timedelta(days=int(slot["day_of_week"]) - 1)
        start = f"{event_day.strftime('%Y%m%d')}T{slot['start_time'].replace(':', '')}00"
        last_slot = snap["slots"].get(m["slot_ids"][-1]) or slot
        end = f"{event_day.strftime('%Y%m%d')}T{last_slot['end_time'].replace(':', '')}00"
        summary = f"{m['course_code']} {m['course_name']} ({m['section_label']}, {m['group']})"
        lines += [
            "BEGIN:VEVENT",
            f"UID:{m['id']}@campus-intelligence",
            "DTSTAMP:20260101T000000Z",
            f"DTSTART:{start}",
            f"DTEND:{end}",
            f"SUMMARY:{summary}",
            f"LOCATION:{m['room_name']}",
            f"DESCRIPTION:{m['teacher_name']}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _pdf_bytes(title: str, meetings: list[dict], snap: dict) -> bytes:
    lines: list[str] = []
    for day in range(1, 6):
        day_meetings = [m for m in meetings if int((snap["slots"].get(m["slot_ids"][0]) or {}).get("day_of_week", 0)) == day]
        if not day_meetings:
            continue
        lines.append(SLOT_DAYS[day - 1])
        day_meetings.sort(key=lambda m: (int((snap["slots"].get(m["slot_ids"][0]) or {}).get("period", 0)), m["course_code"]))
        for m in day_meetings:
            start_time = slot_label(snap, m["slot_ids"][0]).split(" ")[-1]
            lines.append(
                f"  {start_time}  {m['course_code']} {m['course_name']} ({m['group']})  "
                f"{m['room_code']}  {m['teacher_name']}"
            )
        lines.append("")
    if not lines:
        lines = ["No meetings."]
    return simple_pdf(title, lines)


@router.get("/versions/{version_id}/sections/{section_id}/timetable.ics")
def section_ics(version_id: str, section_id: str, user: CurrentUser = Depends(require_read())) -> Response:
    vid = _uuid_path(version_id, "Version")
    sid = _uuid_path(section_id, "Section")
    with app_connection(user.organization_id) as conn:
        row = _version_row(conn, vid)
        term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (row["term_id"],)).fetchone()
        snap = _snapshot(conn, user.organization_id, str(row["term_id"]))
        section = snap["sections"].get(sid)
        if section is None:
            raise AppError(404, "NOT_FOUND", "Section not found.")
        meetings = _meeting_dicts(conn, user.organization_id, vid, section_id=sid)
        body = _ics_bytes(term, meetings, snap)
    filename = f"timetable_{section['programme_code']}_{section['name']}_v{row['version_no']}.ics"
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/versions/{version_id}/sections/{section_id}/timetable.pdf")
def section_pdf(version_id: str, section_id: str, user: CurrentUser = Depends(require_read())) -> Response:
    vid = _uuid_path(version_id, "Version")
    sid = _uuid_path(section_id, "Section")
    with app_connection(user.organization_id) as conn:
        row = _version_row(conn, vid)
        term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (row["term_id"],)).fetchone()
        snap = _snapshot(conn, user.organization_id, str(row["term_id"]))
        section = snap["sections"].get(sid)
        if section is None:
            raise AppError(404, "NOT_FOUND", "Section not found.")
        meetings = _meeting_dicts(conn, user.organization_id, vid, section_id=sid)
        title = f"Timetable {section['programme_code']} Section {section['name']} - {term['name'] if term else ''} (v{row['version_no']})"
        body = _pdf_bytes(title, meetings, snap)
    filename = f"timetable_{section['programme_code']}_{section['name']}_v{row['version_no']}.pdf"
    return Response(
        content=body,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------- teacher view (published only, AC4) ----------


def _own_teacher(conn, user: CurrentUser):
    teacher = conn.execute(
        "SELECT * FROM teacher WHERE user_id = %s ORDER BY is_active DESC, id LIMIT 1", (user.user_id,)
    ).fetchone()
    if teacher is None:
        raise AppError(404, "NOT_FOUND", "Your account is not linked to a teacher record.")
    return teacher


def _published_for(conn, org_id: str):
    row = conn.execute(
        "SELECT * FROM timetable_version WHERE organization_id = %s AND status = 'published' "
        "ORDER BY published_at DESC NULLS LAST, version_no DESC LIMIT 1",
        (org_id,),
    ).fetchone()
    return row


@router.get("/me")
def my_timetable(user: CurrentUser = Depends(require_permission("timetable.read_own"))) -> dict:
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        teacher = _own_teacher(conn, user)
        published = _published_for(conn, org_id)
        base: dict[str, Any] = {
            "teacher": {
                "teacher_id": str(teacher["id"]),
                "full_name": teacher["full_name"],
                "employee_code": str(teacher["employee_code"]),
            },
            "term": None,
            "version": None,
            "meetings": [],
            "message": None,
        }
        if published is None:
            base["message"] = "No published timetable yet."
            return base
        term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (published["term_id"],)).fetchone()
        snap = _snapshot(conn, org_id, str(published["term_id"]))
        meetings = _meeting_dicts(conn, org_id, str(published["id"]), teacher_id=str(teacher["id"]))
        for m in meetings:
            slot = snap["slots"].get(m["slot_ids"][0]) or {}
            m["day_of_week"] = int(slot.get("day_of_week", 0))
            m["day_name"] = slot.get("day_name")
            m["period"] = int(slot.get("period", 0))
            m["start_time"] = slot.get("start_time")
            m["end_time"] = snap["slots"].get(m["slot_ids"][-1], {}).get("end_time")
            m["slot_label"] = slot_label(snap, m["slot_ids"][0])
        base.update(
            {
                "term": {
                    "id": str(term["id"]),
                    "name": term["name"],
                    "starts_on": _iso(term["starts_on"]),
                    "ends_on": _iso(term["ends_on"]),
                }
                if term
                else None,
                "version": _version_summary(conn, published),
                "meetings": meetings,
                "slots": sorted(snap["slots"].values(), key=lambda s: (s["day_of_week"], s["period"])),
                "message": None if meetings else "No teaching meetings in the published timetable yet.",
            }
        )
        return base


@router.get("/me/timetable.ics")
def my_timetable_ics(user: CurrentUser = Depends(require_permission("timetable.read_own"))) -> Response:
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        teacher = _own_teacher(conn, user)
        published = _published_for(conn, org_id)
        if published is None:
            raise AppError(404, "NOT_FOUND", "No published timetable yet.")
        term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (published["term_id"],)).fetchone()
        snap = _snapshot(conn, org_id, str(published["term_id"]))
        meetings = _meeting_dicts(conn, org_id, str(published["id"]), teacher_id=str(teacher["id"]))
        body = _ics_bytes(term, meetings, snap)
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="my_timetable.ics"'},
    )


@router.get("/me/timetable.pdf")
def my_timetable_pdf(user: CurrentUser = Depends(require_permission("timetable.read_own"))) -> Response:
    with app_connection(user.organization_id) as conn:
        org_id = user.organization_id
        teacher = _own_teacher(conn, user)
        published = _published_for(conn, org_id)
        if published is None:
            raise AppError(404, "NOT_FOUND", "No published timetable yet.")
        term = conn.execute("SELECT * FROM academic_term WHERE id = %s", (published["term_id"],)).fetchone()
        snap = _snapshot(conn, org_id, str(published["term_id"]))
        meetings = _meeting_dicts(conn, org_id, str(published["id"]), teacher_id=str(teacher["id"]))
        title = f"Timetable {teacher['full_name']} - {term['name'] if term else ''}"
        body = _pdf_bytes(title, meetings, snap)
    return Response(
        content=body,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="my_timetable.pdf"'},
    )


# ---------- section capacity check and jobs ----------


@router.post("/sections/{section_id}/capacity-check")
def section_capacity_check(
    section_id: str,
    request: Request,
    user: CurrentUser = Depends(require_permission("timetable.read")),
) -> dict:
    sid = _uuid_path(section_id, "Section")
    with app_connection(user.organization_id) as conn:
        result = _section_capacity(conn, user.organization_id, sid)
        if result is None:
            raise AppError(404, "NOT_FOUND", "Section not found.")
        _audit(
            conn, user, request, "timetable.capacity.checked", "section", sid,
            result["message"], {"ok": result["ok"], "students": result["students"]},
        )
    return result


@jobs_router.get("/jobs/{job_id}")
def get_job(job_id: str, user: CurrentUser = Depends(require_read())) -> dict:
    jid = _uuid_path(job_id, "Job")
    with app_connection(user.organization_id) as conn:
        row = conn.execute("SELECT * FROM timetable_job WHERE id = %s", (jid,)).fetchone()
        if row is None:
            raise AppError(404, "NOT_FOUND", "Job not found.")
        return _job_out(row)


# ---------- student_enrolled event handler ----------


def _append_conflict(conn, version_id: str, entry: dict) -> None:
    row = conn.execute("SELECT conflicts FROM timetable_version WHERE id = %s FOR UPDATE", (version_id,)).fetchone()
    existing = [c for c in (row["conflicts"] or []) if c.get("id") != entry["id"]]
    if entry.get("severity") != "clear":
        existing.append(entry)
    conn.execute(
        "UPDATE timetable_version SET conflicts = %s::jsonb, version = version + 1 WHERE id = %s",
        (json.dumps(existing, default=str), version_id),
    )


def process_enrollment_events(limit: int = 50) -> dict:
    """Handle pending student_enrolled events: capacity check for that section only.

    The check stores a conflict on the published version and opens a draft
    (copied from the published version) when no draft exists for the term.
    """
    processed = 0
    flagged = 0
    drafts_created = 0
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM outbox_event WHERE event_type = 'student_enrolled' AND status = 'pending' "
            "ORDER BY created_at, id LIMIT %s FOR UPDATE SKIP LOCKED",
            (limit,),
        ).fetchall()
        for row in rows:
            org_id = str(row["organization_id"])
            payload = row["payload"] or {}
            student_id = payload.get("student_id")
            student = None
            if student_id:
                student = conn.execute(
                    "SELECT id, section_id FROM student WHERE id = %s AND organization_id = %s",
                    (str(student_id), org_id),
                ).fetchone()
            section_id = str(student["section_id"]) if student and student["section_id"] else None
            if section_id:
                result = _section_capacity(conn, org_id, section_id)
                if result is not None and not result["ok"]:
                    flagged += 1
                    published = _published_for(conn, org_id)
                    if published is not None:
                        entry = {
                            "id": f"SECTION_CAPACITY:{section_id}",
                            "code": "ROOM_CAPACITY",
                            "severity": "hard",
                            "meeting_ids": [],
                            "meeting_id": None,
                            "section_id": section_id,
                            "message": result["message"],
                            "fix": "Add a larger room or split the group, then repair the timetable.",
                            "source": "student_enrolled",
                            "students": result["students"],
                            "available": result.get("available"),
                        }
                        _append_conflict(conn, str(published["id"]), entry)
                        draft = conn.execute(
                            "SELECT id FROM timetable_version WHERE term_id = %s AND status = 'draft' ORDER BY version_no DESC LIMIT 1",
                            (published["term_id"],),
                        ).fetchone()
                        if draft is None:
                            version_no = int(
                                conn.execute(
                                    "SELECT COALESCE(max(version_no), 0) + 1 AS n FROM timetable_version WHERE term_id = %s",
                                    (published["term_id"],),
                                ).fetchone()["n"]
                            )
                            new_row = conn.execute(
                                "INSERT INTO timetable_version (organization_id, term_id, version_no, status, parent_version_id, conflicts) "
                                "VALUES (%s, %s, %s, 'draft', %s, %s::jsonb) RETURNING id",
                                (org_id, published["term_id"], version_no, published["id"], json.dumps([entry], default=str)),
                            ).fetchone()
                            _copy_version_meetings(conn, org_id, str(published["id"]), str(new_row["id"]))
                            draft_id = str(new_row["id"])
                            drafts_created += 1
                        else:
                            draft_id = str(draft["id"])
                            _append_conflict(conn, draft_id, entry)
                        conn.execute(
                            "INSERT INTO audit_event (organization_id, actor_role, action, entity_type, entity_id, summary, data) "
                            "VALUES (%s, 'system', 'timetable.capacity.flagged', 'section', %s, %s, %s::jsonb)",
                            (
                                org_id, section_id,
                                f"student_enrolled: {result['message']}",
                                json.dumps({"published_version_id": str(published["id"]), "draft_version_id": draft_id}),
                            ),
                        )
            conn.execute(
                "UPDATE outbox_event SET status = 'processed', processed_at = now(), version = version + 1 WHERE id = %s",
                (row["id"],),
            )
            processed += 1
    return {"processed": processed, "flagged": flagged, "drafts_created": drafts_created}


if __name__ == "__main__":
    print(process_enrollment_events())
