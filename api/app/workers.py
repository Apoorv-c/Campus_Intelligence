"""Background worker: expire offers and seat holds (PRD 3, 8, 14).

The reply time of an offer is stored on the offer and on its seat hold.
Every 5 minutes this worker releases holds whose reply time has ended:
- seat_hold -> expired
- offer -> expired
- application -> offer_expired (only when it is still offered)
- one audit row and one outbox event per expired offer

Run once (tests, manual):
    python -m app.workers --once

Run forever (separate process if wanted):
    python -m app.workers
"""

import argparse
import asyncio
import json
import logging
import time
from datetime import datetime, timezone

from .config import settings
from .db import connection

logger = logging.getLogger("campus")


def expire_offers(now: datetime | None = None) -> dict:
    """Release every active seat hold whose reply time has ended."""
    now = now or datetime.now(timezone.utc)
    expired = 0
    with connection() as conn:
        holds = conn.execute(
            """
            SELECT id, organization_id, application_id, offer_id
            FROM seat_hold
            WHERE status = 'active' AND expires_at <= %s
            FOR UPDATE SKIP LOCKED
            """,
            (now,),
        ).fetchall()
        for hold in holds:
            conn.execute(
                """
                UPDATE seat_hold
                SET status = 'expired', released_at = %s,
                    release_reason = 'Offer reply time ended', version = version + 1
                WHERE id = %s
                """,
                (now, hold["id"]),
            )
            if hold["offer_id"]:
                conn.execute(
                    "UPDATE offer SET status = 'expired', version = version + 1 "
                    "WHERE id = %s AND status = 'active'",
                    (hold["offer_id"],),
                )
            app = conn.execute(
                "SELECT id, status FROM application WHERE id = %s FOR UPDATE",
                (hold["application_id"],),
            ).fetchone()
            if app is not None and app["status"] == "offered":
                conn.execute(
                    "UPDATE application SET status = 'offer_expired', version = version + 1 WHERE id = %s",
                    (app["id"],),
                )
            conn.execute(
                """
                INSERT INTO audit_event
                    (organization_id, actor_role, action, entity_type, entity_id, summary, data)
                VALUES (%s, 'system', 'admissions.offer.expired', 'application', %s, %s, %s::jsonb)
                """,
                (
                    hold["organization_id"],
                    hold["application_id"],
                    "Offer expired and the seat hold was released",
                    json.dumps({"seat_hold_id": str(hold["id"]), "offer_id": str(hold["offer_id"]) if hold["offer_id"] else None}),
                ),
            )
            conn.execute(
                """
                INSERT INTO outbox_event (organization_id, event_type, entity_type, entity_id, payload)
                VALUES (%s, 'offer_expired', 'application', %s, %s::jsonb)
                """,
                (
                    hold["organization_id"],
                    hold["application_id"],
                    json.dumps({"application_id": str(hold["application_id"]), "released_on": now.isoformat()}),
                ),
            )
            expired += 1
    return {"expired": expired}


def run_forever(interval: int | None = None) -> None:
    wait = interval or settings.offer_expiry_interval_seconds
    while True:
        try:
            result = expire_offers()
            if result["expired"]:
                logger.info("offer expiry worker released %s holds", result["expired"])
        except Exception:  # noqa: BLE001 - the worker keeps running
            logger.exception("offer expiry run failed")
        time.sleep(wait)


async def offer_expiry_loop(interval: int | None = None) -> None:
    """Loop for the API process: wait first, then release holds every 5 minutes."""
    wait = interval or settings.offer_expiry_interval_seconds
    while True:
        await asyncio.sleep(wait)
        try:
            result = await asyncio.to_thread(expire_offers)
            if result["expired"]:
                logger.info("offer expiry worker released %s holds", result["expired"])
        except Exception:  # noqa: BLE001 - the worker keeps running
            logger.exception("offer expiry run failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Campus Intelligence background worker")
    parser.add_argument("--once", action="store_true", help="run one expiry pass and exit")
    args = parser.parse_args()
    if args.once:
        print(expire_offers())
    else:
        run_forever()
