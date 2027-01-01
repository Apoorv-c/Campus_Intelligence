-- 0010 ParentConnect (CI-M3): guardian links, consent history, topics,
-- notice templates (versioned and approved), notices, deliveries,
-- conversations, replies and the local mail catcher.
-- PRD refs: 6.3 (CI-M3), 9.6 (CI-S6), AC1 to AC4, T-07, T-10.

CREATE TABLE notice_topic (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    code            citext NOT NULL,
    name            text NOT NULL,
    description     text,
    -- Legal duty topics may be sent without consent (PRD 6.3 G).
    legal_duty      boolean NOT NULL DEFAULT false,
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, code)
);

-- One row per guardian contact. One guardian can be linked to two students (one account, two children).
CREATE TABLE guardian (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id    uuid NOT NULL REFERENCES organization(id),
    full_name          text NOT NULL,
    mobile             text NOT NULL,
    email              citext,
    preferred_language text NOT NULL DEFAULT 'en' CHECK (preferred_language IN ('en', 'hi')),
    user_id            uuid REFERENCES app_user(id),
    status             text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'blocked')),
    blocked_reason     text,
    blocked_at         timestamptz,
    version            integer NOT NULL DEFAULT 1,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    created_by         uuid,
    updated_by         uuid,
    UNIQUE (organization_id, mobile)
);
CREATE INDEX guardian_user_idx ON guardian (organization_id, user_id);

-- guardian_link is unique on (student, guardian). Only verified links get messages.
CREATE TABLE guardian_link (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    student_id      uuid NOT NULL REFERENCES student(id),
    guardian_id     uuid NOT NULL REFERENCES guardian(id),
    relationship    text NOT NULL DEFAULT 'guardian',
    status          text NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'verified', 'revoked', 'paused')),
    verified_at     timestamptz,
    verified_by     uuid,
    revoked_at      timestamptz,
    revoked_reason  text,
    paused_at       timestamptz,
    pause_reason    text,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (student_id, guardian_id)
);
CREATE INDEX guardian_link_guardian_idx ON guardian_link (organization_id, guardian_id);

-- Consent history: every change is a new row. The latest row per link and topic wins.
CREATE TABLE guardian_consent (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    link_id         uuid NOT NULL REFERENCES guardian_link(id),
    topic           text NOT NULL,
    granted         boolean NOT NULL,
    note            text,
    changed_by      uuid,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX guardian_consent_lookup_idx ON guardian_consent (link_id, topic, created_at DESC);

CREATE TABLE notice_template (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    code            citext NOT NULL,
    name            text NOT NULL,
    topic           text NOT NULL,
    language        text NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'hi')),
    version_no      integer NOT NULL CHECK (version_no >= 1),
    title           text NOT NULL,
    body            text NOT NULL,
    status          text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'retired')),
    approved_by     uuid,
    approved_at     timestamptz,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, code, version_no)
);
CREATE UNIQUE INDEX notice_template_one_approved
    ON notice_template (organization_id, code, language) WHERE status = 'approved';

CREATE TABLE notice (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organization(id),
    topic            text NOT NULL,
    template_id      uuid REFERENCES notice_template(id),
    template_code    text,
    template_version integer,
    language         text NOT NULL DEFAULT 'en',
    title            text NOT NULL,
    body             text NOT NULL,
    urgency          text NOT NULL DEFAULT 'normal' CHECK (urgency IN ('normal', 'urgent')),
    audience         jsonb NOT NULL DEFAULT '{}'::jsonb,
    status           text NOT NULL DEFAULT 'draft' CHECK (status IN (
                        'draft', 'awaiting_approval', 'queued', 'sending', 'sent', 'partially_sent', 'cancelled'
                     )),
    preview          jsonb,
    is_summary       boolean NOT NULL DEFAULT false,
    requested_by     uuid,
    approved_by      uuid,
    approved_at      timestamptz,
    scheduled_for    timestamptz,
    sent_at          timestamptz,
    version          integer NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    created_by       uuid,
    updated_by       uuid
);
CREATE INDEX notice_org_idx ON notice (organization_id, created_at DESC);

CREATE TABLE notice_delivery (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organization(id),
    notice_id        uuid NOT NULL REFERENCES notice(id),
    student_id       uuid NOT NULL REFERENCES student(id),
    guardian_id      uuid REFERENCES guardian(id),
    guardian_key     uuid GENERATED ALWAYS AS (COALESCE(guardian_id, '00000000-0000-0000-0000-000000000000'::uuid)) STORED,
    recipient_type   text NOT NULL CHECK (recipient_type IN ('guardian', 'student')),
    channel          text NOT NULL CHECK (channel IN ('email', 'portal')),
    recipient_email  citext,
    recipient_user_id uuid,
    language         text NOT NULL DEFAULT 'en',
    title            text NOT NULL,
    body             text NOT NULL,
    status           text NOT NULL DEFAULT 'pending' CHECK (status IN (
                        'pending', 'scheduled', 'sent', 'email_delayed', 'skipped_consent',
                        'skipped_link_unverified', 'skipped_link_paused', 'skipped_guardian_blocked',
                        'skipped_no_channel', 'combined_summary', 'cancelled'
                     )),
    reason           text,
    scheduled_for    timestamptz,
    sent_at          timestamptz,
    attempts         integer NOT NULL DEFAULT 0,
    version          integer NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (notice_id, recipient_type, student_id, guardian_key, channel)
);
CREATE INDEX notice_delivery_pending_idx ON notice_delivery (status, scheduled_for);
CREATE INDEX notice_delivery_guardian_idx ON notice_delivery (organization_id, guardian_id);

CREATE TABLE conversation (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    guardian_id     uuid NOT NULL REFERENCES guardian(id),
    student_id      uuid NOT NULL REFERENCES student(id),
    subject         text NOT NULL,
    office          text NOT NULL DEFAULT 'general' CHECK (office IN ('admissions', 'accounts', 'examinations', 'general')),
    status          text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'closed')),
    due_at          timestamptz NOT NULL,
    closed_at       timestamptz,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid
);
CREATE INDEX conversation_org_idx ON conversation (organization_id, status, due_at);

CREATE TABLE conversation_message (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organization(id),
    conversation_id  uuid NOT NULL REFERENCES conversation(id),
    sender           text NOT NULL CHECK (sender IN ('guardian', 'staff')),
    body             text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 1000),
    created_by       uuid,
    version          integer NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX conversation_message_conv_idx ON conversation_message (conversation_id, created_at);

CREATE TABLE guardian_task (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    guardian_id     uuid NOT NULL REFERENCES guardian(id),
    kind            text NOT NULL DEFAULT 'verify_contact',
    note            text,
    status          text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    done_by         uuid,
    done_at         timestamptz,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- Local mail catcher for the email adapter in P0 (no network, no real mail).
CREATE TABLE email_catcher (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     uuid NOT NULL REFERENCES organization(id),
    to_email            citext NOT NULL,
    subject             text NOT NULL,
    body                text NOT NULL,
    notice_delivery_id  uuid,
    created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX email_catcher_org_idx ON email_catcher (organization_id, created_at DESC);

CREATE TRIGGER notice_topic_touch BEFORE UPDATE ON notice_topic
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER guardian_touch BEFORE UPDATE ON guardian
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER guardian_link_touch BEFORE UPDATE ON guardian_link
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER notice_template_touch BEFORE UPDATE ON notice_template
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER notice_touch BEFORE UPDATE ON notice
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER notice_delivery_touch BEFORE UPDATE ON notice_delivery
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER conversation_touch BEFORE UPDATE ON conversation
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER conversation_message_touch BEFORE UPDATE ON conversation_message
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER guardian_task_touch BEFORE UPDATE ON guardian_task
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Tenant isolation (PRD 12.2) on every new table.
ALTER TABLE notice_topic ENABLE ROW LEVEL SECURITY;
CREATE POLICY notice_topic_tenant ON notice_topic
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE guardian ENABLE ROW LEVEL SECURITY;
CREATE POLICY guardian_tenant ON guardian
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE guardian_link ENABLE ROW LEVEL SECURITY;
CREATE POLICY guardian_link_tenant ON guardian_link
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE guardian_consent ENABLE ROW LEVEL SECURITY;
CREATE POLICY guardian_consent_tenant ON guardian_consent
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE notice_template ENABLE ROW LEVEL SECURITY;
CREATE POLICY notice_template_tenant ON notice_template
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE notice ENABLE ROW LEVEL SECURITY;
CREATE POLICY notice_tenant ON notice
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE notice_delivery ENABLE ROW LEVEL SECURITY;
CREATE POLICY notice_delivery_tenant ON notice_delivery
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE conversation ENABLE ROW LEVEL SECURITY;
CREATE POLICY conversation_tenant ON conversation
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE conversation_message ENABLE ROW LEVEL SECURITY;
CREATE POLICY conversation_message_tenant ON conversation_message
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE guardian_task ENABLE ROW LEVEL SECURITY;
CREATE POLICY guardian_task_tenant ON guardian_task
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE email_catcher ENABLE ROW LEVEL SECURITY;
CREATE POLICY email_catcher_tenant ON email_catcher
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

-- Application role: read, add and change rows. Consent history is append-only
-- (no UPDATE, no DELETE). No DELETE on any ParentConnect table.
GRANT SELECT, INSERT, UPDATE ON
    notice_topic, guardian, guardian_link, notice_template, notice,
    notice_delivery, conversation, conversation_message, guardian_task
TO campus_app;
GRANT SELECT, INSERT ON guardian_consent, email_catcher TO campus_app;
