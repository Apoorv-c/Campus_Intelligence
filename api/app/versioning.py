"""Optimistic locking (PRD 11): a record has a version number.
Send If-Match: "3" when you edit. If the record is now at another version,
the API returns 409 STALE_VERSION."""

from fastapi import Request

from .errors import AppError


def parse_if_match(request: Request) -> int | None:
    raw = request.headers.get("if-match")
    if raw is None or raw.strip() == "":
        return None
    value = raw.strip()
    if value.startswith('W/"'):
        value = value[3:]
    value = value.strip('"')
    try:
        return int(value)
    except ValueError as exc:
        raise AppError(400, "INVALID_VERSION", 'If-Match must be a version number, for example "3".') from exc


def check_version(expected: int | None, current: int, *, entity: str = "This record") -> None:
    if expected is None:
        return
    if expected != current:
        raise AppError(
            409,
            "STALE_VERSION",
            f"{entity} changed by someone else. Reload it and try again.",
            fields={"current_version": str(current), "your_version": str(expected)},
        )
