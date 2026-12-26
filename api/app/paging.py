"""Cursor pagination (PRD 11): ?page_size=25&cursor=...
page_size defaults to 25 and stops at 100. An unknown filter returns 400."""

import base64
import json

from fastapi import Request

from .errors import AppError

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
_RESERVED = {"page_size", "cursor"}


def encode_cursor(sort_key: str | int | None, row_id: str) -> str:
    payload = json.dumps({"k": sort_key, "id": str(row_id)}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[object, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
        return data["k"], str(data["id"])
    except Exception as exc:  # noqa: BLE001 - any bad cursor is the same error
        raise AppError(400, "INVALID_CURSOR", "The cursor is not valid.") from exc


def page_params(
    request: Request,
    allowed_filters: set[str] | frozenset[str] = frozenset(),
) -> tuple[int, str | None]:
    """Check the query string and return (page_size, cursor)."""
    query = request.query_params
    for key in query.keys():
        if key not in allowed_filters and key not in _RESERVED:
            raise AppError(
                400,
                "UNKNOWN_FILTER",
                f"Unknown filter: {key}.",
                fields={key: "unknown filter"},
            )

    raw_size = query.get("page_size")
    if raw_size is None:
        page_size = DEFAULT_PAGE_SIZE
    else:
        try:
            page_size = int(raw_size)
        except ValueError as exc:
            raise AppError(400, "INVALID_PAGE_SIZE", "page_size must be a whole number.") from exc
    if page_size < 1 or page_size > MAX_PAGE_SIZE:
        raise AppError(400, "INVALID_PAGE_SIZE", f"page_size must be between 1 and {MAX_PAGE_SIZE}.")

    return page_size, query.get("cursor")
