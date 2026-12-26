"""Checkpoint 1 tests: auth, permissions, RLS, audit, errors, paging, version."""

import psycopg
import pytest
from starlette.requests import Request

from app.db import app_connection
from app.errors import AppError
from app.paging import decode_cursor, encode_cursor, page_params
from app.permissions import ROLES, has_permission, permissions_for
from app.versioning import check_version, parse_if_match

from .conftest import TEST_PASSWORD


def _request(query: str = "", headers: dict | None = None) -> Request:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "query_string": query.encode(),
            "headers": raw_headers,
        }
    )


def _login(client, email: str, password: str = TEST_PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


# ---------- auth ----------


def test_login_me_logout(client, org):
    email = org["a"]["users"]["admissions_officer"]["email"]
    r = _login(client, email)
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["email"] == email
    assert body["user"]["role"] == "admissions_officer"
    assert body["organization"]["name"].startswith("Test Institute A")
    assert "admissions.read" in body["permissions"]

    cookie = r.headers.get("set-cookie", "")
    assert "ci_session=" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie.lower() or "samesite=lax" in cookie.lower()

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == email

    out = client.post("/api/v1/auth/logout")
    assert out.status_code == 204
    after = client.get("/api/v1/auth/me")
    assert after.status_code == 401
    assert after.json()["error"]["code"] == "UNAUTHENTICATED"


def test_email_is_case_insensitive(client, org):
    email = org["a"]["users"]["admissions_officer"]["email"]
    r = _login(client, email.upper())
    assert r.status_code == 200


def test_wrong_password_error_shape(client, org):
    email = org["a"]["users"]["admissions_officer"]["email"]
    r = _login(client, email, "wrong-password")
    assert r.status_code == 401
    error = r.json()["error"]
    assert error["code"] == "INVALID_CREDENTIALS"
    assert error["message"]
    assert error["fields"] == {}
    assert error["request_id"]
    assert r.headers["x-request-id"] == error["request_id"]


def test_unknown_email_gives_same_error(client):
    r = _login(client, "nobody@test.local", "whatever")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_lock_after_five_failures(client, org):
    email = org["a"]["users"]["system_administrator"]["email"]
    codes = []
    statuses = []
    for _ in range(5):
        r = _login(client, email, "wrong-password")
        statuses.append(r.status_code)
        codes.append(r.json()["error"]["code"])
    assert statuses == [401, 401, 401, 401, 429]
    assert codes[-1] == "ACCOUNT_LOCKED"

    locked = _login(client, email, TEST_PASSWORD)
    assert locked.status_code == 429
    error = locked.json()["error"]
    assert error["code"] == "ACCOUNT_LOCKED"
    assert int(locked.headers["retry-after"]) > 0


def test_login_is_audited(client, org):
    email = org["a"]["users"]["admissions_officer"]["email"]
    assert _login(client, email).status_code == 200
    with app_connection(org["a"]["id"]) as conn:
        row = conn.execute(
            "SELECT action, actor_role, actor_user_id, summary FROM audit_event WHERE action = 'auth.login'"
        ).fetchone()
    assert row is not None
    assert row["actor_user_id"] == org["a"]["users"]["admissions_officer"]["id"]
    assert row["actor_role"] == "admissions_officer"


def test_me_needs_cookie(client):
    r = client.get("/api/v1/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHENTICATED"


# ---------- roles and permissions ----------


def test_all_13_roles_exist():
    assert len(ROLES) == 13
    assert "applicant" in ROLES


def test_section_4_restrictions():
    # Accounts Officer cannot open student documents.
    assert not has_permission("accounts_officer", "document.read")
    # Finance Head cannot import bank statements.
    assert not has_permission("finance_head", "finance.import")
    # Registrar cannot enter payments.
    assert not has_permission("registrar", "finance.import")
    assert not has_permission("registrar", "finance.allocate")
    # Campus Administrator and System Administrator cannot see payments or documents.
    assert not has_permission("campus_administrator", "finance.read")
    assert not has_permission("system_administrator", "finance.read")
    assert not has_permission("system_administrator", "document.read")
    # Payments are only for the finance roles.
    assert has_permission("accounts_officer", "finance.import")
    assert has_permission("finance_head", "finance.approve_refund")


def test_unknown_role_or_permission_is_denied():
    assert permissions_for("ghost") == []
    assert not has_permission("ghost", "admin.users")
    assert not has_permission("system_administrator", "ghost.permission")


def test_roles_endpoint_requires_admin_permission(client, org):
    officer = org["a"]["users"]["admissions_officer"]["email"]
    admin = org["a"]["users"]["system_administrator"]["email"]

    assert _login(client, officer).status_code == 200
    forbidden = client.get("/api/v1/roles")
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "FORBIDDEN"

    client.post("/api/v1/auth/logout")
    assert _login(client, admin).status_code == 200
    ok = client.get("/api/v1/roles")
    assert ok.status_code == 200
    assert len(ok.json()["roles"]) == 13


# ---------- tenant isolation (RLS) ----------


def test_rls_shows_only_own_organization(org):
    with app_connection(org["a"]["id"]) as conn:
        rows = conn.execute("SELECT organization_id FROM app_user").fetchall()
    assert rows
    assert all(r["organization_id"] == org["a"]["id"] for r in rows)

    with app_connection(org["b"]["id"]) as conn:
        other = conn.execute("SELECT organization_id FROM app_user").fetchall()
    assert other
    assert all(r["organization_id"] == org["b"]["id"] for r in other)


def test_rls_blocks_cross_tenant_insert(org):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with app_connection(org["a"]["id"]) as conn:
            conn.execute(
                """
                INSERT INTO app_user (organization_id, email, full_name, password_hash, role_code)
                VALUES (%s, %s, 'Cross Tenant', 'x', 'teacher')
                """,
                (org["b"]["id"], "cross@test.local"),
            )


def test_without_org_context_no_rows(org):
    with app_connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM app_user").fetchone()["n"] == 0
        assert conn.execute("SELECT count(*) AS n FROM organization").fetchone()["n"] == 0


# ---------- audit insert-only ----------


def test_audit_is_insert_only(org):
    with app_connection(org["a"]["id"]) as conn:
        row = conn.execute(
            "INSERT INTO audit_event (organization_id, action, entity_type) VALUES (%s, 'test', 'test') RETURNING id",
            (org["a"]["id"],),
        ).fetchone()

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with app_connection(org["a"]["id"]) as conn:
            conn.execute("UPDATE audit_event SET summary = 'changed' WHERE id = %s", (row["id"],))

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with app_connection(org["a"]["id"]) as conn:
            conn.execute("DELETE FROM audit_event WHERE id = %s", (row["id"],))


def test_app_role_has_no_delete_on_users(org):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with app_connection(org["a"]["id"]) as conn:
            conn.execute("DELETE FROM app_user WHERE id = %s", (org["a"]["users"]["admissions_officer"]["id"],))


# ---------- error shape ----------


def test_unknown_route_uses_error_shape(client):
    r = client.get("/api/v1/does-not-exist")
    assert r.status_code == 404
    error = r.json()["error"]
    assert error["code"] == "NOT_FOUND"
    assert error["message"]
    assert error["request_id"]


def test_validation_error_lists_fields(client):
    r = client.post("/api/v1/auth/login", json={"email": "", "password": ""})
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert "email" in error["fields"]
    assert "password" in error["fields"]


def test_request_id_is_echoed(client):
    r = client.get("/api/v1/health", headers={"X-Request-Id": "test-123"})
    assert r.headers["x-request-id"] == "test-123"


# ---------- paging and version ----------


def test_cursor_round_trip():
    cursor = encode_cursor("2026-12-10T10:00:00+00:00", "123e4567-e89b-12d3-a456-426614174000")
    key, row_id = decode_cursor(cursor)
    assert key == "2026-12-10T10:00:00+00:00"
    assert row_id == "123e4567-e89b-12d3-a456-426614174000"


def test_page_defaults_and_limits():
    size, cursor = page_params(_request())
    assert (size, cursor) == (25, None)
    size, _ = page_params(_request("page_size=100"))
    assert size == 100

    with pytest.raises(AppError) as bad_size:
        page_params(_request("page_size=101"))
    assert bad_size.value.status_code == 400

    with pytest.raises(AppError) as unknown:
        page_params(_request("stage=paid"))
    assert unknown.value.code == "UNKNOWN_FILTER"


def test_bad_cursor_is_400():
    with pytest.raises(AppError) as exc:
        decode_cursor("not-a-cursor")
    assert exc.value.code == "INVALID_CURSOR"


def test_if_match_and_stale_version():
    assert parse_if_match(_request(headers={"If-Match": '"3"'})) == 3
    assert parse_if_match(_request()) is None

    check_version(3, 3)
    check_version(None, 9)
    with pytest.raises(AppError) as stale:
        check_version(2, 3)
    assert stale.value.status_code == 409
    assert stale.value.code == "STALE_VERSION"

    with pytest.raises(AppError) as bad:
        parse_if_match(_request(headers={"If-Match": "abc"}))
    assert bad.value.status_code == 400
