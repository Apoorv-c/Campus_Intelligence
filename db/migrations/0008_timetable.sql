-- 0008 timetable AI: course requirements, time slots, timetable versions,
-- meetings (one row per meeting, one meeting_slot row per occupied hour),
-- and the job log for generate / repair runs.
-- PRD refs: 3.4, 6.2 (CI-M2), 9.4 (CI-S4), 12.5.

-- Hours a course needs each week, by kind (theory or lab) and room kind.
CREATE TABLE course_requirement (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    course_id       uuid NOT NULL REFERENCES course(id),
    kind            text NOT NULL CHECK (kind IN ('theory', 'lab')),
    weekly_hours    integer NOT NULL CHECK (weekly_hours BETWEEN 1 AND 20),
    session_hours   integer NOT NULL DEFAULT 1 CHECK (session_hours BETWEEN 1 AND 2),
    room_kind       text NOT NULL DEFAULT 'classroom' CHECK (room_kind IN ('classroom', 'lab', 'seminar')),
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (course_id, kind)
);

CREATE TABLE time_slot (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    day_of_week     integer NOT NULL CHECK (day_of_week BETWEEN 1 AND 5),
    day_name        text NOT NULL,
    period          integer NOT NULL CHECK (period BETWEEN 1 AND 6),
    start_time      text NOT NULL,
    end_time        text NOT NULL,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, day_of_week, period)
);

CREATE TABLE timetable_version (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id    uuid NOT NULL REFERENCES organization(id),
    term_id            uuid NOT NULL REFERENCES academic_term(id),
    version_no         integer NOT NULL CHECK (version_no >= 1),
    status             text NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'submitted', 'approved', 'published', 'archived')),
    parent_version_id  uuid REFERENCES timetable_version(id),
    conflicts          jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(conflicts) = 'array'),
    repair_proposal    jsonb,
    submitted_by       uuid,
    submitted_at       timestamptz,
    approved_by        uuid,
    approved_at        timestamptz,
    published_by       uuid,
    published_at       timestamptz,
    version            integer NOT NULL DEFAULT 1,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    created_by         uuid,
    updated_by         uuid,
    UNIQUE (term_id, version_no)
);

-- One published version per term (PRD 6.2).
CREATE UNIQUE INDEX timetable_version_one_published
    ON timetable_version (term_id) WHERE status = 'published';

CREATE TABLE meeting (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    version_id     uuid NOT NULL REFERENCES timetable_version(id) ON DELETE CASCADE,
    section_id     uuid NOT NULL REFERENCES section(id),
    course_id      uuid NOT NULL REFERENCES course(id),
    teacher_id     uuid NOT NULL REFERENCES teacher(id),
    room_id        uuid NOT NULL REFERENCES room(id),
    slot_id        uuid NOT NULL REFERENCES time_slot(id),
    kind           text NOT NULL DEFAULT 'theory' CHECK (kind IN ('theory', 'lab')),
    room_kind      text NOT NULL DEFAULT 'classroom' CHECK (room_kind IN ('classroom', 'lab', 'seminar')),
    duration_hours integer NOT NULL DEFAULT 1 CHECK (duration_hours BETWEEN 1 AND 2),
    group_label    text,
    group_key      text GENERATED ALWAYS AS (COALESCE(group_label, '*')) STORED,
    students       integer NOT NULL DEFAULT 0 CHECK (students >= 0),
    locked         boolean NOT NULL DEFAULT false,
    version        integer NOT NULL DEFAULT 1,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    created_by     uuid,
    updated_by     uuid,
    UNIQUE (version_id, section_id, course_id, group_key, kind, slot_id)
);
CREATE INDEX meeting_version_idx ON meeting (organization_id, version_id);
CREATE INDEX meeting_teacher_idx ON meeting (organization_id, teacher_id);

-- One row per hour a meeting occupies. The unique constraints stop double booking:
-- (version, slot, teacher), (version, slot, room), (version, slot, section, group).
CREATE TABLE meeting_slot (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    version_id      uuid NOT NULL REFERENCES timetable_version(id) ON DELETE CASCADE,
    meeting_id      uuid NOT NULL REFERENCES meeting(id) ON DELETE CASCADE,
    slot_id         uuid NOT NULL REFERENCES time_slot(id),
    section_id      uuid NOT NULL REFERENCES section(id),
    teacher_id      uuid NOT NULL REFERENCES teacher(id),
    room_id         uuid NOT NULL REFERENCES room(id),
    group_key       text NOT NULL DEFAULT '*',
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (meeting_id, slot_id),
    UNIQUE (version_id, slot_id, teacher_id),
    UNIQUE (version_id, slot_id, room_id),
    UNIQUE (version_id, slot_id, section_id, group_key)
);
CREATE INDEX meeting_slot_version_idx ON meeting_slot (organization_id, version_id, slot_id);

-- Whole-section meeting vs own-group meeting of the same section in one slot.
CREATE FUNCTION timetable_section_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE clash uuid;
BEGIN
    SELECT id INTO clash FROM meeting_slot
     WHERE version_id = NEW.version_id
       AND slot_id = NEW.slot_id
       AND section_id = NEW.section_id
       AND (group_key = '*' OR NEW.group_key = '*')
       AND id <> NEW.id
     LIMIT 1;
    IF clash IS NOT NULL THEN
        RAISE EXCEPTION 'section % already has a meeting in this slot', NEW.section_id
            USING ERRCODE = '23505', CONSTRAINT = 'meeting_slot_section_scope';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER meeting_slot_section_guard BEFORE INSERT OR UPDATE ON meeting_slot
    FOR EACH ROW EXECUTE FUNCTION timetable_section_guard();

CREATE TABLE timetable_job (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    kind            text NOT NULL CHECK (kind IN ('generate', 'repair', 'capacity_check')),
    status          text NOT NULL DEFAULT 'completed' CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    idem_key        text,
    version_id      uuid REFERENCES timetable_version(id) ON DELETE SET NULL,
    request         jsonb NOT NULL DEFAULT '{}'::jsonb,
    result          jsonb,
    error           jsonb,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, idem_key)
);

CREATE TRIGGER course_requirement_touch BEFORE UPDATE ON course_requirement
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER time_slot_touch BEFORE UPDATE ON time_slot
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER timetable_version_touch BEFORE UPDATE ON timetable_version
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER meeting_touch BEFORE UPDATE ON meeting
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER meeting_slot_touch BEFORE UPDATE ON meeting_slot
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER timetable_job_touch BEFORE UPDATE ON timetable_job
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Tenant isolation (PRD 12.2) on every new table.
ALTER TABLE course_requirement ENABLE ROW LEVEL SECURITY;
CREATE POLICY course_requirement_tenant ON course_requirement
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE time_slot ENABLE ROW LEVEL SECURITY;
CREATE POLICY time_slot_tenant ON time_slot
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE timetable_version ENABLE ROW LEVEL SECURITY;
CREATE POLICY timetable_version_tenant ON timetable_version
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE meeting ENABLE ROW LEVEL SECURITY;
CREATE POLICY meeting_tenant ON meeting
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE meeting_slot ENABLE ROW LEVEL SECURITY;
CREATE POLICY meeting_slot_tenant ON meeting_slot
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE timetable_job ENABLE ROW LEVEL SECURITY;
CREATE POLICY timetable_job_tenant ON timetable_job
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

-- Application role: read, add and change rows. DELETE only for meetings
-- (a draft version can be regenerated), never for versions, slots or jobs.
GRANT SELECT, INSERT, UPDATE ON course_requirement, time_slot, timetable_version, timetable_job TO campus_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON meeting, meeting_slot TO campus_app;
