"""Checkpoint 2 tests: user admin (invite, role, end date), masters, CSV import, audit history."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.permissions import has_permission

from .conftest import TEST_PASSWORD, owner_conn

FEE_INSTALMENTS = [
    {"label": "First instalment", "amount_paise": 2860000, "due_after_days": 0},
    {"label": "Second instalment", "amount_paise": 1430000, "due_after_days": 90},
    {"label": "Third instalment", "amount_paise": 1430000, "due_after_days": 180},
]


def _login(client, email: str, password: str = TEST_PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def _logout(client):
    client.post("/api/v1/auth/logout")


def _admin(client, org, key="a"):
    r = _login(client, org[key]["users"]["system_administrator"]["email"])
    assert r.status_code == 200, r.text


def _make_programme(client, code="BCA", name="Bachelor of Computer Applications", **extra):
    body = {"code": code, "name": name, **extra}
    r = client.post("/api/v1/masters/programmes", json=body)
    assert r.status_code == 201, r.text
    return r.json()["item"]


def _make_intake(client, programme_id, name="2026-27 Odd Semester"):
    r = client.post(
        "/api/v1/masters/intakes",
        json={
            "programme_id": programme_id,
            "name": name,
            "academic_year": "2026-27",
            "starts_on": "2026-07-01",
            "ends_on": "2026-12-20",
            "capacity": 60,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["item"]


# ---------- users admin ----------


def test_admin_invites_user_who_sets_password_and_signs_in(client, org):
    _admin(client, org)
    invite = client.post(
        "/api/v1/users",
        json={
            "full_name": "New Teacher",
            "email": "new.teacher@test.local",
            "role": "teacher",
            "end_date": "2027-03-31",
        },
    )
    assert invite.status_code == 201, invite.text
    body = invite.json()
    assert body["item"]["invite_pending"] is True
    assert body["item"]["role"] == "teacher"
    assert body["item"]["end_date"] == "2027-03-31"
    token = body["invite"]["token"]

    # The invited user cannot sign in before accepting.
    _logout(client)
    assert _login(client, "new.teacher@test.local", "AnyPassword@123").status_code == 401

    # Short password is refused.
    short = client.post("/api/v1/auth/accept-invite", json={"token": token, "password": "short"})
    assert short.status_code == 422
    assert short.json()["error"]["code"] == "VALIDATION_ERROR"

    ok = client.post(
        "/api/v1/auth/accept-invite", json={"token": token, "password": "MyPassword@123"}
    )
    assert ok.status_code == 200, ok.text

    # The token works only once.
    again = client.post(
        "/api/v1/auth/accept-invite", json={"token": token, "password": "OtherPassword@123"}
    )
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "INVALID_INVITE"

    assert _login(client, "new.teacher@test.local", "MyPassword@123").status_code == 200
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["role"] == "teacher"
    assert me["permissions"] == ["timetable.read_own", "workload.read_own"]


def test_invite_checks_email_role_and_dates(client, org):
    _admin(client, org)
    duplicate = client.post(
        "/api/v1/users",
        json={
            "full_name": "Copy Of Admin",
            "email": org["a"]["users"]["system_administrator"]["email"],
            "role": "teacher",
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "EMAIL_EXISTS"

    applicant = client.post(
        "/api/v1/users",
        json={"full_name": "Public Person", "email": "public@test.local", "role": "applicant"},
    )
    assert applicant.status_code == 422
    assert "role" in applicant.json()["error"]["fields"]

    bad_dates = client.post(
        "/api/v1/users",
        json={
            "full_name": "Date Person",
            "email": "date.person@test.local",
            "role": "teacher",
            "start_date": "2027-01-01",
            "end_date": "2026-01-01",
        },
    )
    assert bad_dates.status_code == 422
    assert "end_date" in bad_dates.json()["error"]["fields"]


def test_expired_invite_is_refused(client, org):
    _admin(client, org)
    invite = client.post(
        "/api/v1/users",
        json={"full_name": "Late Person", "email": "late@test.local", "role": "campus_administrator"},
    )
    token = invite.json()["invite"]["token"]
    user_id = invite.json()["item"]["id"]
    with owner_conn() as conn:
        conn.execute(
            "UPDATE app_user SET invite_expires_at = %s WHERE id = %s",
            (datetime.now(timezone.utc) - timedelta(days=1), user_id),
        )
    _logout(client)
    r = client.post("/api/v1/auth/accept-invite", json={"token": token, "password": "MyPassword@123"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "INVALID_INVITE"


def test_only_admin_manages_users(client, org):
    _login(client, org["a"]["users"]["admissions_officer"]["email"])
    assert client.get("/api/v1/users").status_code == 403
    assert (
        client.post(
            "/api/v1/users",
            json={"full_name": "No Right", "email": "noright@test.local", "role": "teacher"},
        ).status_code
        == 403
    )


def test_admin_cannot_change_own_role_or_deactivate_self(client, org):
    _admin(client, org)
    admin_id = org["a"]["users"]["system_administrator"]["id"]
    role = client.patch(f"/api/v1/users/{admin_id}", json={"role": "registrar"})
    assert role.status_code == 422
    assert "role" in role.json()["error"]["fields"]
    assert "own role" in role.json()["error"]["fields"]["role"]

    off = client.patch(f"/api/v1/users/{admin_id}", json={"is_active": False})
    assert off.status_code == 422
    assert "is_active" in off.json()["error"]["fields"]


def test_admin_changes_role_and_end_date_and_session_is_revoked(client, org):
    _admin(client, org)
    invite = client.post(
        "/api/v1/users",
        json={
            "full_name": "Switch Role",
            "email": "switch@test.local",
            "role": "admissions_officer",
        },
    )
    token = invite.json()["invite"]["token"]
    target_id = invite.json()["item"]["id"]
    _logout(client)
    assert (
        client.post("/api/v1/auth/accept-invite", json={"token": token, "password": "MyPassword@123"}).status_code
        == 200
    )

    with TestClient(app) as victim:
        assert _login(victim, "switch@test.local", "MyPassword@123").status_code == 200
        assert victim.get("/api/v1/auth/me").status_code == 200

        _admin(client, org)
        # The invite is version 1; accepting it sets the password and moves it to version 2.
        change = client.patch(
            f"/api/v1/users/{target_id}",
            headers={"If-Match": '"2"'},
            json={"role": "registrar", "end_date": "2027-06-30"},
        )
        assert change.status_code == 200, change.text
        item = change.json()["item"]
        assert item["role"] == "registrar"
        assert item["end_date"] == "2027-06-30"
        assert item["version"] == 3

        # Old session of the changed user is ended.
        assert victim.get("/api/v1/auth/me").status_code == 401

    stale = client.patch(
        f"/api/v1/users/{target_id}",
        headers={"If-Match": '"2"'},
        json={"end_date": "2027-07-31"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_VERSION"

    audit = client.get("/api/v1/audit", params={"action": "users.updated"})
    assert audit.status_code == 200
    assert audit.json()["items"]
    assert audit.json()["items"][0]["summary"].startswith("Changed user switch@test.local")


def test_users_list_filters_and_paging(client, org):
    _admin(client, org)
    client.post(
        "/api/v1/users",
        json={"full_name": "Invited One", "email": "invited.one@test.local", "role": "teacher"},
    )
    invited = client.get("/api/v1/users", params={"status": "invited"})
    assert invited.status_code == 200
    emails = [i["email"] for i in invited.json()["items"]]
    assert emails == ["invited.one@test.local"]

    page = client.get("/api/v1/users", params={"page_size": 2})
    assert page.status_code == 200
    body = page.json()
    assert len(body["items"]) == 2
    assert body["next_cursor"]
    rest = client.get("/api/v1/users", params={"page_size": 2, "cursor": body["next_cursor"]})
    assert rest.status_code == 200
    assert len(rest.json()["items"]) >= 1

    bad = client.get("/api/v1/users", params={"status": "sleeping"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_FILTER"


# ---------- masters ----------


def test_masters_crud_flow(client, org):
    _admin(client, org)
    programme = _make_programme(client)
    assert programme["code"] == "BCA"
    assert programme["version"] == 1
    assert programme["is_active"] is True

    intake = _make_intake(client, programme["id"])
    assert intake["capacity"] == 60

    section = client.post(
        "/api/v1/masters/sections",
        json={"intake_id": intake["id"], "name": "A", "capacity": 30},
    )
    assert section.status_code == 201, section.text

    room = client.post(
        "/api/v1/masters/rooms",
        json={"code": "r-101", "name": "Classroom 101", "capacity": 40, "kind": "classroom"},
    )
    assert room.status_code == 201, room.text
    assert room.json()["item"]["code"] == "R-101"

    teacher = client.post(
        "/api/v1/masters/teachers",
        json={
            "employee_code": "t001",
            "full_name": "Dr. Neha Kulkarni",
            "email": "neha.kulkarni@test.local",
            "weekly_limit_hours": 18,
        },
    )
    assert teacher.status_code == 201, teacher.text
    assert teacher.json()["item"]["employee_code"] == "T001"

    course = client.post(
        "/api/v1/masters/courses",
        json={
            "programme_id": programme["id"],
            "code": "BCA-101",
            "name": "Programming in C",
            "semester": 1,
            "weekly_hours": 4,
        },
    )
    assert course.status_code == 201, course.text

    fee = client.post(
        "/api/v1/masters/fee-structures",
        json={
            "programme_id": programme["id"],
            "intake_id": intake["id"],
            "name": "BCA Fee Structure 2026-27",
            "instalments": FEE_INSTALMENTS,
        },
    )
    assert fee.status_code == 201, fee.text
    fee_item = fee.json()["item"]
    assert fee_item["total_paise"] == 5720000
    assert fee_item["currency"] == "INR"
    assert [i["sequence"] for i in fee_item["instalments"]] == [1, 2, 3]

    for kind in ("programmes", "intakes", "sections", "rooms", "teachers", "courses", "fee-structures"):
        listed = client.get(f"/api/v1/masters/{kind}")
        assert listed.status_code == 200, kind
        assert len(listed.json()["items"]) == 1, kind
        item_id = listed.json()["items"][0]["id"]
        one = client.get(f"/api/v1/masters/{kind}/{item_id}")
        assert one.status_code == 200
        assert one.json()["item"]["id"] == item_id

    # Change with the right version.
    updated = client.patch(
        f"/api/v1/masters/programmes/{programme['id']}",
        headers={"If-Match": '"1"'},
        json={"name": "Bachelor of Computer Applications (Honours)"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["item"]["version"] == 2

    # Same change with an old version is refused.
    stale = client.patch(
        f"/api/v1/masters/programmes/{programme['id']}",
        headers={"If-Match": '"1"'},
        json={"name": "Outdated name"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_VERSION"

    # Duplicate code is refused.
    duplicate = client.post(
        "/api/v1/masters/programmes", json={"code": "bca", "name": "Duplicate Programme"}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "DUPLICATE"

    # Unknown list is 404; no delete route exists.
    assert client.get("/api/v1/masters/aliens").status_code == 404
    assert client.delete(f"/api/v1/masters/programmes/{programme['id']}").status_code == 405


def test_master_validation_and_filters(client, org):
    _admin(client, org)
    programme = _make_programme(client)
    other = _make_programme(client, code="BBA", name="Bachelor of Business Administration")
    intake = _make_intake(client, programme["id"], name="2026-27 Odd Semester")

    bad = client.post("/api/v1/masters/programmes", json={"code": "X", "name": ""})
    assert bad.status_code == 422
    fields = bad.json()["error"]["fields"]
    assert "code" in fields and "name" in fields

    no_ref = client.post(
        "/api/v1/masters/courses",
        json={
            "programme_id": "00000000-0000-0000-0000-000000000000",
            "code": "BCA-999",
            "name": "Ghost course",
            "semester": 1,
        },
    )
    assert no_ref.status_code == 422
    assert no_ref.json()["error"]["fields"]["programme_id"] == "Programme not found."

    bad_dates = client.post(
        "/api/v1/masters/intakes",
        json={
            "programme_id": other["id"],
            "name": "Bad dates",
            "academic_year": "2026-27",
            "starts_on": "2026-08-01",
            "ends_on": "2026-07-01",
            "capacity": 10,
        },
    )
    assert bad_dates.status_code == 422
    assert "ends_on" in bad_dates.json()["error"]["fields"]

    # Intake must belong to the fee structure's programme.
    mismatch = client.post(
        "/api/v1/masters/fee-structures",
        json={
            "programme_id": other["id"],
            "intake_id": intake["id"],
            "name": "Wrong programme",
            "instalments": FEE_INSTALMENTS,
        },
    )
    assert mismatch.status_code == 422
    assert "intake_id" in mismatch.json()["error"]["fields"]

    for broken in ([], [{"label": "", "amount_paise": 100, "due_after_days": 0}],
                   [{"label": "One", "amount_paise": 100, "due_after_days": -1}]):
        r = client.post(
            "/api/v1/masters/fee-structures",
            json={
                "programme_id": programme["id"],
                "name": "Broken",
                "instalments": broken,
            },
        )
        assert r.status_code == 422, broken

    # Filters.
    by_programme = client.get("/api/v1/masters/intakes", params={"programme_id": programme["id"]})
    assert by_programme.status_code == 200
    assert len(by_programme.json()["items"]) == 1
    search = client.get("/api/v1/masters/programmes", params={"q": "business"})
    assert [i["code"] for i in search.json()["items"]] == ["BBA"]
    bad_filter = client.get("/api/v1/masters/programmes", params={"colour": "red"})
    assert bad_filter.status_code == 400
    assert bad_filter.json()["error"]["code"] == "UNKNOWN_FILTER"


def test_master_list_paging(client, org):
    _admin(client, org)
    for code in ("AAA", "BBB", "CCC"):
        _make_programme(client, code=code, name=f"Programme {code}")
    first = client.get("/api/v1/masters/programmes", params={"page_size": 2})
    body = first.json()
    assert [i["code"] for i in body["items"]] == ["AAA", "BBB"]
    assert body["next_cursor"]
    second = client.get(
        "/api/v1/masters/programmes",
        params={"page_size": 2, "cursor": body["next_cursor"]},
    )
    assert [i["code"] for i in second.json()["items"]] == ["CCC"]
    assert second.json()["next_cursor"] is None


def test_masters_need_rights_and_tenant_isolation(client, org):
    _admin(client, org, "a")
    programme = _make_programme(client)
    _logout(client)

    # Admissions officer can read masters, but cannot change them.
    _login(client, org["a"]["users"]["admissions_officer"]["email"])
    assert client.get("/api/v1/masters/programmes").status_code == 200
    denied = client.post("/api/v1/masters/programmes", json={"code": "BBA", "name": "Business"})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "FORBIDDEN"
    _logout(client)

    # Another organization cannot see or change this programme.
    _admin(client, org, "b")
    listed = client.get("/api/v1/masters/programmes")
    assert listed.status_code == 200
    assert listed.json()["items"] == []
    hidden = client.get(f"/api/v1/masters/programmes/{programme['id']}")
    assert hidden.status_code == 404
    change = client.patch(
        f"/api/v1/masters/programmes/{programme['id']}",
        json={"name": "Stolen"},
    )
    assert change.status_code == 404


# ---------- CSV import ----------


def test_csv_import_refuses_whole_file_on_error(client, org):
    _admin(client, org)
    bad_csv = (
        "code,name,level,duration_years\n"
        "BCA,Bachelor of Computer Applications,Undergraduate,3\n"
        "BBA,,Undergraduate,3\n"
    )
    r = client.post(
        "/api/v1/masters/programmes/import",
        content=bad_csv,
        headers={"Content-Type": "text/csv"},
    )
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] == "IMPORT_FAILED"
    assert "Nothing was imported" in error["message"]
    assert any(key.startswith("row 3") for key in error["fields"])
    assert client.get("/api/v1/masters/programmes").json()["items"] == []

    good_csv = (
        "code,name,level,duration_years\n"
        "BCA,Bachelor of Computer Applications,Undergraduate,3\n"
        "BBA,Bachelor of Business Administration,Undergraduate,3\n"
        "MCA,Master of Computer Applications,Postgraduate,2\n"
    )
    ok = client.post(
        "/api/v1/masters/programmes/import",
        content=good_csv,
        headers={"Content-Type": "text/csv"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["imported"] == 3

    # Running the same file again is refused, and nothing is added.
    again = client.post(
        "/api/v1/masters/programmes/import",
        content=good_csv,
        headers={"Content-Type": "text/csv"},
    )
    assert again.status_code == 422
    assert again.json()["error"]["code"] == "IMPORT_FAILED"
    assert len(client.get("/api/v1/masters/programmes").json()["items"]) == 3

    unknown = client.post(
        "/api/v1/masters/programmes/import",
        content="code,name,planet\nBCA,Some Name,Mars\n",
        headers={"Content-Type": "text/csv"},
    )
    assert unknown.status_code == 422
    assert "planet" in unknown.json()["error"]["fields"]


def test_csv_import_for_related_masters_and_fee_structure(client, org):
    _admin(client, org)
    _make_programme(client)

    intakes_csv = (
        "programme_code,name,academic_year,starts_on,ends_on,capacity,is_active\n"
        "BCA,2026-27 Odd Semester,2026-27,2026-07-01,2026-12-20,60,true\n"
    )
    r = client.post(
        "/api/v1/masters/intakes/import", content=intakes_csv, headers={"Content-Type": "text/csv"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1

    sections_csv = "programme_code,intake_name,name,capacity,is_active\nBCA,2026-27 Odd Semester,A,30,true\nBCA,2026-27 Odd Semester,B,30,true\n"
    r = client.post(
        "/api/v1/masters/sections/import", content=sections_csv, headers={"Content-Type": "text/csv"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 2

    rooms_csv = "code,name,capacity,kind,is_active\nLAB-1,Computer Lab 1,30,lab,true\n"
    r = client.post(
        "/api/v1/masters/rooms/import", content=rooms_csv, headers={"Content-Type": "text/csv"}
    )
    assert r.status_code == 200, r.text

    teachers_csv = (
        "employee_code,full_name,email,department,weekly_limit_hours,is_active\n"
        "T001,Dr. Neha Kulkarni,neha.kulkarni@test.local,Computer Applications,18,true\n"
    )
    r = client.post(
        "/api/v1/masters/teachers/import", content=teachers_csv, headers={"Content-Type": "text/csv"}
    )
    assert r.status_code == 200, r.text

    courses_csv = (
        "programme_code,code,name,semester,weekly_hours,is_active\n"
        "BCA,BCA-101,Programming in C,1,4,true\n"
        "BCA,BCA-102,Mathematics for Computing,1,3,true\n"
    )
    r = client.post(
        "/api/v1/masters/courses/import", content=courses_csv, headers={"Content-Type": "text/csv"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 2

    fee_csv = (
        "programme_code,name,intake_name,instalment_no,label,amount_rupees,due_after_days,is_active\n"
        "BCA,BCA Fee Structure 2026-27,2026-27 Odd Semester,1,First instalment,28600,0,true\n"
        "BCA,BCA Fee Structure 2026-27,2026-27 Odd Semester,2,Second instalment,14300,90,true\n"
        "BCA,BCA Fee Structure 2026-27,2026-27 Odd Semester,3,Third instalment,14300,180,true\n"
    )
    r = client.post(
        "/api/v1/masters/fee-structures/import", content=fee_csv, headers={"Content-Type": "text/csv"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1
    fees = client.get("/api/v1/masters/fee-structures").json()["items"]
    assert len(fees) == 1
    assert fees[0]["total_paise"] == 5720000
    assert len(fees[0]["instalments"]) == 3


# ---------- audit history (CI-S8) ----------


def test_audit_history_lists_who_did_what_and_needs_permission(client, org):
    _admin(client, org)
    _make_programme(client)
    client.post(
        "/api/v1/users",
        json={"full_name": "Audit Target", "email": "audit.target@test.local", "role": "teacher"},
    )

    history = client.get("/api/v1/audit")
    assert history.status_code == 200
    items = history.json()["items"]
    actions = [i["action"] for i in items]
    assert "auth.login" in actions
    assert "masters.programme.created" in actions
    assert "users.invited" in actions
    row = next(i for i in items if i["action"] == "masters.programme.created")
    assert row["actor_name"] == "Test system_administrator"
    assert row["actor_role"] == "system_administrator"
    assert row["summary"] == "Added programme BCA"
    assert row["created_at"]
    assert row["request_id"]

    filtered = client.get("/api/v1/audit", params={"action": "users.invited"})
    assert [i["summary"] for i in filtered.json()["items"]] == [
        "Invited audit.target@test.local as Teacher"
    ]

    paged = client.get("/api/v1/audit", params={"page_size": 2})
    assert len(paged.json()["items"]) == 2
    assert paged.json()["next_cursor"]
    nxt = client.get("/api/v1/audit", params={"page_size": 2, "cursor": paged.json()["next_cursor"]})
    assert nxt.status_code == 200

    _logout(client)
    _login(client, org["a"]["users"]["admissions_officer"]["email"])
    denied = client.get("/api/v1/audit")
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "FORBIDDEN"


def test_admin_has_no_document_or_payment_permission(client, org):
    _admin(client, org)
    me = client.get("/api/v1/auth/me").json()
    assert "document.read" not in me["permissions"]
    assert "finance.read" not in me["permissions"]
    assert "masters.write" in me["permissions"]
    assert not has_permission("system_administrator", "document.read")
    assert not has_permission("system_administrator", "finance.read")
