"""Apply SQL migrations from db/migrations in name order.

Usage (from api/, with the virtual environment active):
    python -m app.migrate
"""

import hashlib
from pathlib import Path

import psycopg

from .config import settings

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"


def run() -> None:
    if not MIGRATIONS_DIR.is_dir():
        raise SystemExit(f"Migrations folder not found: {MIGRATIONS_DIR}")

    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name        text PRIMARY KEY,
                sha256      text NOT NULL,
                applied_at  timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        applied = {
            row[0]: row[1]
            for row in conn.execute("SELECT name, sha256 FROM schema_migrations").fetchall()
        }

        files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        pending = 0
        for path in files:
            sql = path.read_text(encoding="utf-8")
            digest = hashlib.sha256(sql.encode("utf-8")).hexdigest()
            if path.name in applied:
                if applied[path.name] != digest:
                    raise SystemExit(f"Migration {path.name} changed after it was applied.")
                continue
            with conn.transaction():
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO schema_migrations (name, sha256) VALUES (%s, %s)",
                    (path.name, digest),
                )
            pending += 1
            print(f"applied {path.name}")

        if pending == 0:
            print("migrations up to date")


if __name__ == "__main__":
    run()
