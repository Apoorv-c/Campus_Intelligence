"""Background outbox worker (PRD 8, 14).

Every change writes an outbox event in the same transaction as the change.
This worker reads pending events in order and gives each one to a handler:

- student_enrolled -> section capacity check (TimeTable AI, PRD 12.5)
- any other event -> marked as processed (no further side effect in P0)

A handler error rolls the handler work back (savepoint), keeps the event
pending, adds one attempt and sets a later available_at (30 s, 60 s, 120 s...).
After OUTBOX_MAX_ATTEMPTS tries the event is marked `failed` with `last_error`.

Run once:    python -m app.outbox --once
Run forever: python -m app.outbox
"""

import argparse
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from .config import settings
from .db import connection

logger = logging.getLogger("campus")


def _dispatch(conn, row) -> dict:
    if row["event_type"] == "student_enrolled":
        from .timetable import handle_student_enrolled

        return handle_student_enrolled(conn, row)
    return {}


def process_outbox(now: datetime | None = None, limit: int = 50) -> dict:
    """Process pending outbox events once. Safe to run again."""
    now = now or datetime.now(timezone.utc)
    processed = failed = flagged = 0
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM outbox_event
            WHERE status = 'pending' AND available_at <= %s
            ORDER BY created_at, id
            LIMIT %s FOR UPDATE SKIP LOCKED
            """,
            (now, limit),
        ).fetchall()
        for row in rows:
            try:
                with conn.transaction():
                    result = _dispatch(conn, row)
                    conn.execute(
                        """
                        UPDATE outbox_event
                        SET status = 'processed', processed_at = %s, attempts = attempts + 1,
                            last_error = NULL, version = version + 1, updated_at = now()
                        WHERE id = %s
                        """,
                        (now, row["id"]),
                    )
                if result.get("flagged"):
                    flagged += 1
                processed += 1
            except Exception as exc:  # noqa: BLE001 - one bad event must not stop the rest
                attempts = int(row["attempts"]) + 1
                status = "failed" if attempts >= settings.outbox_max_attempts else "pending"
                delay = min(3600, 30 * 2 ** (attempts - 1))
                conn.execute(
                    """
                    UPDATE outbox_event
                    SET status = %s, attempts = %s, last_error = %s,
                        available_at = %s, version = version + 1, updated_at = now()
                    WHERE id = %s
                    """,
                    (status, attempts, str(exc)[:500], now + timedelta(seconds=delay), row["id"]),
                )
                logger.warning("outbox event %s (%s) failed: %s", row["id"], row["event_type"], exc)
                failed += 1
    return {"processed": processed, "failed": failed, "flagged": flagged}


def run_forever(interval: int | None = None) -> None:
    wait = interval or settings.outbox_interval_seconds
    while True:
        try:
            result = process_outbox()
            if result["processed"] or result["failed"]:
                logger.info(
                    "outbox worker: %s processed, %s failed, %s flagged",
                    result["processed"], result["failed"], result["flagged"],
                )
        except Exception:  # noqa: BLE001 - the worker keeps running
            logger.exception("outbox run failed")
        time.sleep(wait)


async def outbox_loop(interval: int | None = None) -> None:
    """Loop for the API process: wait first, then process pending events."""
    wait = interval or settings.outbox_interval_seconds
    while True:
        await asyncio.sleep(wait)
        try:
            result = await asyncio.to_thread(process_outbox)
            if result["processed"] or result["failed"]:
                logger.info(
                    "outbox worker: %s processed, %s failed, %s flagged",
                    result["processed"], result["failed"], result["flagged"],
                )
        except Exception:  # noqa: BLE001 - the worker keeps running
            logger.exception("outbox run failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Campus Intelligence outbox worker")
    parser.add_argument("--once", action="store_true", help="process pending events once and exit")
    args = parser.parse_args()
    if args.once:
        print(process_outbox())
    else:
        run_forever()
