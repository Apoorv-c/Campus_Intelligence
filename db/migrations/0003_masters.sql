-- 0003 masters: programmes, intakes, sections, rooms, teachers, courses, fee structures.
-- Also adds invite columns to app_user (PRD 5.1, 6.5, 9.8, 12.6).

ALTER TABLE app_user
    ADD COLUMN invite_token_hash  text,
    ADD COLUMN invite_expires_at  timestamptz,
    ADD COLUMN invite_accepted_at timestamptz;

CREATE TABLE programme (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    code            citext NOT NULL,
    name            text NOT NULL,
    level           text,
    duration_years  integer CHECK (duration_years BETWEEN 1 AND 6),
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, code)
);

CREATE TABLE intake (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    programme_id    uuid NOT NULL REFERENCES programme(id),
    name            text NOT NULL,
    academic_year   text NOT NULL,
    starts_on       date,
    ends_on         date,
    capacity        integer NOT NULL CHECK (capacity > 0),
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (programme_id, name),
    CHECK (starts_on IS NULL OR ends_on IS NULL OR ends_on > starts_on)
);

CREATE TABLE section (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    intake_id       uuid NOT NULL REFERENCES intake(id),
    name            text NOT NULL,
    capacity        integer NOT NULL CHECK (capacity > 0),
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (intake_id, name)
);

CREATE TABLE room (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    code            citext NOT NULL,
    name            text NOT NULL,
    capacity        integer NOT NULL CHECK (capacity > 0),
    kind            text NOT NULL DEFAULT 'classroom' CHECK (kind IN ('classroom', 'lab', 'seminar')),
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, code)
);

CREATE TABLE teacher (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id    uuid NOT NULL REFERENCES organization(id),
    employee_code      citext NOT NULL,
    full_name          text NOT NULL,
    email              citext,
    user_id            uuid REFERENCES app_user(id),
    department         text,
    weekly_limit_hours integer NOT NULL DEFAULT 18 CHECK (weekly_limit_hours > 0),
    is_active          boolean NOT NULL DEFAULT true,
    version            integer NOT NULL DEFAULT 1,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    created_by         uuid,
    updated_by         uuid,
    UNIQUE (organization_id, employee_code)
);

CREATE TABLE course (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    programme_id    uuid NOT NULL REFERENCES programme(id),
    code            citext NOT NULL,
    name            text NOT NULL,
    semester        integer NOT NULL CHECK (semester BETWEEN 1 AND 12),
    weekly_hours    integer NOT NULL DEFAULT 4 CHECK (weekly_hours BETWEEN 1 AND 20),
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (programme_id, code)
);

CREATE TABLE fee_structure (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    programme_id    uuid NOT NULL REFERENCES programme(id),
    intake_id       uuid REFERENCES intake(id),
    name            text NOT NULL,
    currency        text NOT NULL DEFAULT 'INR' CHECK (currency = 'INR'),
    total_paise     bigint NOT NULL CHECK (total_paise > 0),
    instalments     jsonb NOT NULL CHECK (jsonb_typeof(instalments) = 'array'),
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (programme_id, name)
);

CREATE TRIGGER programme_touch BEFORE UPDATE ON programme
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER intake_touch BEFORE UPDATE ON intake
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER section_touch BEFORE UPDATE ON section
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER room_touch BEFORE UPDATE ON room
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER teacher_touch BEFORE UPDATE ON teacher
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER course_touch BEFORE UPDATE ON course
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER fee_structure_touch BEFORE UPDATE ON fee_structure
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Tenant isolation (PRD 12.2) on every master table.
ALTER TABLE programme ENABLE ROW LEVEL SECURITY;
CREATE POLICY programme_tenant ON programme
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE intake ENABLE ROW LEVEL SECURITY;
CREATE POLICY intake_tenant ON intake
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE section ENABLE ROW LEVEL SECURITY;
CREATE POLICY section_tenant ON section
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE room ENABLE ROW LEVEL SECURITY;
CREATE POLICY room_tenant ON room
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE teacher ENABLE ROW LEVEL SECURITY;
CREATE POLICY teacher_tenant ON teacher
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE course ENABLE ROW LEVEL SECURITY;
CREATE POLICY course_tenant ON course
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE fee_structure ENABLE ROW LEVEL SECURITY;
CREATE POLICY fee_structure_tenant ON fee_structure
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

-- Invite lookup before the organization is known (same idea as auth_find_user).
CREATE FUNCTION auth_find_invite(p_token_hash text)
RETURNS TABLE (
    id uuid, organization_id uuid, email citext, full_name text, role_code text,
    invite_expires_at timestamptz, invite_accepted_at timestamptz, is_active boolean
)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    SELECT id, organization_id, email, full_name, role_code,
           invite_expires_at, invite_accepted_at, is_active
    FROM app_user
    WHERE invite_token_hash = p_token_hash
$$;

REVOKE ALL ON FUNCTION auth_find_invite(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_find_invite(text) TO campus_app;

-- Application role: read, add and change masters. No DELETE.
GRANT SELECT, INSERT, UPDATE ON programme, intake, section, room, teacher, course, fee_structure TO campus_app;
