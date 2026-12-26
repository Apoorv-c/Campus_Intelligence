"""AI helper endpoints (PRD 13).

All three helpers return suggestions only. Nothing here writes a business
record. The officer checks the answer and types or confirms the values.
"""

from fastapi import APIRouter, Body, Depends, Request

from ..auth import CurrentUser, require_permission
from ..config import settings
from ..errors import AppError
from . import gateway
from .prompts import list_prompts

router = APIRouter(prefix="/ai")


def _require_object(payload) -> None:
    if not isinstance(payload, dict):
        raise AppError(422, "VALIDATION_ERROR", "Send a JSON object.", fields={"body": "must be an object"})


def _unknown_fields(payload: dict, allowed: set[str], errors: dict[str, str]) -> None:
    for key in payload:
        if key not in allowed:
            errors[key] = "Unknown field."


@router.get("/prompts")
def prompts(user: CurrentUser = Depends(require_permission("ai.use"))) -> dict:
    return {"prompts": list_prompts()}


@router.get("/usage")
def usage(user: CurrentUser = Depends(require_permission("ai.use"))) -> dict:
    limit_micros = settings.ai_daily_limit_paise * 1000
    used = gateway.used_today_micros(user.organization_id)
    return {
        "used_micros": used,
        "limit_micros": limit_micros,
        "remaining_micros": max(0, limit_micros - used),
        "limit_paise": settings.ai_daily_limit_paise,
        "calls_today": gateway.calls_today(user.organization_id),
        "provider": settings.ai_provider,
        "model": settings.ai_model,
    }


@router.post("/document-reader")
def document_reader(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("ai.use")),
) -> dict:
    _require_object(payload)
    errors: dict[str, str] = {}
    _unknown_fields(payload, {"document_text", "file_name"}, errors)
    text = str(payload.get("document_text") or "").strip()
    if len(text) < 5:
        errors["document_text"] = "Paste the document text (at least 5 characters)."
    elif len(text) > 50000:
        errors["document_text"] = "The text is too long. Cut it to 50,000 characters."
    file_name = str(payload.get("file_name") or "").strip()[:120]
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    prompt, data, meta = gateway.run(
        "document_reader",
        {"document_text": text, "file_name": file_name},
        user=user,
        request_id=getattr(request.state, "request_id", None),
    )
    return {
        "suggestions": data,
        "suggestion_only": True,
        "needs_officer_check": True,
        "prompt": {"name": prompt.name, "version": prompt.version},
        **meta,
    }


@router.post("/notice-writer")
def notice_writer(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("ai.use")),
) -> dict:
    _require_object(payload)
    errors: dict[str, str] = {}
    _unknown_fields(payload, {"topic", "facts", "tone", "channel"}, errors)
    topic = str(payload.get("topic") or "").strip()
    if len(topic) < 3 or len(topic) > 200:
        errors["topic"] = "Use 3 to 200 characters."
    tone = str(payload.get("tone") or "friendly").strip().lower()
    if tone not in ("friendly", "formal"):
        errors["tone"] = "Choose friendly or formal."
    channel = str(payload.get("channel") or "portal").strip().lower()
    if channel not in ("email", "portal"):
        errors["channel"] = "Choose email or portal."
    raw_facts = payload.get("facts") or {}
    facts: dict[str, str] = {}
    if not isinstance(raw_facts, dict):
        errors["facts"] = "Send facts as an object of name and value."
    else:
        if len(raw_facts) > 20:
            errors["facts"] = "Use at most 20 facts."
        for key, value in raw_facts.items():
            name = str(key).strip()
            if not name or len(name) > 60 or not isinstance(value, (str, int, float)):
                errors["facts"] = "Each fact needs a name of 1 to 60 characters and a text value."
                break
            text = str(value).strip()
            if len(text) > 300:
                errors["facts"] = "Keep each fact value under 300 characters."
                break
            facts[name] = text
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    prompt, data, meta = gateway.run(
        "notice_writer",
        {"topic": topic, "facts": facts, "tone": tone, "channel": channel},
        user=user,
        request_id=getattr(request.state, "request_id", None),
    )
    return {
        "draft": data,
        "draft_only": True,
        "needs_officer_check": True,
        "prompt": {"name": prompt.name, "version": prompt.version},
        **meta,
    }


@router.post("/reply-sorter")
def reply_sorter(
    request: Request,
    payload: dict = Body(...),
    user: CurrentUser = Depends(require_permission("ai.use")),
) -> dict:
    _require_object(payload)
    errors: dict[str, str] = {}
    _unknown_fields(payload, {"message"}, errors)
    message = str(payload.get("message") or "").strip()
    if len(message) < 5:
        errors["message"] = "Paste the message (at least 5 characters)."
    elif len(message) > 5000:
        errors["message"] = "The message is too long. Cut it to 5,000 characters."
    if errors:
        raise AppError(422, "VALIDATION_ERROR", "Some fields are not valid.", fields=errors)

    prompt, data, meta = gateway.run(
        "reply_sorter",
        {"message": message},
        user=user,
        request_id=getattr(request.state, "request_id", None),
    )
    return {
        "sort": data,
        "sort_only": True,
        "needs_officer_check": True,
        "prompt": {"name": prompt.name, "version": prompt.version},
        **meta,
    }
