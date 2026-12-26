-- 0004 ai gateway: the ai_call log (PRD 13).
-- One row for every AI request: the prompt name and version, provider, model,
-- tokens, cost and the result. Append-only, like the audit log.

CREATE TABLE ai_call (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid NOT NULL REFERENCES organization(id),
    actor_user_id    uuid,
    purpose          text NOT NULL CHECK (purpose IN ('document_reader', 'notice_writer', 'reply_sorter')),
    prompt_name      text NOT NULL,
    prompt_version   integer NOT NULL,
    provider         text NOT NULL,
    model            text NOT NULL,
    status           text NOT NULL CHECK (status IN ('ok', 'invalid_output', 'timeout', 'provider_error', 'budget_blocked')),
    attempts         integer NOT NULL DEFAULT 1,
    latency_ms       integer,
    input_tokens     integer NOT NULL DEFAULT 0,
    output_tokens    integer NOT NULL DEFAULT 0,
    cost_micros      bigint NOT NULL DEFAULT 0,
    error_code       text,
    request_id       text,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ai_call_org_time_idx ON ai_call (organization_id, created_at DESC);

ALTER TABLE ai_call ENABLE ROW LEVEL SECURITY;
CREATE POLICY ai_call_tenant ON ai_call
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

-- No UPDATE and no DELETE for the application role: the log cannot be rewritten.
GRANT SELECT, INSERT ON ai_call TO campus_app;
