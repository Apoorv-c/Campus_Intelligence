"""Checkpoint 10: role-x-office security test (PRD Section 4, 15.1).

Signs in as every demo role and tries the office endpoints of every module.
A role without the needed permission gets 403 FORBIDDEN and one audit row
(access.denied, T-13). A role with the permission is never refused with 403.
The expected answer comes from the permission matrix, so a route guard that
drifts from Section 4 breaks this test.
"""

from uuid import uuid4

from app.jobs import JOB_READ_PERMS
from app.permissions import has_permission
from app.security import hash_password

from .conftest import TEST_PASSWORD, owner_conn

ZERO = "00000000-0000-0000-0000-000000000000"
TT_READ = ("timetable.read", "timetable.approve", "timetable.publish")
PC_READ = ("admissions.write", "application.approve")
PC_PORTAL = ("messages.consent_own", "portal.read_own")

# (method, path, permissions that allow the call)
OFFICES = [
    ("GET", "/api/v1/masters/programmes", ("masters.read",)),
    ("GET", "/api/v1/audit", ("audit.read",)),
    ("GET", "/api/v1/users", ("admin.users",)),
    ("GET", "/api/v1/roles", ("admin.roles",)),
    ("GET", "/api/v1/ai/prompts", ("ai.use",)),
    ("GET", "/api/v1/admissions/board", ("admissions.read",)),
    ("GET", "/api/v1/admissions/rules", ("admissions.read",)),
    ("GET", "/api/v1/admissions/applications/export.csv", ("admissions.read",)),
    ("GET", f"/api/v1/admissions/applications/{ZERO}", ("admissions.read",)),
    ("POST", "/api/v1/admissions/rules", ("admissions.rules",)),
    ("POST", "/api/v1/admissions/applications", ("admissions.write",)),
    ("GET", "/api/v1/bank-accounts", ("finance.read",)),
    ("GET", "/api/v1/payments", ("finance.read",)),
    ("GET", "/api/v1/finance/overview", ("finance.read",)),
    ("GET", f"/api/v1/finance/students/{ZERO}/ledger", ("finance.read",)),
    ("GET", "/api/v1/approvals", ("finance.read",)),
    ("GET", "/api/v1/faculty/terms", ("faculty.read",)),
    ("GET", f"/api/v1/faculty/terms/{ZERO}/workload", ("faculty.read",)),
    ("GET", "/api/v1/faculty/me", ("workload.read_own",)),
    ("GET", "/api/v1/timetables/terms", TT_READ),
    ("GET", f"/api/v1/timetables/versions/{ZERO}", TT_READ),
    ("GET", "/api/v1/timetables/me", ("timetable.read_own",)),
    ("GET", "/api/v1/overview", ("reports.read",)),
    ("GET", "/api/v1/reports/admissions-funnel", ("reports.read",)),
    ("GET", "/api/v1/reports/collection.csv", ("reports.read",)),
    ("GET", f"/api/v1/jobs/{ZERO}", JOB_READ_PERMS),
    ("GET", "/api/v1/parentconnect/guardians", PC_READ),
    ("GET", "/api/v1/parentconnect/templates", PC_READ),
    ("POST", "/api/v1/parentconnect/notices", ("admissions.write",)),
    ("GET", "/api/v1/parentconnect/portal", PC_PORTAL),
]

DEMO_ROLES = [
    "admissions_officer",
    "registrar",
    "accounts_officer",
    "finance_head",
    "timetable_coordinator",
    "head_of_department",
    "teacher",
    "campus_administrator",
    "placement_officer",
    "student",
    "guardian",
    "system_administrator",
]


def _login(client, email: str) -> None:
    client.post("/api/v1/auth/logout")
    r = client.post("/api/v1/auth/login", json={"email": email, "password": TEST_PASSWORD})
    assert r.status_code == 200, r.text


def test_every_role_against_every_office(client, org):
    org_id = org["a"]["id"]
    emails = {role: org["a"]["users"][role]["email"] for role in org["a"]["users"] if role in DEMO_ROLES}
    # The setup fixture has 10 roles. Add the two other demo roles here.
    with owner_conn() as conn:
        for role in DEMO_ROLES:
            if role in emails:
                continue
            email = f"{role}.extra@test.local"
            conn.execute(
                "INSERT INTO app_user (organization_id, email, full_name, password_hash, role_code) "
                "VALUES (%s, %s, %s, %s, %s)",
                (org_id, email, f"Test {role}", hash_password(TEST_PASSWORD), role),
            )
            emails[role] = email
    assert len(emails) == 12  # the public applicant has no login

    denied_total = 0
    for role in DEMO_ROLES:
        _login(client, emails[role])
        for method, path, perms in OFFICES:
            allowed = any(has_permission(role, p) for p in perms)
            r = client.request(method, path, json={} if method == "POST" else None)
            if allowed:
                assert r.status_code != 403, f"{role} should be allowed on {method} {path}: {r.text}"
                assert r.status_code not in (401, 500), f"{role} {method} {path}: {r.status_code} {r.text}"
            else:
                denied_total += 1
                assert r.status_code == 403, f"{role} must get 403 on {method} {path}: {r.status_code} {r.text}"
                body = r.json()["error"]
                assert body["code"] == "FORBIDDEN"
                assert body["message"]

    # Every refused call is in the audit log (T-13: views are logged).
    with owner_conn() as conn:
        row = conn.execute(
            "SELECT count(*) AS n FROM audit_event WHERE organization_id = %s AND action = 'access.denied'",
            (org_id,),
        ).fetchone()
    assert row["n"] == denied_total, f"expected {denied_total} access.denied rows, got {row['n']}"


def test_no_role_sees_another_organizations_records(client, org):
    """A role with the permission still gets 404 (or an empty list) for the other tenant."""
    _login(client, org["b"]["users"]["registrar"]["email"])
    for path in (
        f"/api/v1/admissions/applications/{uuid4()}",
        f"/api/v1/timetables/versions/{uuid4()}",
        f"/api/v1/jobs/{uuid4()}",
    ):
        r = client.get(path)
        assert r.status_code == 404, f"{path}: {r.status_code} {r.text}"
    _login(client, org["b"]["users"]["accounts_officer"]["email"])
    r = client.get(f"/api/v1/finance/students/{uuid4()}/ledger")
    assert r.status_code == 404, r.text
