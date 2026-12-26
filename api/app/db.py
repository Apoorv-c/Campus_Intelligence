from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from .config import settings


@contextmanager
def connection():
    """One transaction per block. Commits on success, rolls back on error."""
    with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
        yield conn


def check_db() -> tuple[bool, dict]:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3) as conn:
            server = conn.execute("SELECT version()").fetchone()[0]
            rows = conn.execute(
                "SELECT extname FROM pg_extension WHERE extname IN ('vector', 'citext', 'pgcrypto') ORDER BY 1"
            ).fetchall()
        return True, {
            "server": server.split(" ")[1] if " " in server else server,
            "extensions": [r[0] for r in rows],
        }
    except Exception as exc:  # noqa: BLE001 - health check must not crash
        return False, {"error": str(exc)}
