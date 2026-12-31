-- 0005 admissions desk: eligibility rules, enquiry, application, checklist
-- documents, offer, seat hold, student, fee plan, outbox events.
-- PRD refs: 3 (Admissions Desk), 6.1, 9.2 (CI-S2), 9.9 (CI-S9), 9.10 (CI-S10), 12.3.

CREATE TABLE eligibility_rule (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    programme_id    uuid NOT NULL REFERENCES programme(id),
    code            citext NOT NULL,
    label           text NOT NULL,
    rule_type       text NOT NULL CHECK (rule_type IN ('min_age_years', 'min_percentage', 'required_documents', 'guardian_under_age')),
    value           jsonb NOT NULL,
    source          text NOT NULL,
    effective_date  date NOT NULL,
    approved_by     uuid REFERENCES app_user(id),
    approved_at     timestamptz NOT NULL DEFAULT now(),
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (programme_id, code)
);

CREATE TABLE enquiry (
    id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id           uuid NOT NULL REFERENCES organization(id),
    enquiry_no                text NOT NULL,
    full_name                 text NOT NULL,
    mobile                    text NOT NULL,
    email                     citext,
    date_of_birth             date,
    programme_id              uuid NOT NULL REFERENCES programme(id),
    intake_id                 uuid REFERENCES intake(id),
    source                    text NOT NULL DEFAULT 'walk_in' CHECK (source IN ('public_form', 'walk_in', 'phone', 'camp')),
    notes                     text,
    status                    text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'converted', 'closed')),
    converted_application_id  uuid,
    version                   integer NOT NULL DEFAULT 1,
    created_at                timestamptz NOT NULL DEFAULT now(),
    updated_at                timestamptz NOT NULL DEFAULT now(),
    created_by                uuid,
    updated_by                uuid,
    UNIQUE (organization_id, enquiry_no)
);
CREATE INDEX enquiry_org_status_idx ON enquiry (organization_id, status);
CREATE INDEX enquiry_mobile_idx ON enquiry (organization_id, mobile);

CREATE TABLE application (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     uuid NOT NULL REFERENCES organization(id),
    application_no      text NOT NULL,
    enquiry_id          uuid REFERENCES enquiry(id),
    applicant_name      text NOT NULL,
    mobile              text NOT NULL,
    email               citext,
    date_of_birth       date NOT NULL,
    programme_id        uuid NOT NULL REFERENCES programme(id),
    intake_id           uuid NOT NULL REFERENCES intake(id),
    guardian_name       text,
    guardian_mobile     text,
    guardian_email      citext,
    previous_school     text,
    board_or_university text,
    marks_percentage    numeric(5, 2) CHECK (marks_percentage IS NULL OR (marks_percentage >= 0 AND marks_percentage <= 100)),
    status              text NOT NULL DEFAULT 'draft' CHECK (status IN (
                            'draft', 'submitted', 'recommended', 'waiting_list', 'offered',
                            'accepted', 'enrolled', 'rejected', 'withdrawn', 'offer_expired', 'merged'
                        )),
    eligibility         jsonb NOT NULL DEFAULT '{}'::jsonb,
    recommended_at      timestamptz,
    recommended_by      uuid,
    approved_at         timestamptz,
    approved_by         uuid,
    accepted_at         timestamptz,
    enrolled_at         timestamptz,
    merged_into_id      uuid REFERENCES application(id),
    version             integer NOT NULL DEFAULT 1,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    created_by          uuid,
    updated_by          uuid,
    UNIQUE (organization_id, application_no)
);
CREATE INDEX application_org_status_idx ON application (organization_id, status);
CREATE INDEX application_mobile_idx ON application (organization_id, mobile);
CREATE INDEX application_intake_idx ON application (intake_id);

CREATE TABLE application_document (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     uuid NOT NULL REFERENCES organization(id),
    application_id      uuid NOT NULL REFERENCES application(id),
    kind                text NOT NULL,
    label               text NOT NULL,
    status              text NOT NULL DEFAULT 'missing' CHECK (status IN ('missing', 'uploaded', 'verified', 'returned')),
    file_name           text,
    mime_type           text,
    size_bytes          integer,
    storage_key         text,
    uploaded_at         timestamptz,
    uploaded_by         uuid,
    verified_at         timestamptz,
    verified_by         uuid,
    return_reason       text,
    ai_suggestion       jsonb,
    ai_checked_at       timestamptz,
    ai_prompt_version   integer,
    ai_confidence       text,
    version             integer NOT NULL DEFAULT 1,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    created_by          uuid,
    updated_by          uuid,
    UNIQUE (application_id, kind)
);
CREATE INDEX application_document_app_idx ON application_document (application_id);

CREATE TABLE offer (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    application_id  uuid NOT NULL UNIQUE REFERENCES application(id),
    programme_id    uuid NOT NULL REFERENCES programme(id),
    intake_id       uuid NOT NULL REFERENCES intake(id),
    status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'accepted', 'expired', 'withdrawn')),
    offered_by      uuid,
    offered_at      timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL,
    accepted_at     timestamptz,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid
);

CREATE TABLE seat_hold (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    application_id uuid NOT NULL REFERENCES application(id),
    intake_id      uuid NOT NULL REFERENCES intake(id),
    offer_id       uuid REFERENCES offer(id),
    status         text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired', 'released', 'converted')),
    expires_at     timestamptz NOT NULL,
    released_at    timestamptz,
    release_reason text,
    version        integer NOT NULL DEFAULT 1,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    created_by     uuid,
    updated_by     uuid
);
-- One active seat hold per application.
CREATE UNIQUE INDEX seat_hold_one_active_idx ON seat_hold (application_id) WHERE status = 'active';
CREATE INDEX seat_hold_intake_idx ON seat_hold (intake_id) WHERE status = 'active';

CREATE TABLE student (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    student_no      text NOT NULL,
    user_id         uuid REFERENCES app_user(id),
    application_id  uuid NOT NULL UNIQUE REFERENCES application(id),
    full_name       text NOT NULL,
    date_of_birth   date NOT NULL,
    email           citext,
    mobile          text NOT NULL,
    guardian_name   text,
    guardian_mobile text,
    guardian_email  citext,
    programme_id    uuid NOT NULL REFERENCES programme(id),
    intake_id       uuid NOT NULL REFERENCES intake(id),
    section_id      uuid REFERENCES section(id),
    status          text NOT NULL DEFAULT 'enrolled' CHECK (status IN ('enrolled', 'inactive', 'graduated')),
    admitted_on     date NOT NULL DEFAULT CURRENT_DATE,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, student_no)
);
CREATE INDEX student_intake_idx ON student (organization_id, intake_id, status);

CREATE TABLE fee_plan (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organization(id),
    application_id   uuid NOT NULL UNIQUE REFERENCES application(id),
    student_id       uuid REFERENCES student(id),
    fee_structure_id uuid NOT NULL REFERENCES fee_structure(id),
    name             text NOT NULL,
    currency         text NOT NULL DEFAULT 'INR' CHECK (currency = 'INR'),
    total_paise      bigint NOT NULL CHECK (total_paise > 0),
    status           text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed')),
    version          integer NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    created_by       uuid,
    updated_by       uuid
);

CREATE TABLE fee_plan_instalment (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   uuid NOT NULL REFERENCES organization(id),
    fee_plan_id       uuid NOT NULL REFERENCES fee_plan(id),
    sequence          integer NOT NULL CHECK (sequence >= 1),
    label             text NOT NULL,
    amount_paise      bigint NOT NULL CHECK (amount_paise > 0),
    due_on            date NOT NULL,
    paid_paise        bigint NOT NULL DEFAULT 0 CHECK (paid_paise >= 0),
    payment_reference text,
    paid_at           timestamptz,
    status            text NOT NULL DEFAULT 'due' CHECK (status IN ('due', 'partly_paid', 'paid')),
    version           integer NOT NULL DEFAULT 1,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    created_by        uuid,
    updated_by        uuid,
    UNIQUE (fee_plan_id, sequence),
    CHECK (paid_paise <= amount_paise)
);

-- Outbox: an event saved in the same transaction as the change (PRD Section 14).
CREATE TABLE outbox_event (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    event_type      text NOT NULL,
    entity_type     text NOT NULL,
    entity_id       uuid,
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processed', 'failed')),
    attempts        integer NOT NULL DEFAULT 0,
    available_at    timestamptz NOT NULL DEFAULT now(),
    processed_at    timestamptz,
    last_error      text,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid
);
CREATE INDEX outbox_event_pending_idx ON outbox_event (status, available_at);

-- Touch triggers for updated_at.
CREATE TRIGGER eligibility_rule_touch BEFORE UPDATE ON eligibility_rule
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER enquiry_touch BEFORE UPDATE ON enquiry
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER application_touch BEFORE UPDATE ON application
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER application_document_touch BEFORE UPDATE ON application_document
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER offer_touch BEFORE UPDATE ON offer
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER seat_hold_touch BEFORE UPDATE ON seat_hold
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER student_touch BEFORE UPDATE ON student
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER fee_plan_touch BEFORE UPDATE ON fee_plan
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER fee_plan_instalment_touch BEFORE UPDATE ON fee_plan_instalment
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER outbox_event_touch BEFORE UPDATE ON outbox_event
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Tenant isolation (PRD 12.2) on every new table.
ALTER TABLE eligibility_rule ENABLE ROW LEVEL SECURITY;
CREATE POLICY eligibility_rule_tenant ON eligibility_rule
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE enquiry ENABLE ROW LEVEL SECURITY;
CREATE POLICY enquiry_tenant ON enquiry
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE application ENABLE ROW LEVEL SECURITY;
CREATE POLICY application_tenant ON application
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE application_document ENABLE ROW LEVEL SECURITY;
CREATE POLICY application_document_tenant ON application_document
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE offer ENABLE ROW LEVEL SECURITY;
CREATE POLICY offer_tenant ON offer
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE seat_hold ENABLE ROW LEVEL SECURITY;
CREATE POLICY seat_hold_tenant ON seat_hold
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE student ENABLE ROW LEVEL SECURITY;
CREATE POLICY student_tenant ON student
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE fee_plan ENABLE ROW LEVEL SECURITY;
CREATE POLICY fee_plan_tenant ON fee_plan
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE fee_plan_instalment ENABLE ROW LEVEL SECURITY;
CREATE POLICY fee_plan_instalment_tenant ON fee_plan_instalment
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE outbox_event ENABLE ROW LEVEL SECURITY;
CREATE POLICY outbox_event_tenant ON outbox_event
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

-- Public form: find the organization from the public slug before any login.
CREATE FUNCTION public_org_by_slug(p_slug citext) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
    SELECT id FROM organization WHERE slug = p_slug
$$;

REVOKE ALL ON FUNCTION public_org_by_slug(citext) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public_org_by_slug(citext) TO campus_app;

-- Application role: read, add and change rows. No DELETE.
GRANT SELECT, INSERT, UPDATE ON
    eligibility_rule, enquiry, application, application_document, offer,
    seat_hold, student, fee_plan, fee_plan_instalment, outbox_event
TO campus_app;
