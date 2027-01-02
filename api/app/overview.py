"""Registrar overview (CI-S1) and reports (PRD 7, 9.1, 10).

CI-S1 shows the registrar three things:
- pipeline counts by stage (applications, enquiries, outbox);
- the "Stuck" list: anything waiting for a person longer than STUCK_AFTER_DAYS,
  with its age and the role that owns the next step;
- pending approvals, with a direct approve action for simple items
  (recommended application, submitted timetable version, notice waiting for
  approval). The action calls the normal endpoint, so every rule and audit
  row still applies (for example 403 SELF_APPROVAL).

Reports:
- GET /reports/admissions-funnel: enquiry -> submitted -> recommended ->
  offered -> accepted -> enrolled, overall and by programme, with CSV export.
- GET /reports/collection: fee demand, collected, waived, outstanding, by
  programme, by instalment and by month, with CSV export.

Exports are written to the audit log (reports.exported).
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from .admissions import STAGES, STATUS_LABELS
from .auth import CurrentUser, require_permission
from .config import settings
from .db import app_connection, write_audit
from .errors import AppError
from .paging import page_params
from .permissions import ROLES, has_permission

router = APIRouter()

ROLE_LABELS = ROLES

OWNER_FOR_OFFICE = {
    "admissions": "admissions_officer",
    "accounts": "accounts_officer",
    "examinations": "registrar",
    "general": "admissions_officer",
}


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


def _rupees(paise: int) -> str:
    return f"₹{paise // 100:,}.{paise % 100:02d}"


def _age(now: datetime, since: datetime | None) -> tuple[int, int, float]:
    if since is None:
        since = now
    seconds = max(0.0, (now - since).total_seconds())
    return int(seconds // 86400), int(seconds // 3600), seconds


def _owner_label(role_code: str) -> str:
    return ROLE_LABELS.get(role_code, role_code)


def _stuck(
    now: datetime,
    *,
    kind: str,
    entity_id: Any,
    reference: str,
    title: str,
    action: str,
    owner_role: str,
    since: datetime | None,
    link: str,
) -> dict:
    days, hours, seconds = _age(now, since)
    return {
        "kind": kind,
        "id": str(entity_id) if entity_id else None,
        "reference": reference,
        "title": title,
        "action": action,
        "owner_role": owner_role,
        "owner": _owner_label(owner_role),
        "since": _iso(since),
        "age_days": days,
        "age_hours": hours,
        "link": link,
        "_seconds": seconds,
    }


def _action(path: str, body: dict | None = None) -> dict:
    return {"method": "POST", "path": path, "body": body}


def _can_approve(user: CurrentUser, permission: str, requester_id: Any) -> tuple[bool, str | None]:
    """The user needs the permission, and must not be the person who asked."""
    if requester_id is not None and str(requester_id) == str(user.user_id):
        return False, "You prepared this item. Another person must approve it."
    if not has_permission(user.role_code, permission):
        return False, "This role cannot approve this item."
    return True, None


# ---------- CI-S1 registrar overview ----------


@router.get("/overview")
def overview(user: CurrentUser = Depends(require_permission("reports.read"))) -> dict:
    """CI-S1: pipeline counts, stuck list with age and owner, pending approvals."""
    now = datetime.now(timezone.utc)
    threshold_seconds = settings.stuck_after_days * 86400
    with app_connection(user.organization_id) as conn:
        status_counts = {
            row["status"]: int(row["n"])
            for row in conn.execute("SELECT status, count(*) AS n FROM application GROUP BY status").fetchall()
        }
        open_enquiries = int(
            conn.execute("SELECT count(*) AS n FROM enquiry WHERE status = 'open'").fetchone()["n"]
        )
        outbox_counts = {
            row["status"]: int(row["n"])
            for row in conn.execute("SELECT status, count(*) AS n FROM outbox_event GROUP BY status").fetchall()
        }

        candidates: list[dict] = []

        # Applications in a stage that needs a person.
        app_rows = conn.execute(
            "SELECT id, application_no, applicant_name, status, created_at, updated_at, "
            "recommended_at, recommended_by, approved_at, accepted_at "
            "FROM application WHERE status IN ('draft', 'submitted', 'recommended', 'waiting_list', 'offered', 'accepted')"
        ).fetchall()
        for a in app_rows:
            link = f"/admissions/application?id={a['id']}"
            status = a["status"]
            if status == "draft":
                candidates.append(_stuck(
                    now, kind="application", entity_id=a["id"], reference=a["application_no"],
                    title=f"Draft application: {a['applicant_name']}",
                    action="Finish and submit the application", owner_role="admissions_officer",
                    since=a["created_at"], link=link,
                ))
            elif status == "submitted":
                candidates.append(_stuck(
                    now, kind="application", entity_id=a["id"], reference=a["application_no"],
                    title=f"Application to check: {a['applicant_name']}",
                    action="Check the documents, then recommend or return", owner_role="admissions_officer",
                    since=a["updated_at"], link=link,
                ))
            elif status == "recommended":
                candidates.append(_stuck(
                    now, kind="application", entity_id=a["id"], reference=a["application_no"],
                    title=f"Recommended, waiting for approval: {a['applicant_name']}",
                    action="Approve or reject the recommendation", owner_role="registrar",
                    since=a["recommended_at"] or a["updated_at"], link=link,
                ))
            elif status == "waiting_list":
                candidates.append(_stuck(
                    now, kind="application", entity_id=a["id"], reference=a["application_no"],
                    title=f"Waiting list: {a['applicant_name']}",
                    action="Call the applicant when a seat is free", owner_role="admissions_officer",
                    since=a["updated_at"], link=link,
                ))
            elif status == "offered":
                candidates.append(_stuck(
                    now, kind="application", entity_id=a["id"], reference=a["application_no"],
                    title=f"Offer sent, waiting for the applicant: {a['applicant_name']}",
                    action="Follow up: accept the offer and pay the first instalment",
                    owner_role="admissions_officer", since=a["approved_at"] or a["updated_at"], link=link,
                ))
            elif status == "accepted":
                candidates.append(_stuck(
                    now, kind="application", entity_id=a["id"], reference=a["application_no"],
                    title=f"Accepted, waiting to enrol: {a['applicant_name']}",
                    action="Check the first instalment, then enrol", owner_role="accounts_officer",
                    since=a["accepted_at"] or a["updated_at"], link=link,
                ))

        # Open enquiries.
        for e in conn.execute("SELECT id, enquiry_no, full_name, created_at FROM enquiry WHERE status = 'open'").fetchall():
            candidates.append(_stuck(
                now, kind="enquiry", entity_id=e["id"], reference=e["enquiry_no"],
                title=f"Open enquiry: {e['full_name']}",
                action="Call the enquiry and convert it to an application", owner_role="admissions_officer",
                since=e["created_at"], link="/admissions",
            ))

        # Finance approvals (refund / waiver).
        approval_rows = conn.execute(
            "SELECT f.id, f.kind, f.amount_paise, f.reason, f.requested_by, f.created_at, "
            "s.full_name AS student_name, u.full_name AS requester_name "
            "FROM finance_approval f JOIN student s ON s.id = f.student_id "
            "LEFT JOIN app_user u ON u.id = f.requested_by WHERE f.status = 'pending'"
        ).fetchall()
        # Timetable versions.
        version_rows = conn.execute(
            "SELECT v.id, v.version_no, v.status, v.submitted_at, v.submitted_by, v.approved_at, "
            "v.updated_at, t.name AS term_name, "
            "jsonb_array_length(COALESCE(v.conflicts, '[]'::jsonb)) AS conflict_count "
            "FROM timetable_version v JOIN academic_term t ON t.id = v.term_id "
            "WHERE v.status IN ('submitted', 'approved', 'draft')"
        ).fetchall()
        # Notices waiting for approval.
        notice_rows = conn.execute(
            "SELECT id, title, topic, requested_by, created_at, updated_at FROM notice "
            "WHERE status = 'awaiting_approval' AND is_summary = false"
        ).fetchall()
        # Guardian contact tasks and open conversations.
        task_rows = conn.execute(
            "SELECT t.id, t.kind, t.note, t.created_at, g.full_name AS guardian_name "
            "FROM guardian_task t JOIN guardian g ON g.id = t.guardian_id WHERE t.status = 'open'"
        ).fetchall()
        conversation_rows = conn.execute(
            "SELECT c.id, c.subject, c.office, c.created_at, c.due_at, g.full_name AS guardian_name, "
            "s.full_name AS student_name FROM conversation c "
            "JOIN guardian g ON g.id = c.guardian_id JOIN student s ON s.id = c.student_id "
            "WHERE c.status = 'open'"
        ).fetchall()
        # Bank lines waiting in the matching queue.
        payment_rows = conn.execute(
            "SELECT id, bank_reference, amount_paise, created_at FROM payment "
            "WHERE status IN ('unmatched', 'partly_allocated')"
        ).fetchall()
        # Load exceptions waiting for the HOD.
        exception_rows = conn.execute(
            "SELECT e.id, e.extra_hours, e.reason, e.requested_by, e.created_at, t.full_name AS teacher_name "
            "FROM load_exception e JOIN teacher t ON t.id = e.teacher_id WHERE e.status = 'pending'"
        ).fetchall()

        # Pending approvals (all ages), with a direct action when the role may approve.
        approvals: list[dict] = []

        def add_approval(
            *, kind: str, entity_id: Any, reference: str, title: str, detail: str,
            owner_role: str, since: datetime | None, requester: Any, requester_name: str | None,
            permission: str, action: dict | None, link: str,
        ) -> None:
            days, hours, seconds = _age(now, since)
            allowed, why_not = _can_approve(user, permission, requester)
            approvals.append({
                "kind": kind,
                "id": str(entity_id),
                "reference": reference,
                "title": title,
                "detail": detail,
                "owner_role": owner_role,
                "owner": _owner_label(owner_role),
                "requester_name": requester_name,
                "since": _iso(since),
                "age_days": days,
                "age_hours": hours,
                "can_approve": allowed and action is not None,
                "blocked_reason": why_not if action is not None else "No direct approve action for this item.",
                "action": action if allowed else None,
                "link": link,
                "_seconds": seconds,
            })

        for a in conn.execute(
            "SELECT id, application_no, applicant_name, recommended_at, recommended_by FROM application "
            "WHERE status = 'recommended'"
        ).fetchall():
            add_approval(
                kind="application", entity_id=a["id"], reference=a["application_no"],
                title=f"Admission for {a['applicant_name']}",
                detail="Makes the offer, the seat hold and the fee plan together.",
                owner_role="registrar", since=a["recommended_at"], requester=a["recommended_by"],
                requester_name=None, permission="application.approve",
                action=_action(f"/admissions/applications/{a['id']}/approve"),
                link=f"/admissions/application?id={a['id']}",
            )
        for v in version_rows:
            if v["status"] != "submitted":
                continue
            add_approval(
                kind="timetable_version", entity_id=v["id"],
                reference=f"Version {v['version_no']} · {v['term_name']}",
                title="Timetable version is waiting for approval",
                detail="Approve it, then publish it.",
                owner_role="registrar", since=v["submitted_at"], requester=v["submitted_by"],
                requester_name=None, permission="timetable.approve",
                action=_action(f"/timetables/versions/{v['id']}/approve"), link="/timetable",
            )
        for n in notice_rows:
            add_approval(
                kind="notice", entity_id=n["id"], reference=n["title"],
                title=f"Notice: {n['title']}",
                detail="More than 100 recipients or an urgent notice needs a second person.",
                owner_role="registrar", since=n["updated_at"] or n["created_at"], requester=n["requested_by"],
                requester_name=None, permission="application.approve",
                action=_action(f"/parentconnect/notices/{n['id']}/approve"), link="/parentconnect",
            )
        for f in approval_rows:
            permission = "finance.approve_refund" if f["kind"] == "refund" else "finance.approve_waiver"
            label = "Refund" if f["kind"] == "refund" else "Waiver"
            add_approval(
                kind="finance_approval", entity_id=f["id"], reference=label,
                title=f"{label} {_rupees(int(f['amount_paise']))} for {f['student_name']}",
                detail=f["reason"],
                owner_role="finance_head", since=f["created_at"], requester=f["requested_by"],
                requester_name=f["requester_name"], permission=permission,
                action=_action(f"/approvals/{f['id']}/decision", {"decision": "approve"}),
                link="/finance/approvals",
            )
        for e in exception_rows:
            add_approval(
                kind="load_exception", entity_id=e["id"], reference=e["teacher_name"],
                title=f"Load exception: {e['teacher_name']} (+{e['extra_hours']} h)",
                detail=e["reason"],
                owner_role="head_of_department", since=e["created_at"], requester=e["requested_by"],
                requester_name=None, permission="faculty.assign",
                action=_action(f"/faculty/load-exceptions/{e['id']}/decision", {"decision": "approve"}),
                link="/faculty",
            )

        # Stuck candidates that are not applications.
        for f in approval_rows:
            label = "Refund" if f["kind"] == "refund" else "Waiver"
            candidates.append(_stuck(
                now, kind="finance_approval", entity_id=f["id"], reference=label,
                title=f"{label} {_rupees(int(f['amount_paise']))} for {f['student_name']}",
                action="Decide the request (two people are needed)", owner_role="finance_head",
                since=f["created_at"], link="/finance/approvals",
            ))
        for v in version_rows:
            reference = f"Version {v['version_no']} · {v['term_name']}"
            if v["status"] == "submitted":
                candidates.append(_stuck(
                    now, kind="timetable_version", entity_id=v["id"], reference=reference,
                    title="Timetable version waiting for approval",
                    action="Approve or send back the timetable version", owner_role="registrar",
                    since=v["submitted_at"] or v["updated_at"], link="/timetable",
                ))
            elif v["status"] == "approved":
                candidates.append(_stuck(
                    now, kind="timetable_version", entity_id=v["id"], reference=reference,
                    title="Approved timetable version is not published yet",
                    action="Publish the approved timetable", owner_role="registrar",
                    since=v["approved_at"] or v["updated_at"], link="/timetable",
                ))
            elif v["status"] == "draft" and int(v["conflict_count"] or 0) > 0:
                candidates.append(_stuck(
                    now, kind="timetable_version", entity_id=v["id"], reference=reference,
                    title=f"Draft timetable has {int(v['conflict_count'])} conflict(s)",
                    action="Repair the conflicts, then submit", owner_role="timetable_coordinator",
                    since=v["updated_at"], link="/timetable",
                ))
        for n in notice_rows:
            candidates.append(_stuck(
                now, kind="notice", entity_id=n["id"], reference=n["title"],
                title=f"Notice waiting for approval: {n['title']}",
                action="Approve the notice and queue it", owner_role="registrar",
                since=n["updated_at"] or n["created_at"], link="/parentconnect",
            ))
        for t in task_rows:
            candidates.append(_stuck(
                now, kind="guardian_task", entity_id=t["id"], reference=t["guardian_name"],
                title=f"Guardian contact task: {t['guardian_name']}",
                action="Fix the guardian contact, then close the task", owner_role="admissions_officer",
                since=t["created_at"], link="/parentconnect",
            ))
        for c in conversation_rows:
            owner_role = OWNER_FOR_OFFICE.get(c["office"], "admissions_officer")
            candidates.append(_stuck(
                now, kind="conversation", entity_id=c["id"], reference=c["guardian_name"],
                title=f"Guardian reply to answer: {c['subject']}",
                action="Answer the guardian reply", owner_role=owner_role,
                since=c["created_at"], link="/parentconnect",
            ))
        for p in payment_rows:
            candidates.append(_stuck(
                now, kind="payment", entity_id=p["id"], reference=p["bank_reference"],
                title=f"Bank line in the queue: {p['bank_reference']} ({_rupees(int(p['amount_paise']))})",
                action="Match, split or mark not a fee", owner_role="accounts_officer",
                since=p["created_at"], link="/finance",
            ))
        for e in exception_rows:
            candidates.append(_stuck(
                now, kind="load_exception", entity_id=e["id"], reference=e["teacher_name"],
                title=f"Load exception waiting: {e['teacher_name']} (+{e['extra_hours']} h)",
                action="Approve or reject the load exception", owner_role="head_of_department",
                since=e["created_at"], link="/faculty",
            ))

    stuck = [item for item in candidates if item["_seconds"] >= threshold_seconds]
    stuck.sort(key=lambda item: (-item["_seconds"], item["title"]))
    for item in stuck:
        item.pop("_seconds", None)
    approvals.sort(key=lambda item: (-item.pop("_seconds"), item["title"]))

    stages = [{"key": key, "label": label, "count": status_counts.get(key, 0)} for key, label in STAGES]
    return {
        "generated_at": _iso(now),
        "stuck_after_days": settings.stuck_after_days,
        "stages": stages,
        "enquiries_open": open_enquiries,
        "by_status": [
            {"key": key, "label": label, "count": status_counts.get(key, 0)}
            for key, label in STATUS_LABELS.items()
        ],
        "stuck": stuck,
        "stuck_count": len(stuck),
        "approvals": approvals,
        "approvals_count": len(approvals),
        "outbox": {
            "pending": outbox_counts.get("pending", 0),
            "processed": outbox_counts.get("processed", 0),
            "failed": outbox_counts.get("failed", 0),
        },
    }


# ---------- reports: admissions funnel ----------


def _date_param(raw: str | None, field: str) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise AppError(
            422, "VALIDATION_ERROR", "Use a date like 2026-07-01.",
            fields={field: "Bad date."},
        ) from exc


def _uuid_filter(raw: str | None, field: str) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return str(UUID(text))
    except ValueError as exc:
        raise AppError(
            400, "INVALID_FILTER", f"{field} is not a valid id.",
            fields={field: "Not a valid id."},
        ) from exc


def _funnel_data(conn, request: Request) -> dict:
    qp = request.query_params
    programme_id = _uuid_filter(qp.get("programme_id"), "programme_id")
    intake_id = _uuid_filter(qp.get("intake_id"), "intake_id")
    date_from = _date_param(qp.get("from"), "from")
    date_to = _date_param(qp.get("to"), "to")
    if date_from and date_to and date_from > date_to:
        raise AppError(422, "VALIDATION_ERROR", "The start date must be before the end date.", fields={"from": "after to"})

    enq_where, enq_args = ["1=1"], []
    app_where, app_args = ["a.status <> 'merged'"], []
    for prefix, clause_list, args_list in (("e", enq_where, enq_args), ("a", app_where, app_args)):
        if programme_id:
            clause_list.append(f"{prefix}.programme_id = %s")
            args_list.append(programme_id)
        if intake_id:
            clause_list.append(f"{prefix}.intake_id = %s")
            args_list.append(intake_id)
        if date_from:
            clause_list.append(f"{prefix}.created_at >= %s")
            args_list.append(date_from)
        if date_to:
            clause_list.append(f"{prefix}.created_at < %s")
            args_list.append(date_to)

    enq = conn.execute(
        "SELECT count(*) AS total, count(*) FILTER (WHERE e.status = 'converted') AS converted "
        f"FROM enquiry e WHERE {' AND '.join(enq_where)}",
        tuple(enq_args),
    ).fetchone()
    reached = conn.execute(
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE status <> 'draft') AS submitted, "
        "count(*) FILTER (WHERE recommended_at IS NOT NULL) AS recommended, "
        "count(*) FILTER (WHERE approved_at IS NOT NULL) AS offered, "
        "count(*) FILTER (WHERE accepted_at IS NOT NULL) AS accepted, "
        "count(*) FILTER (WHERE enrolled_at IS NOT NULL) AS enrolled "
        f"FROM application a WHERE {' AND '.join(app_where)}",
        tuple(app_args),
    ).fetchone()
    status_rows = conn.execute(
        f"SELECT a.status, count(*) AS n FROM application a WHERE {' AND '.join(app_where)} GROUP BY a.status",
        tuple(app_args),
    ).fetchall()
    status_counts = {row["status"]: int(row["n"]) for row in status_rows}

    programme_rows = conn.execute(
        "SELECT p.id, p.code, p.name, count(*) AS total, "
        "count(*) FILTER (WHERE a.status <> 'draft') AS submitted, "
        "count(*) FILTER (WHERE a.recommended_at IS NOT NULL) AS recommended, "
        "count(*) FILTER (WHERE a.approved_at IS NOT NULL) AS offered, "
        "count(*) FILTER (WHERE a.accepted_at IS NOT NULL) AS accepted, "
        "count(*) FILTER (WHERE a.enrolled_at IS NOT NULL) AS enrolled "
        "FROM application a JOIN programme p ON p.id = a.programme_id "
        f"WHERE {' AND '.join(app_where)} GROUP BY p.id, p.code, p.name ORDER BY p.code",
        tuple(app_args),
    ).fetchall()

    steps = [
        ("enquiries", "Enquiries", int(enq["total"])),
        ("submitted", "Applications submitted", int(reached["submitted"])),
        ("recommended", "Recommended", int(reached["recommended"])),
        ("offered", "Offers made", int(reached["offered"])),
        ("accepted", "Accepted", int(reached["accepted"])),
        ("enrolled", "Enrolled", int(reached["enrolled"])),
    ]
    funnel = []
    first = steps[0][2]
    previous = None
    for key, label, count in steps:
        funnel.append({
            "key": key,
            "label": label,
            "count": count,
            "from_previous_percent": round(count / previous * 100, 1) if previous else None,
            "from_enquiries_percent": round(count / first * 100, 1) if first else None,
        })
        previous = count

    return {
        "generated_at": _iso(datetime.now(timezone.utc)),
        "filters": {
            "programme_id": programme_id,
            "intake_id": intake_id,
            "from": _iso(date_from),
            "to": _iso(date_to),
        },
        "enquiries": {"total": int(enq["total"]), "converted": int(enq["converted"])},
        "applications_total": int(reached["total"]),
        "funnel": funnel,
        "by_status": [
            {"key": key, "label": label, "count": status_counts.get(key, 0)}
            for key, label in STATUS_LABELS.items()
        ],
        "by_programme": [
            {
                "programme_id": str(r["id"]),
                "code": r["code"],
                "name": r["name"],
                "total": int(r["total"]),
                "submitted": int(r["submitted"]),
                "recommended": int(r["recommended"]),
                "offered": int(r["offered"]),
                "accepted": int(r["accepted"]),
                "enrolled": int(r["enrolled"]),
            }
            for r in programme_rows
        ],
    }


@router.get("/reports/admissions-funnel")
def admissions_funnel(request: Request, user: CurrentUser = Depends(require_permission("reports.read"))) -> dict:
    page_params(request, {"programme_id", "intake_id", "from", "to"})
    with app_connection(user.organization_id) as conn:
        return _funnel_data(conn, request)


@router.get("/reports/admissions-funnel.csv")
def admissions_funnel_csv(request: Request, user: CurrentUser = Depends(require_permission("reports.read"))) -> Response:
    page_params(request, {"programme_id", "intake_id", "from", "to"})
    with app_connection(user.organization_id) as conn:
        data = _funnel_data(conn, request)
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["section", "key", "label", "count", "from_previous_percent", "from_enquiries_percent"])
        for step in data["funnel"]:
            writer.writerow([
                "funnel", step["key"], step["label"], step["count"],
                step["from_previous_percent"] if step["from_previous_percent"] is not None else "",
                step["from_enquiries_percent"] if step["from_enquiries_percent"] is not None else "",
            ])
        for row in data["by_status"]:
            if row["count"]:
                writer.writerow(["status", row["key"], row["label"], row["count"], "", ""])
        write_audit(
            conn, organization_id=user.organization_id, actor_user_id=user.user_id,
            actor_role=user.role_code, action="reports.exported", entity_type="report",
            summary="Admissions funnel CSV exported",
            data={"report": "admissions-funnel", "filters": data["filters"]},
            request_id=_request_id(request), ip=_ip(request),
        )
    return Response(
        content=buffer.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="admissions_funnel.csv"'},
    )


# ---------- reports: fee collection ----------


def _collection_data(conn) -> dict:
    totals = conn.execute(
        "SELECT COALESCE(sum(i.amount_paise), 0) AS demand, COALESCE(sum(i.paid_paise), 0) AS collected, "
        "COALESCE(sum(i.waived_paise), 0) AS waived, COALESCE(sum(i.amount_paise - i.paid_paise - i.waived_paise), 0) AS outstanding, "
        "count(DISTINCT i.fee_plan_id) AS plans "
        "FROM fee_plan_instalment i JOIN fee_plan f ON f.id = i.fee_plan_id WHERE f.status = 'active'"
    ).fetchone()
    credit = conn.execute(
        "SELECT COALESCE(sum(amount_paise), 0) AS n FROM payment_allocation WHERE status = 'active' AND kind = 'credit'"
    ).fetchone()["n"]
    refunded = conn.execute(
        "SELECT COALESCE(sum(amount_paise), 0) AS n FROM finance_approval WHERE kind = 'refund' AND status = 'approved'"
    ).fetchone()["n"]
    demand, collected, waived, outstanding = (
        int(totals["demand"]), int(totals["collected"]), int(totals["waived"]), int(totals["outstanding"]),
    )
    payable = demand - waived
    by_programme = conn.execute(
        "SELECT p.code, p.name, count(DISTINCT f.student_id) AS students, "
        "COALESCE(sum(i.amount_paise), 0) AS demand, COALESCE(sum(i.paid_paise), 0) AS collected, "
        "COALESCE(sum(i.waived_paise), 0) AS waived, "
        "COALESCE(sum(i.amount_paise - i.paid_paise - i.waived_paise), 0) AS outstanding "
        "FROM fee_plan f JOIN application a ON a.id = f.application_id "
        "JOIN programme p ON p.id = a.programme_id "
        "JOIN fee_plan_instalment i ON i.fee_plan_id = f.id "
        "WHERE f.status = 'active' GROUP BY p.code, p.name ORDER BY p.code"
    ).fetchall()
    by_instalment = conn.execute(
        "SELECT i.sequence, min(i.label) AS label, count(*) AS plans, "
        "COALESCE(sum(i.amount_paise), 0) AS demand, COALESCE(sum(i.paid_paise), 0) AS collected, "
        "COALESCE(sum(i.waived_paise), 0) AS waived, "
        "COALESCE(sum(i.amount_paise - i.paid_paise - i.waived_paise), 0) AS outstanding "
        "FROM fee_plan_instalment i JOIN fee_plan f ON f.id = i.fee_plan_id "
        "WHERE f.status = 'active' GROUP BY i.sequence ORDER BY i.sequence"
    ).fetchall()
    by_month = conn.execute(
        "SELECT to_char(r.issued_on, 'YYYY-MM') AS month, count(DISTINCT r.id) AS receipts, "
        "COALESCE(sum(a.amount_paise), 0) AS collected "
        "FROM payment_allocation a JOIN receipt r ON r.id = a.receipt_id "
        "WHERE a.status = 'active' AND a.kind = 'instalment' GROUP BY 1 ORDER BY 1"
    ).fetchall()
    return {
        "generated_at": _iso(datetime.now(timezone.utc)),
        "summary": {
            "demand_paise": demand,
            "collected_paise": collected,
            "waived_paise": waived,
            "outstanding_paise": outstanding,
            "credit_paise": int(credit),
            "refunded_paise": int(refunded),
            "active_plans": int(totals["plans"]),
            "collection_percent": round(collected / payable * 100, 1) if payable > 0 else 0.0,
        },
        "by_programme": [
            {
                "code": r["code"],
                "name": r["name"],
                "students": int(r["students"]),
                "demand_paise": int(r["demand"]),
                "collected_paise": int(r["collected"]),
                "waived_paise": int(r["waived"]),
                "outstanding_paise": int(r["outstanding"]),
            }
            for r in by_programme
        ],
        "by_instalment": [
            {
                "sequence": int(r["sequence"]),
                "label": r["label"],
                "plans": int(r["plans"]),
                "demand_paise": int(r["demand"]),
                "collected_paise": int(r["collected"]),
                "waived_paise": int(r["waived"]),
                "outstanding_paise": int(r["outstanding"]),
            }
            for r in by_instalment
        ],
        "by_month": [
            {
                "month": r["month"],
                "receipts": int(r["receipts"]),
                "collected_paise": int(r["collected"]),
            }
            for r in by_month
        ],
    }


@router.get("/reports/collection")
def collection_report(request: Request, user: CurrentUser = Depends(require_permission("reports.read"))) -> dict:
    page_params(request, set())
    with app_connection(user.organization_id) as conn:
        return _collection_data(conn)


@router.get("/reports/collection.csv")
def collection_csv(request: Request, user: CurrentUser = Depends(require_permission("reports.read"))) -> Response:
    page_params(request, set())
    with app_connection(user.organization_id) as conn:
        data = _collection_data(conn)
        rows = conn.execute(
            "SELECT s.student_no, s.full_name, p.code AS programme_code, "
            "COALESCE(sum(i.amount_paise), 0) AS demand, COALESCE(sum(i.paid_paise), 0) AS collected, "
            "COALESCE(sum(i.waived_paise), 0) AS waived, "
            "COALESCE(sum(i.amount_paise - i.paid_paise - i.waived_paise), 0) AS outstanding "
            "FROM fee_plan f JOIN application a ON a.id = f.application_id "
            "JOIN programme p ON p.id = a.programme_id "
            "JOIN student s ON s.id = f.student_id "
            "JOIN fee_plan_instalment i ON i.fee_plan_id = f.id "
            "WHERE f.status = 'active' GROUP BY s.student_no, s.full_name, p.code ORDER BY s.student_no"
        ).fetchall()
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow([
            "student_no", "student_name", "programme", "demand_paise", "collected_paise",
            "waived_paise", "outstanding_paise",
        ])
        for r in rows:
            writer.writerow([
                r["student_no"], r["full_name"], r["programme_code"], int(r["demand"]),
                int(r["collected"]), int(r["waived"]), int(r["outstanding"]),
            ])
        write_audit(
            conn, organization_id=user.organization_id, actor_user_id=user.user_id,
            actor_role=user.role_code, action="reports.exported", entity_type="report",
            summary="Fee collection CSV exported",
            data={"report": "collection", "students": len(rows), "collected_paise": data["summary"]["collected_paise"]},
            request_id=_request_id(request), ip=_ip(request),
        )
    return Response(
        content=buffer.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="fee_collection.csv"'},
    )
