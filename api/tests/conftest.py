import secrets

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.config import settings
from app.main import app
from app.security import hash_password

TEST_PASSWORD = "Test@12345"


def owner_conn():
    return psycopg.connect(settings.database_url, row_factory=dict_row)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def org():
    """Two isolated test organizations, each with an admissions officer and a system admin."""
    suffix = secrets.token_hex(4)
    data: dict = {}
    with owner_conn() as conn:
        for key in ("a", "b"):
            row = conn.execute(
                "INSERT INTO organization (name, slug) VALUES (%s, %s) RETURNING id",
                (f"Test Institute {key.upper()} {suffix}", f"test-{key}-{suffix}"),
            ).fetchone()
            org_id = row["id"]
            users = {}
            for role in (
                "admissions_officer", "registrar", "accounts_officer", "finance_head",
                "head_of_department", "teacher", "system_administrator", "timetable_coordinator",
                "guardian", "student",
            ):
                email = f"{role}.{key}.{suffix}@test.local"
                u = conn.execute(
                    """
                    INSERT INTO app_user (organization_id, email, full_name, password_hash, role_code)
                    VALUES (%s, %s, %s, %s, %s) RETURNING id
                    """,
                    (org_id, email, f"Test {role}", hash_password(TEST_PASSWORD), role),
                ).fetchone()
                users[role] = {"id": u["id"], "email": email}
            data[key] = {"id": org_id, "users": users}

    yield data

    ids = [data["a"]["id"], data["b"]["id"]]
    with owner_conn() as conn:
        conn.execute("DELETE FROM ai_call WHERE organization_id = ANY(%s)", (ids,))
        for table in (
            "email_catcher",
            "conversation_message",
            "conversation",
            "guardian_task",
            "notice_delivery",
            "notice",
            "notice_template",
            "guardian_consent",
            "guardian_link",
            "guardian",
            "notice_topic",
            "timetable_job",
            "meeting_slot",
            "meeting",
            "timetable_version",
            "course_requirement",
            "time_slot",
            "load_exception",
            "teaching_assignment",
            "teacher_qualification",
            "academic_term",
            "finance_idempotency",
            "reversal",
            "finance_approval",
            "payment_allocation",
            "receipt",
            "payment",
            "bank_statement",
            "bank_account",
            "outbox_event",
            "fee_plan_instalment",
            "fee_plan",
            "student",
            "seat_hold",
            "offer",
            "application_document",
            "application",
            "enquiry",
            "eligibility_rule",
        ):
            conn.execute(f"DELETE FROM {table} WHERE organization_id = ANY(%s)", (ids,))
        for table in ("fee_structure", "course", "teacher", "room", "section", "intake", "programme"):
            conn.execute(f"DELETE FROM {table} WHERE organization_id = ANY(%s)", (ids,))
        conn.execute("ALTER TABLE audit_event DISABLE TRIGGER audit_event_no_change")
        conn.execute("DELETE FROM audit_event WHERE organization_id = ANY(%s)", (ids,))
        conn.execute("ALTER TABLE audit_event ENABLE TRIGGER audit_event_no_change")
        conn.execute("DELETE FROM auth_session WHERE organization_id = ANY(%s)", (ids,))
        conn.execute("DELETE FROM app_user WHERE organization_id = ANY(%s)", (ids,))
        conn.execute("DELETE FROM organization WHERE id = ANY(%s)", (ids,))
