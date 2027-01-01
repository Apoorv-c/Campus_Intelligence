"""ParentConnect pure rules (PRD 6.3 CI-M3, AC1 to AC4, T-10).

No database access here:

- evaluate_recipients(...): who may get a notice and who may not, with the reason.
- check_template_body(...) / render_body(...): approved templates only; least
  information (no amounts); placeholders are checked.
- quiet_hours_send_at(now, urgency): quiet hours 20:00 to 08:00; a normal
  notice created in that window is sent at 08:00 the next day (AC4).
- weekly_allows(...): at most 3 normal messages a week per guardian; more are
  combined into one summary.
- mask_email / mask_mobile: masked contacts for the delivery report.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

QUIET_START = 20
QUIET_END = 8
WEEKLY_NORMAL_LIMIT = 3
SUMMARY_WINDOW_DAYS = 7
REPLY_MAX_CHARS = 1000

PLACEHOLDERS = {"student_name", "institution"}
PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
AMOUNT_RE = re.compile(r"(₹|rs\.?|inr)\s*\d|\b\d{1,3}(,\d{3})+\b|\b\d{4,}\b", re.IGNORECASE)

REASON_LABELS = {
    "link_unverified": "Link not verified",
    "link_paused": "Access paused (student is 18)",
    "guardian_blocked": "Contact blocked (wrong number)",
    "no_consent": "Guardian has not agreed to this topic",
    "no_channel": "No email address and no portal account",
}

SKIP_STATUS = {
    "no_consent": "skipped_consent",
    "link_unverified": "skipped_link_unverified",
    "link_paused": "skipped_link_paused",
    "guardian_blocked": "skipped_guardian_blocked",
    "no_channel": "skipped_no_channel",
}


def evaluate_recipients(
    students: list[dict],
    links: list[dict],
    guardians: dict[str, dict],
    consents: dict[tuple[str, str], bool],
    topic: str,
    *,
    legal_duty: bool = False,
    urgency: str = "normal",
) -> dict:
    """Find students, then guardians, then check link, topic, consent and channel.

    students: [{student_id, full_name}]
    links: [{id, student_id, guardian_id, status}]
    guardians: {guardian_id: {id, full_name, email, mobile, preferred_language, status, user_id}}
    consents: {(link_id, topic): True/False} (latest row wins)
    Returns send list, not_sent list with reasons, and counts for the preview.
    """
    links_by_student: dict[str, list[dict]] = {}
    for link in links:
        links_by_student.setdefault(str(link["student_id"]), []).append(link)

    send: list[dict] = []
    not_sent: list[dict] = []
    for student in students:
        sid = str(student["student_id"])
        student_links = links_by_student.get(sid, [])
        for link in student_links:
            gid = str(link["guardian_id"])
            guardian = guardians.get(gid) or {}
            base = {
                "student_id": sid,
                "student_name": student.get("full_name"),
                "guardian_id": gid,
                "guardian_name": guardian.get("full_name"),
                "link_id": str(link["id"]),
            }
            status = guardian.get("status", "active")
            if link["status"] == "paused":
                not_sent.append({**base, "reason": "link_paused", "reason_text": REASON_LABELS["link_paused"]})
                continue
            if link["status"] != "verified":
                not_sent.append({**base, "reason": "link_unverified", "reason_text": REASON_LABELS["link_unverified"]})
                continue
            if status == "blocked":
                not_sent.append({**base, "reason": "guardian_blocked", "reason_text": REASON_LABELS["guardian_blocked"]})
                continue
            if not legal_duty and not consents.get((str(link["id"]), topic), False):
                not_sent.append({**base, "reason": "no_consent", "reason_text": REASON_LABELS["no_consent"]})
                continue
            has_email = bool((guardian.get("email") or "").strip())
            has_portal = bool(guardian.get("user_id"))
            if not has_email and not has_portal:
                not_sent.append({**base, "reason": "no_channel", "reason_text": REASON_LABELS["no_channel"]})
                continue
            send.append(
                {
                    **base,
                    "email": guardian.get("email"),
                    "preferred_language": guardian.get("preferred_language", "en"),
                    "channels": ["portal"] + (["email"] if has_email else []),
                    "portal_user_id": guardian.get("user_id"),
                }
            )

    reasons = Counter(item["reason"] for item in not_sent)
    languages = Counter(item["preferred_language"] for item in send)
    return {
        "send": send,
        "not_sent": not_sent,
        "counts": {
            "students": len(students),
            "to_send": len(send),
            "not_sent": len(not_sent),
            "reasons": dict(sorted(reasons.items())),
            "by_language": dict(sorted(languages.items())),
            "urgency": urgency,
            "legal_duty": bool(legal_duty),
        },
    }


def check_template_body(body: str) -> str | None:
    """Return an error text when a template body is not acceptable, else None."""
    text = (body or "").strip()
    if len(text) < 10 or len(text) > 600:
        return "Use 10 to 600 characters."
    for name in PLACEHOLDER_RE.findall(text):
        if name not in PLACEHOLDERS:
            return f"Unknown placeholder {{{name}}}. Use only {', '.join('{' + p + '}' for p in sorted(PLACEHOLDERS))}."
    if AMOUNT_RE.search(text):
        return "Do not put amounts, reference numbers or long numbers in a message. Use the portal for details."
    return None


def render_body(body: str, student_name: str, institution: str) -> str:
    text = body.replace("{student_name}", student_name).replace("{institution}", institution)
    return PLACEHOLDER_RE.sub("", text)


def quiet_hours_send_at(now: datetime, urgency: str = "normal") -> datetime:
    """Quiet hours 20:00 to 08:00. Normal notices go out at 08:00 next day (AC4)."""
    if urgency == "urgent":
        return now
    hour = now.hour
    if hour >= QUIET_START:
        next_day = (now + timedelta(days=1)).replace(hour=QUIET_END, minute=0, second=0, microsecond=0)
        return next_day
    if hour < QUIET_END:
        return now.replace(hour=QUIET_END, minute=0, second=0, microsecond=0)
    return now


def weekly_allows(recent_normal_count: int) -> bool:
    """At most 3 normal messages a week for each guardian. More go into one summary."""
    return recent_normal_count < WEEKLY_NORMAL_LIMIT


def mask_email(email: str | None) -> str:
    if not email:
        return ""
    value = str(email).strip()
    if "@" not in value:
        return value[:1] + "***"
    local, domain = value.split("@", 1)
    return f"{local[:1]}***@{domain}"


def mask_mobile(mobile: str | None) -> str:
    if not mobile:
        return ""
    value = str(mobile).strip()
    if len(value) <= 4:
        return "*" * len(value)
    return value[:2] + "*" * (len(value) - 4) + value[-2:]


def reply_error(body: Any) -> str | None:
    if body is None:
        return "Type a reply."
    text = str(body).strip()
    if len(text) < 1:
        return "Type a reply."
    if len(text) > REPLY_MAX_CHARS:
        return f"Use at most {REPLY_MAX_CHARS} characters."
    return None
