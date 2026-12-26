"""Create the demo organization and one user for each role.

Usage (from api/, with the virtual environment active):
    python -m app.seed

The seed uses the PRD case study only: Malwa Institute of Technology and Skills.
All demo users share one password, printed at the end.
"""

from .db import connection
from .security import hash_password

ORG = {"name": "Malwa Institute of Technology and Skills", "slug": "mit-indore"}
DEFAULT_PASSWORD = "Campus@123"

USERS = [
    ("Ritu Saxena", "ritu.saxena@mit.edu.in", "admissions_officer"),
    ("Dr. Alok Trivedi", "alok.trivedi@mit.edu.in", "registrar"),
    ("Farida Sheikh", "farida.sheikh@mit.edu.in", "accounts_officer"),
    ("Deepak Joshi", "deepak.joshi@mit.edu.in", "finance_head"),
    ("Manoj Patel", "manoj.patel@mit.edu.in", "timetable_coordinator"),
    ("Dr. Meera Iyer", "meera.iyer@mit.edu.in", "head_of_department"),
    ("Dr. Neha Kulkarni", "neha.kulkarni@mit.edu.in", "teacher"),
    ("Sunita Bhide", "sunita.bhide@mit.edu.in", "campus_administrator"),
    ("Vikram Chauhan", "vikram.chauhan@mit.edu.in", "placement_officer"),
    ("Riya Verma", "riya.verma@mit.edu.in", "student"),
    ("Sanjay Kumar Verma", "sanjay.verma@mit.edu.in", "guardian"),
    ("System Administrator", "admin@mit.edu.in", "system_administrator"),
]


def run() -> None:
    with connection() as conn:
        org = conn.execute(
            """
            INSERT INTO organization (name, slug) VALUES (%s, %s)
            ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name
            RETURNING id
            """,
            (ORG["name"], ORG["slug"]),
        ).fetchone()
        created = 0
        for full_name, email, role in USERS:
            exists = conn.execute("SELECT id FROM app_user WHERE email = %s", (email,)).fetchone()
            if exists:
                continue
            conn.execute(
                """
                INSERT INTO app_user (organization_id, email, full_name, password_hash, role_code)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (org["id"], email, full_name, hash_password(DEFAULT_PASSWORD), role),
            )
            created += 1
    print(f"organization ready: {ORG['name']}")
    print(f"users created: {created}")
    if created:
        print(f"demo password for all users: {DEFAULT_PASSWORD}")


if __name__ == "__main__":
    run()
