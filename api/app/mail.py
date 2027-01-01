"""Email adapter with a local mail catcher (PRD 6.3 K, CP8).

In P0 no network mail is sent. Every message is written to the `email_catcher`
table so a developer can read it. Set `MAIL_PROVIDER=down` to simulate a
delivery provider that is down (the delivery becomes "email_delayed" and the
portal card stays).
"""

from __future__ import annotations

import os


class MailDown(Exception):
    """The email provider is not available."""


def provider() -> str:
    return os.environ.get("MAIL_PROVIDER", "catcher").strip().lower() or "catcher"


def send_email(conn, org_id: str, to_email: str, subject: str, body: str, delivery_id: str | None = None) -> str:
    """Record one email in the local catcher. Returns the catcher row id."""
    if provider() == "down":
        raise MailDown("The email provider is down.")
    row = conn.execute(
        "INSERT INTO email_catcher (organization_id, to_email, subject, body, notice_delivery_id) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (org_id, to_email, subject, body, delivery_id),
    ).fetchone()
    return str(row["id"])
