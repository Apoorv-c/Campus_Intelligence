"""AI providers for the gateway (PRD 13).

- MockProvider: no network, no key, no cost. Deterministic answers from the data
  text. This is the default, so the demo and the tests work offline.
- OpenAICompatibleProvider: any chat-completions endpoint in the OpenAI format
  (for example BytePlus ModelArk, OpenAI, or a local server). Set
  AI_PROVIDER=openai_compatible, AI_API_KEY, AI_BASE_URL and AI_MODEL.
"""

import json
import re
from dataclasses import dataclass

import httpx

from ..config import settings


class ProviderError(Exception):
    """The provider could not be used."""

    code = "AI_UNAVAILABLE"


class ProviderTimeout(ProviderError):
    """The provider did not answer in time."""

    code = "AI_TIMEOUT"


@dataclass
class AIRequest:
    purpose: str
    model: str
    system_prompt: str
    user_prompt: str
    max_output_tokens: int
    timeout_seconds: float


@dataclass
class ProviderReply:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _between(text: str, tag: str) -> str:
    match = re.search(rf"<{tag}[^>]*>\n?(.*?)\n?</{tag}>", text, flags=re.S)
    return match.group(1) if match else ""


class MockProvider:
    """Deterministic reader, writer and sorter. No network, no cost."""

    name = "mock"

    def complete(self, request: AIRequest) -> ProviderReply:
        if request.purpose == "document_reader":
            data = _mock_document(_between(request.user_prompt, "document"))
        elif request.purpose == "notice_writer":
            data = _mock_notice(request.user_prompt)
        elif request.purpose == "reply_sorter":
            data = _mock_sort(_between(request.user_prompt, "message"))
        else:
            raise ProviderError(f"Unknown purpose: {request.purpose}")
        text = json.dumps(data)
        return ProviderReply(
            text=text,
            provider=self.name,
            model=request.model,
            input_tokens=_tokens(request.system_prompt + request.user_prompt),
            output_tokens=_tokens(text),
        )


def _field(text: str, names: set[str]) -> str | None:
    for line in text.splitlines():
        match = re.match(r"^\s*([A-Za-z][A-Za-z /]{0,40}?)\s*:\s*(.+?)\s*$", line)
        if match and match.group(1).strip().lower() in names:
            return match.group(2).strip()
    return None


def _mock_document(text: str) -> dict:
    lower = text.lower()
    name = _field(text, {"name", "candidate name", "student name"})
    dob_raw = _field(text, {"date of birth", "dob", "date of birth (yyyy-mm-dd)"})
    dob_match = re.search(r"\d{4}-\d{2}-\d{2}", dob_raw or "")
    marks_raw = _field(text, {"marks", "percentage", "marks (%)", "marks percentage"})
    marks = None
    if marks_raw:
        number = re.search(r"\d+(?:\.\d+)?", marks_raw.replace(",", ""))
        if number:
            marks = min(100.0, max(0.0, float(number.group(0))))
    if "percentage" in lower or "marks" in lower or "grade" in lower:
        doc_type = "marksheet"
    elif "transfer" in lower:
        doc_type = "transfer_certificate"
    elif "identity" in lower or "aadhaar" in lower or "passport" in lower:
        doc_type = "identity_proof"
    else:
        doc_type = "other"
    return {
        "document_type": doc_type,
        "candidate_name": name[:120] if name else None,
        "date_of_birth": dob_match.group(0) if dob_match else None,
        "guardian_name": (lambda v: v[:120] if v else None)(
            _field(text, {"guardian", "guardian name", "father", "father's name", "mother's name"})
        ),
        "previous_school": (lambda v: v[:160] if v else None)(
            _field(text, {"school", "previous school", "institute", "college"})
        ),
        "board_or_university": (lambda v: v[:160] if v else None)(
            _field(text, {"board", "university", "board/university", "board or university"})
        ),
        "marks_percentage": marks,
        "confidence": "medium" if name else "low",
        "notes": "Mock reader suggestion. Check every value on the document.",
    }


def _mock_notice(user_prompt: str) -> dict:
    topic = ""
    facts: list[tuple[str, str]] = []
    for line in _between(user_prompt, "facts").splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            if key.strip() and value.strip():
                facts.append((key.strip(), value.strip()))
    match = re.search(r"^Topic:\s*(.+)$", user_prompt, flags=re.M)
    if match:
        topic = match.group(1).strip()
    subject = (f"Notice: {topic}" if topic else "Notice")[:120]
    lines = [f"{key}: {value}" for key, value in facts]
    body = "Dear Student / Guardian,\n\n" + "\n".join(lines) + "\n\nOffice"
    sensitive = any(word in " ".join(k for k, _ in facts).lower() for word in ("fee", "amount", "payment", "result"))
    return {
        "subject": subject,
        "body": body[:2000],
        "sensitive": sensitive,
        "confidence": "medium" if facts else "low",
    }


def _mock_sort(message: str) -> dict:
    lower = message.lower()
    if any(word in lower for word in ("fee", "instalment", "installment", "receipt", "payment", "paid")):
        category = "fee_payment"
        action = "Send the message to the Accounts Officer."
    elif any(word in lower for word in ("document", "certificate", "marksheet", "upload", "verify")):
        category = "document_query"
        action = "Check the document checklist for the applicant."
    elif any(word in lower for word in ("timetable", "class", "room", "lecture", "hours")):
        category = "timetable_query"
        action = "Send the message to the TimeTable Coordinator."
    elif any(word in lower for word in ("admission", "apply", "application", "enquiry", "seat", "course")):
        category = "admission_enquiry"
        action = "Send the admission details and the application link."
    else:
        category = "other"
        action = "Read the message and reply by hand."
    urgent = any(word in lower for word in ("urgent", "today", "last date", "immediately", "asap"))
    sensitive = any(word in lower for word in ("refund", "complaint", "wrong", "error", "money"))
    return {
        "category": category,
        "urgency": "high" if urgent else "normal",
        "needs_human": bool(urgent or sensitive or category in ("fee_payment", "other")),
        "suggested_action": action,
        "confidence": "low" if category == "other" else "medium",
    }


class OpenAICompatibleProvider:
    """Chat-completions endpoint in the OpenAI format, asked for a JSON object."""

    name = "openai_compatible"

    def __init__(self) -> None:
        if not settings.ai_api_key or not settings.ai_base_url:
            raise ProviderError("The AI provider is not configured. Set AI_API_KEY and AI_BASE_URL.")
        self.api_key = settings.ai_api_key
        self.base_url = settings.ai_base_url.rstrip("/")

    def complete(self, request: AIRequest) -> ProviderReply:
        payload = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": request.max_output_tokens,
            "temperature": 0,
        }
        try:
            with httpx.Client(timeout=request.timeout_seconds) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeout("The AI provider did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("The AI provider could not be reached.") from exc
        if response.status_code >= 400:
            raise ProviderError(f"The AI provider returned {response.status_code}.")
        try:
            body = response.json()
            text = body["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("The AI provider returned an unexpected shape.") from exc
        usage = body.get("usage") or {}
        return ProviderReply(
            text=text or "",
            provider=self.name,
            model=str(body.get("model") or request.model),
            input_tokens=int(usage.get("prompt_tokens") or _tokens(request.system_prompt + request.user_prompt)),
            output_tokens=int(usage.get("completion_tokens") or _tokens(str(text))),
        )


def get_provider():
    name = settings.ai_provider.strip().lower()
    if name == "mock":
        return MockProvider()
    if name in ("openai_compatible", "openai"):
        return OpenAICompatibleProvider()
    raise ProviderError(f"Unknown AI provider: {name}")
