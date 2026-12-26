"""AI gateway: one door for every AI call (PRD 13).

For each call the gateway:
1. loads the prompt file (name + version) and its JSON schema;
2. checks the daily cost limit for the organization;
3. wraps the data so text from a file or a message stays data (hidden text guard);
4. calls the provider with a timeout and retries;
5. checks the reply against the JSON schema. A bad reply is never passed on;
6. writes one ai_call row with tokens, cost, attempts and status.

If the provider fails or the reply is bad, the caller gets 503 with a message
that tells the officer to type the values by hand.
"""

import json
import re
import time
from datetime import datetime, timezone
from typing import Any

from jsonschema import Draft202012Validator

from ..config import settings
from ..db import app_connection
from ..errors import AppError
from . import providers
from .prompts import Prompt, load_prompt

PURPOSES = {"document_reader", "notice_writer", "reply_sorter"}
MAX_OUTPUT_TOKENS = 800
TODAY_SQL = "(created_at AT TIME ZONE 'Asia/Kolkata')::date = (now() AT TIME ZONE 'Asia/Kolkata')::date"

_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(text: str, max_chars: int | None = None) -> str:
    """Remove hidden characters, tidy line breaks and cut very long text."""
    cleaned = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    cleaned = cleaned.translate(_INVISIBLE)
    cleaned = "\n".join(line.rstrip() for line in cleaned.split("\n"))
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    limit = max_chars or settings.ai_max_document_chars
    if len(cleaned) > limit:
        cleaned = cleaned[:limit] + "\n[text cut here]"
    return cleaned


def wrap_data(tag: str, text: str, *, attrs: str = "") -> str:
    """Put untrusted text inside a tag. Text cannot close the tag early."""
    safe = text.replace("</", "< /")
    opening = f"<{tag} {attrs}>" if attrs else f"<{tag}>"
    return f"{opening}\n{safe}\n</{tag}>"


def _safe_attr(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "", value)[:80].strip()
    return cleaned or "document"


def build_user_prompt(purpose: str, payload: dict) -> str:
    if purpose == "document_reader":
        return wrap_data(
            "document",
            clean_text(payload["document_text"]),
            attrs=f'file_name="{_safe_attr(payload.get("file_name") or "document")}"',
        )
    if purpose == "notice_writer":
        lines = [
            f"Topic: {clean_text(str(payload.get('topic', '')), 200)}",
            f"Tone: {payload.get('tone', 'friendly')}",
            f"Channel: {payload.get('channel', 'portal')}",
        ]
        facts = payload.get("facts") or {}
        fact_lines = [f"{clean_text(str(k), 60)}: {clean_text(str(v), 300)}" for k, v in facts.items()]
        return "\n".join(lines) + "\n\n" + wrap_data("facts", "\n".join(fact_lines), attrs="")
    if purpose == "reply_sorter":
        return wrap_data("message", clean_text(payload["message"], 5000))
    raise ValueError(purpose)


def _parse_and_check(validator: Draft202012Validator, text: str) -> tuple[dict | None, str | None]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None, "not_json"
    if not isinstance(data, dict):
        return None, "not_object"
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        return None, errors[0].message
    return data, None


def compute_cost(input_tokens: int, output_tokens: int) -> int:
    """Cost in micro-rupees (1 rupee = 1,000,000 micros)."""
    return (
        input_tokens * settings.ai_input_price_micros_per_1k
        + output_tokens * settings.ai_output_price_micros_per_1k
    ) // 1000


def _log(
    *,
    user,
    prompt: Prompt,
    purpose: str,
    provider: str,
    model: str,
    status: str,
    attempts: int,
    latency_ms: int | None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_micros: int = 0,
    error_code: str | None = None,
    request_id: str | None = None,
) -> str:
    with app_connection(user.organization_id) as conn:
        row = conn.execute(
            """
            INSERT INTO ai_call
                (organization_id, actor_user_id, purpose, prompt_name, prompt_version,
                 provider, model, status, attempts, latency_ms, input_tokens, output_tokens,
                 cost_micros, error_code, request_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                user.organization_id,
                user.user_id,
                purpose,
                prompt.name,
                prompt.version,
                provider,
                model,
                status,
                attempts,
                latency_ms,
                input_tokens,
                output_tokens,
                cost_micros,
                error_code,
                request_id,
            ),
        ).fetchone()
    return str(row["id"])


def used_today_micros(organization_id: str) -> int:
    with app_connection(organization_id) as conn:
        row = conn.execute(
            f"SELECT COALESCE(SUM(cost_micros), 0) AS used FROM ai_call WHERE {TODAY_SQL}"
        ).fetchone()
    return int(row["used"])


def calls_today(organization_id: str) -> int:
    with app_connection(organization_id) as conn:
        row = conn.execute(f"SELECT count(*) AS n FROM ai_call WHERE {TODAY_SQL}").fetchone()
    return int(row["n"])


def run(
    purpose: str, payload: dict, *, user, request_id: str | None
) -> tuple[Prompt, dict[str, Any], dict[str, Any]]:
    """Run one AI task. Returns (prompt, data, meta) or raises AppError."""
    if purpose not in PURPOSES:
        raise ValueError(purpose)

    prompt = load_prompt(purpose)
    model = settings.ai_model
    provider_name = settings.ai_provider.strip().lower()
    started = time.perf_counter()

    limit_micros = settings.ai_daily_limit_paise * 1000
    used = used_today_micros(user.organization_id)
    if used >= limit_micros:
        _log(
            user=user,
            prompt=prompt,
            purpose=purpose,
            provider=provider_name,
            model=model,
            status="budget_blocked",
            attempts=0,
            latency_ms=0,
            error_code="AI_DAILY_LIMIT",
            request_id=request_id,
        )
        raise AppError(
            429,
            "AI_DAILY_LIMIT",
            "Today's AI limit is reached. Type the values by hand or try again tomorrow.",
        )

    system_prompt = (
        prompt.text.strip()
        + "\n\nReturn only JSON that matches this JSON schema:\n"
        + json.dumps(prompt.schema)
    )
    user_prompt = build_user_prompt(purpose, payload)
    validator = Draft202012Validator(prompt.schema)
    attempts_allowed = max(1, settings.ai_retries + 1)

    try:
        provider = providers.get_provider()
    except providers.ProviderError as exc:
        _log(
            user=user,
            prompt=prompt,
            purpose=purpose,
            provider=provider_name,
            model=model,
            status="provider_error",
            attempts=0,
            latency_ms=0,
            error_code=exc.code,
            request_id=request_id,
        )
        raise AppError(
            503,
            "AI_UNAVAILABLE",
            "The AI helper is not available right now. Type the values by hand.",
        ) from exc

    total_in = 0
    total_out = 0
    attempts = 0
    last_code = "AI_UNAVAILABLE"
    last_status = "provider_error"
    last_message = "The AI helper is not available right now. Type the values by hand."

    for attempt in range(1, attempts_allowed + 1):
        attempts = attempt
        try:
            reply = provider.complete(
                providers.AIRequest(
                    purpose=purpose,
                    model=model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                    timeout_seconds=settings.ai_timeout_seconds,
                )
            )
        except providers.ProviderTimeout:
            last_code = "AI_TIMEOUT"
            last_status = "timeout"
            last_message = "The AI helper did not answer in time. Type the values by hand."
            continue
        except providers.ProviderError:
            last_code = "AI_UNAVAILABLE"
            last_status = "provider_error"
            last_message = "The AI helper is not available right now. Type the values by hand."
            continue

        total_in += reply.input_tokens
        total_out += reply.output_tokens
        provider_name = reply.provider
        model = reply.model
        data, problem = _parse_and_check(validator, reply.text)
        if problem is not None:
            last_code = "AI_INVALID_OUTPUT"
            last_status = "invalid_output"
            last_message = "The AI reply was not valid. Type the values by hand."
            continue

        cost = compute_cost(reply.input_tokens, reply.output_tokens)
        latency_ms = int((time.perf_counter() - started) * 1000)
        call_id = _log(
            user=user,
            prompt=prompt,
            purpose=purpose,
            provider=provider_name,
            model=model,
            status="ok",
            attempts=attempts,
            latency_ms=latency_ms,
            input_tokens=total_in,
            output_tokens=total_out,
            cost_micros=cost,
            request_id=request_id,
        )
        meta = {
            "ai_call_id": call_id,
            "provider": provider_name,
            "model": model,
            "attempts": attempts,
            "input_tokens": total_in,
            "output_tokens": total_out,
            "cost_micros": cost,
            "latency_ms": latency_ms,
        }
        return prompt, data, meta

    latency_ms = int((time.perf_counter() - started) * 1000)
    _log(
        user=user,
        prompt=prompt,
        purpose=purpose,
        provider=provider_name,
        model=model,
        status=last_status,
        attempts=attempts,
        latency_ms=latency_ms,
        input_tokens=total_in,
        output_tokens=total_out,
        cost_micros=compute_cost(total_in, total_out),
        error_code=last_code,
        request_id=request_id,
    )
    raise AppError(503, last_code, last_message)
