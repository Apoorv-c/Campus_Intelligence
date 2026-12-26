-- 0002 foundation: organization, roles, users, sessions and audit log.
-- PRD refs: Section 4 (roles), 11.1 (identity), 12.1 (permissions), 12.2 (tenant isolation), 15.1 (audit).

CREATE ROLE campus_app NOSUPERUSER NOLOGIN NOBYPASSRLS;

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;

-- Tenant id for the current transaction. The API sets app.organization_id
-- from the signed-in user before any business query.
CREATE OR REPLACE FUNCTION app_org_id() RETURNS uuid LANGUAGE sql STABLE AS $$
    SELECT NULLIF(current_setting('app.organization_id', true), '')::uuid;
$$;

CREATE TABLE organization (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    slug        citext NOT NULL UNIQUE,
    version     integer NOT NULL DEFAULT 1,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    created_by  uuid,
    updated_by  uuid
);

CREATE TABLE role (
    code        text PRIMARY KEY,
    name        text NOT NULL,
    sort_order  integer NOT NULL DEFAULT 0
);

INSERT INTO role (code, name, sort_order) VALUES
    ('admissions_officer', 'Admissions Officer', 1),
    ('registrar', 'Registrar', 2),
    ('accounts_officer', 'Accounts Officer', 3),
    ('finance_head', 'Finance Head', 4),
    ('timetable_coordinator', 'TimeTable Coordinator', 5),
    ('head_of_department', 'Head of Department', 6),
    ('teacher', 'Teacher', 7),
    ('campus_administrator', 'Campus Administrator', 8),
    ('placement_officer', 'Placement Officer', 9),
    ('student', 'Student', 10),
    ('guardian', 'Guardian', 11),
    ('system_administrator', 'System Administrator', 12),
    ('applicant', 'Public Applicant', 13);

CREATE TABLE app_user (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     uuid NOT NULL REFERENCES organization(id),
    email               citext NOT NULL UNIQUE,
    full_name           text NOT NULL,
    password_hash       text NOT NULL,
    role_code           text NOT NULL REFERENCES role(code),
    is_active           boolean NOT NULL DEFAULT true,
    failed_login_count  integer NOT NULL DEFAULT 0,
    failed_login_at     timestamptz,
    locked_until        timestamptz,
    last_login_at       timestamptz,
    start_date          date,
    end_date            date,
    version             integer NOT NULL DEFAULT 1,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    created_by          uuid,
    updated_by          uuid
);
CREATE INDEX app_user_org_idx ON app_user (organization_id);

CREATE TABLE auth_session (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL,
    user_id          uuid NOT NULL REFERENCES app_user(id),
    token_hash       text NOT NULL UNIQUE,
    expires_at       timestamptz NOT NULL,
    revoked_at       timestamptz,
    ip               text,
    user_agent       text,
    version          integer NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    created_by       uuid,
    updated_by       uuid
);
CREATE INDEX auth_session_user_idx ON auth_session (user_id);

CREATE TABLE audit_event (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL,
    actor_user_id    uuid,
    actor_role       text,
    action           text NOT NULL,
    entity_type      text NOT NULL,
    entity_id        uuid,
    summary          text,
    data             jsonb NOT NULL DEFAULT '{}'::jsonb,
    request_id       text,
    ip               text,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_event_org_time_idx ON audit_event (organization_id, created_at DESC);

-- Audit log is insert-only (PRD 15.1). No row can be changed or removed.
CREATE FUNCTION audit_event_insert_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_event is insert-only' USING ERRCODE = '42501';
END;
$$;
CREATE TRIGGER audit_event_no_change BEFORE UPDATE OR DELETE ON audit_event
    FOR EACH ROW EXECUTE FUNCTION audit_event_insert_only();

CREATE TRIGGER organization_touch BEFORE UPDATE ON organization
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER app_user_touch BEFORE UPDATE ON app_user
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER auth_session_touch BEFORE UPDATE ON auth_session
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Tenant isolation (PRD 12.2): a row is visible only when its
-- organization_id matches the id set for the current transaction.
ALTER TABLE organization ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_tenant ON organization
    USING (id = app_org_id()) WITH CHECK (id = app_org_id());

ALTER TABLE app_user ENABLE ROW LEVEL SECURITY;
CREATE POLICY app_user_tenant ON app_user
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE auth_session ENABLE ROW LEVEL SECURITY;
CREATE POLICY auth_session_tenant ON auth_session
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE audit_event ENABLE ROW LEVEL SECURITY;
CREATE POLICY audit_event_tenant ON audit_event
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

-- Login must find a user before the organization is known.
-- These two functions are the only way the API reads across tenants.
CREATE FUNCTION auth_find_user(p_email citext)
RETURNS TABLE (
    id uuid, organization_id uuid, email citext, full_name text, password_hash text,
    role_code text, is_active boolean, failed_login_count integer,
    failed_login_at timestamptz, locked_until timestamptz, version integer
)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    SELECT id, organization_id, email, full_name, password_hash, role_code, is_active,
           failed_login_count, failed_login_at, locked_until, version
    FROM app_user
    WHERE email = p_email
$$;

CREATE FUNCTION auth_find_session(p_token_hash text)
RETURNS TABLE (
    session_id uuid, organization_id uuid, user_id uuid, expires_at timestamptz, revoked_at timestamptz,
    email citext, full_name text, role_code text, is_active boolean
)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    SELECT s.id, s.organization_id, s.user_id, s.expires_at, s.revoked_at,
           u.email, u.full_name, u.role_code, u.is_active
    FROM auth_session s
    JOIN app_user u ON u.id = s.user_id
    WHERE s.token_hash = p_token_hash
$$;

REVOKE ALL ON FUNCTION auth_find_user(citext) FROM PUBLIC;
REVOKE ALL ON FUNCTION auth_find_session(text) FROM PUBLIC;

-- Application role: no superuser, no bypass of row-level security, no DELETE.
GRANT USAGE ON SCHEMA public TO campus_app;
GRANT SELECT ON role TO campus_app;
GRANT SELECT, INSERT, UPDATE ON organization, app_user, auth_session TO campus_app;
GRANT SELECT, INSERT ON audit_event TO campus_app;
GRANT EXECUTE ON FUNCTION auth_find_user(citext) TO campus_app;
GRANT EXECUTE ON FUNCTION auth_find_session(text) TO campus_app;
