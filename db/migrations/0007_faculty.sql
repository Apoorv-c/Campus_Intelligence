-- 0007 faculty intelligence: teacher profile fields (other duties, unavailability),
-- academic terms, teacher qualifications, teaching assignments and load exceptions.
-- PRD refs: 6.7 (CI-M7), 9.5 (CI-S5), AC1 LOAD_LIMIT, AC2 NOT_QUALIFIED, AC3 expiry.

ALTER TABLE teacher
    ADD COLUMN other_duties_hours integer NOT NULL DEFAULT 0
        CHECK (other_duties_hours BETWEEN 0 AND 20),
    ADD COLUMN other_duties_note  text,
    ADD COLUMN unavailable        jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(unavailable) = 'array');

CREATE TABLE academic_term (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    name            text NOT NULL,
    starts_on       date NOT NULL,
    ends_on         date NOT NULL,
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, name),
    CHECK (ends_on > starts_on)
);
CREATE INDEX academic_term_org_idx ON academic_term (organization_id, starts_on DESC);

CREATE TABLE teacher_qualification (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    teacher_id      uuid NOT NULL REFERENCES teacher(id),
    course_id       uuid NOT NULL REFERENCES course(id),
    approved_by     uuid,
    approved_at     timestamptz,
    revoked_at      timestamptz,
    revoked_by      uuid,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (teacher_id, course_id)
);
CREATE INDEX teacher_qualification_teacher_idx ON teacher_qualification (organization_id, teacher_id);

-- One row per course group in a term. teacher_id NULL means the group is open.
-- UNIQUE (term, course, group) prevents two main teachers for one group (PRD 6.7 L).
CREATE TABLE teaching_assignment (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    term_id         uuid NOT NULL REFERENCES academic_term(id),
    department      text NOT NULL,
    course_id       uuid NOT NULL REFERENCES course(id),
    section_id      uuid REFERENCES section(id),
    group_label     text NOT NULL,
    hours           integer NOT NULL CHECK (hours BETWEEN 1 AND 20),
    teacher_id      uuid REFERENCES teacher(id),
    status          text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'assigned', 'approved')),
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (term_id, course_id, group_label),
    CHECK ((status = 'open') = (teacher_id IS NULL))
);
CREATE INDEX teaching_assignment_term_idx ON teaching_assignment (organization_id, term_id, department);
CREATE INDEX teaching_assignment_teacher_idx ON teaching_assignment (organization_id, teacher_id);

-- A load exception allows extra hours above the weekly limit until ends_on.
CREATE TABLE load_exception (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    teacher_id      uuid NOT NULL REFERENCES teacher(id),
    term_id         uuid REFERENCES academic_term(id),
    extra_hours     integer NOT NULL CHECK (extra_hours BETWEEN 1 AND 20),
    reason          text NOT NULL,
    ends_on         date NOT NULL,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    requested_by    uuid,
    decided_by      uuid,
    decided_at      timestamptz,
    decision_note   text,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid
);
CREATE INDEX load_exception_teacher_idx ON load_exception (organization_id, teacher_id, status);

CREATE TRIGGER academic_term_touch BEFORE UPDATE ON academic_term
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER teacher_qualification_touch BEFORE UPDATE ON teacher_qualification
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER teaching_assignment_touch BEFORE UPDATE ON teaching_assignment
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER load_exception_touch BEFORE UPDATE ON load_exception
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Tenant isolation (PRD 12.2) on every new table.
ALTER TABLE academic_term ENABLE ROW LEVEL SECURITY;
CREATE POLICY academic_term_tenant ON academic_term
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE teacher_qualification ENABLE ROW LEVEL SECURITY;
CREATE POLICY teacher_qualification_tenant ON teacher_qualification
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE teaching_assignment ENABLE ROW LEVEL SECURITY;
CREATE POLICY teaching_assignment_tenant ON teaching_assignment
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE load_exception ENABLE ROW LEVEL SECURITY;
CREATE POLICY load_exception_tenant ON load_exception
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

-- Application role: read, add and change rows. No DELETE.
GRANT SELECT, INSERT, UPDATE ON
    academic_term, teacher_qualification, teaching_assignment, load_exception
TO campus_app;
