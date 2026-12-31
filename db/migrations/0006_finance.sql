-- 0006 campus finance: fee heads and scholarship on the fee structure and
-- plan, bank accounts and statements, payments, allocations, receipts,
-- reversals, approvals (refund / waiver) and idempotency keys.
-- PRD refs: 3.3, 6.4 (CI-M4), 9.3 (CI-S3), 12.4, 16.1.

ALTER TABLE fee_structure
    ADD COLUMN fee_heads jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN scholarship jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE fee_plan
    ADD COLUMN fee_heads jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN scholarship_paise bigint NOT NULL DEFAULT 0 CHECK (scholarship_paise >= 0);

ALTER TABLE fee_plan_instalment
    ADD COLUMN waived_paise bigint NOT NULL DEFAULT 0;
ALTER TABLE fee_plan_instalment
    ADD CONSTRAINT fee_plan_instalment_waived_check
    CHECK (waived_paise >= 0 AND paid_paise + waived_paise <= amount_paise);

CREATE TABLE bank_account (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    name            text NOT NULL,
    bank_name       text,
    account_number  text NOT NULL,
    is_active       boolean NOT NULL DEFAULT true,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, account_number)
);

CREATE TABLE bank_statement (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     uuid NOT NULL REFERENCES organization(id),
    bank_account_id     uuid NOT NULL REFERENCES bank_account(id),
    file_name           text,
    opening_paise       bigint NOT NULL,
    closing_paise       bigint NOT NULL,
    credits_paise       bigint NOT NULL,
    debits_paise        bigint NOT NULL,
    line_count          integer NOT NULL CHECK (line_count >= 0),
    new_count           integer NOT NULL CHECK (new_count >= 0),
    already_known_count integer NOT NULL CHECK (already_known_count >= 0),
    auto_matched_count  integer NOT NULL CHECK (auto_matched_count >= 0),
    queued_count        integer NOT NULL CHECK (queued_count >= 0),
    version             integer NOT NULL DEFAULT 1,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    created_by          uuid,
    updated_by          uuid
);
CREATE INDEX bank_statement_org_idx ON bank_statement (organization_id, created_at DESC);

CREATE TABLE payment (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    bank_account_id uuid NOT NULL REFERENCES bank_account(id),
    statement_id    uuid REFERENCES bank_statement(id),
    value_date      date NOT NULL,
    direction       text NOT NULL CHECK (direction IN ('credit', 'debit')),
    amount_paise    bigint NOT NULL CHECK (amount_paise > 0),
    bank_reference  text NOT NULL,
    narration       text,
    status          text NOT NULL DEFAULT 'unmatched' CHECK (status IN (
                        'unmatched', 'partly_allocated', 'matched', 'not_fee'
                    )),
    not_fee_reason  text,
    match_formula   text,
    match_score     integer,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    -- A bank reference is unique for each bank account: a repeat import is skipped.
    UNIQUE (bank_account_id, bank_reference)
);
CREATE INDEX payment_org_status_idx ON payment (organization_id, status, value_date DESC);

CREATE TABLE receipt (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    receipt_no      text NOT NULL,
    payment_id      uuid NOT NULL REFERENCES payment(id),
    student_id      uuid NOT NULL REFERENCES student(id),
    amount_paise    bigint NOT NULL CHECK (amount_paise > 0),
    issued_on       date NOT NULL DEFAULT CURRENT_DATE,
    note            text,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, receipt_no)
);

CREATE TABLE payment_allocation (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    payment_id      uuid NOT NULL REFERENCES payment(id),
    instalment_id   uuid REFERENCES fee_plan_instalment(id),
    student_id      uuid NOT NULL REFERENCES student(id),
    receipt_id      uuid NOT NULL REFERENCES receipt(id),
    kind            text NOT NULL CHECK (kind IN ('instalment', 'credit')),
    amount_paise    bigint NOT NULL CHECK (amount_paise > 0),
    note            text,
    formula_version text,
    status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'reversed')),
    reversed_at     timestamptz,
    reversed_by     uuid,
    reversal_reason text,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    CHECK (kind = 'credit' OR instalment_id IS NOT NULL)
);
CREATE INDEX payment_allocation_payment_idx ON payment_allocation (payment_id);
CREATE INDEX payment_allocation_student_idx ON payment_allocation (student_id);
CREATE INDEX payment_allocation_instalment_idx ON payment_allocation (instalment_id);

CREATE TABLE reversal (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    payment_id      uuid NOT NULL REFERENCES payment(id),
    allocation_id   uuid NOT NULL REFERENCES payment_allocation(id),
    receipt_id      uuid NOT NULL REFERENCES receipt(id),
    student_id      uuid NOT NULL REFERENCES student(id),
    amount_paise    bigint NOT NULL CHECK (amount_paise > 0),
    reason          text NOT NULL,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid
);
CREATE INDEX reversal_payment_idx ON reversal (payment_id);

CREATE TABLE finance_approval (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    kind            text NOT NULL CHECK (kind IN ('refund', 'waiver')),
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    student_id      uuid NOT NULL REFERENCES student(id),
    instalment_id   uuid REFERENCES fee_plan_instalment(id),
    amount_paise    bigint NOT NULL CHECK (amount_paise > 0),
    reason          text NOT NULL,
    requested_by    uuid NOT NULL,
    decided_by      uuid,
    decided_at      timestamptz,
    decision_note   text,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    -- Two-person rule in the database (PRD AC5): the approver is never the requester.
    CHECK (decided_by IS NULL OR decided_by <> requested_by),
    CHECK (kind = 'refund' OR instalment_id IS NOT NULL)
);
CREATE INDEX finance_approval_org_status_idx ON finance_approval (organization_id, status, created_at DESC);

CREATE TABLE finance_idempotency (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES organization(id),
    scope           text NOT NULL,
    idem_key        text NOT NULL,
    response        jsonb NOT NULL,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid,
    updated_by      uuid,
    UNIQUE (organization_id, scope, idem_key)
);

CREATE TRIGGER bank_account_touch BEFORE UPDATE ON bank_account
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER bank_statement_touch BEFORE UPDATE ON bank_statement
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER payment_touch BEFORE UPDATE ON payment
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER receipt_touch BEFORE UPDATE ON receipt
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER payment_allocation_touch BEFORE UPDATE ON payment_allocation
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER reversal_touch BEFORE UPDATE ON reversal
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER finance_approval_touch BEFORE UPDATE ON finance_approval
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER finance_idempotency_touch BEFORE UPDATE ON finance_idempotency
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Tenant isolation (PRD 12.2) on every new table.
ALTER TABLE bank_account ENABLE ROW LEVEL SECURITY;
CREATE POLICY bank_account_tenant ON bank_account
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE bank_statement ENABLE ROW LEVEL SECURITY;
CREATE POLICY bank_statement_tenant ON bank_statement
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE payment ENABLE ROW LEVEL SECURITY;
CREATE POLICY payment_tenant ON payment
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE receipt ENABLE ROW LEVEL SECURITY;
CREATE POLICY receipt_tenant ON receipt
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE payment_allocation ENABLE ROW LEVEL SECURITY;
CREATE POLICY payment_allocation_tenant ON payment_allocation
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE reversal ENABLE ROW LEVEL SECURITY;
CREATE POLICY reversal_tenant ON reversal
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE finance_approval ENABLE ROW LEVEL SECURITY;
CREATE POLICY finance_approval_tenant ON finance_approval
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

ALTER TABLE finance_idempotency ENABLE ROW LEVEL SECURITY;
CREATE POLICY finance_idempotency_tenant ON finance_idempotency
    USING (organization_id = app_org_id()) WITH CHECK (organization_id = app_org_id());

-- Application role: read, add and change rows. No DELETE.
GRANT SELECT, INSERT, UPDATE ON
    bank_account, bank_statement, payment, receipt, payment_allocation,
    reversal, finance_approval, finance_idempotency
TO campus_app;
