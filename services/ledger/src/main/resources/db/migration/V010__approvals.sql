-- OM-11 (§8 steps 4-5, ADR-011, ADR-021): maker-checker bound to the action digest. Three immutable tables; the
-- status is derived (PENDING / APPROVED / REJECTED / EXPIRED), never updated in place (T-DOM-05).
CREATE TABLE ledger.approval_requests (
    ns                uuid NOT NULL,
    approval_id       uuid NOT NULL,
    run_id            uuid NOT NULL,
    action_id         uuid NOT NULL,
    break_id          text NOT NULL,
    action_digest     text NOT NULL CHECK (action_digest ~ '^sha256:[0-9a-f]{64}$'),
    evidence_versions jsonb NOT NULL CHECK (jsonb_typeof(evidence_versions) = 'array'),
    state_version     bigint NOT NULL CHECK (state_version >= 0),
    maker_id          text NOT NULL,
    requested_at      timestamptz NOT NULL,
    expires_at        timestamptz NOT NULL CHECK (expires_at > requested_at),
    receipt           text NOT NULL,  -- JCS of the REVIEW_REQUIRED decision_receipt answered when the action was held
    PRIMARY KEY (ns, approval_id),
    UNIQUE (approval_id),
    FOREIGN KEY (ns, run_id) REFERENCES ledger.agent_runs (ns, run_id)
);
CREATE INDEX approval_requests_by_digest ON ledger.approval_requests (ns, run_id, action_digest, requested_at DESC);

-- One decision per request; checker ≠ maker is also enforced by the service (PERMISSION_DENIED) and here.
CREATE TABLE ledger.approval_decisions (
    ns            uuid NOT NULL,
    approval_id   uuid NOT NULL,
    checker_id    text NOT NULL CONSTRAINT approval_decisions_checker_is_reviewer CHECK (checker_id ~ '^usr_'),  -- ADR-014 Addendum C: a reviewer, never agt_/svc_
    checker_kind  text NOT NULL CONSTRAINT approval_decisions_checker_kind CHECK (checker_kind IN ('HUMAN', 'SCRIPTED')),  -- from the route, never the body
    decision      text NOT NULL CHECK (decision IN ('APPROVE', 'REJECT')),
    reason_code   text NOT NULL,
    action_digest text NOT NULL CHECK (action_digest ~ '^sha256:[0-9a-f]{64}$'),
    decided_at    timestamptz NOT NULL,
    PRIMARY KEY (ns, approval_id),
    FOREIGN KEY (ns, approval_id) REFERENCES ledger.approval_requests (ns, approval_id)
);

-- Single use: an approval commits at most one action, in that action's commit transaction.
CREATE TABLE ledger.approval_consumptions (
    ns          uuid NOT NULL,
    approval_id uuid NOT NULL,
    action_id   uuid NOT NULL,
    consumed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (ns, approval_id),
    FOREIGN KEY (ns, approval_id) REFERENCES ledger.approval_decisions (ns, approval_id)
);

CREATE FUNCTION ledger.approval_checker_not_maker() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.checker_id = (SELECT maker_id FROM ledger.approval_requests WHERE ns = NEW.ns AND approval_id = NEW.approval_id) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'checker must differ from maker (ADR-011)';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER approval_decisions_checker BEFORE INSERT ON ledger.approval_decisions
    FOR EACH ROW EXECUTE FUNCTION ledger.approval_checker_not_maker();

CREATE TRIGGER approval_requests_immutable BEFORE UPDATE OR DELETE ON ledger.approval_requests
    FOR EACH ROW EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER approval_decisions_immutable BEFORE UPDATE OR DELETE ON ledger.approval_decisions
    FOR EACH ROW EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER approval_consumptions_immutable BEFORE UPDATE OR DELETE ON ledger.approval_consumptions
    FOR EACH ROW EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER approval_requests_no_truncate BEFORE TRUNCATE ON ledger.approval_requests
    FOR EACH STATEMENT EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER approval_decisions_no_truncate BEFORE TRUNCATE ON ledger.approval_decisions
    FOR EACH STATEMENT EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER approval_consumptions_no_truncate BEFORE TRUNCATE ON ledger.approval_consumptions
    FOR EACH STATEMENT EXECUTE FUNCTION ledger.forbid_change();

-- A held action (REVIEW_REQUIRED receipt) is usually re-proposed with the same action_id: once approved (then EXECUTED),
-- or after a rejection/expiry (held again, a new approval). An action executes at most once per run; holds may repeat.
-- Existing rows are EXECUTED receipts.
ALTER TABLE ledger.receipts ADD COLUMN decision text NOT NULL DEFAULT 'EXECUTED'
    CHECK (decision IN ('EXECUTED', 'REVIEW_REQUIRED'));
ALTER TABLE ledger.receipts DROP CONSTRAINT receipts_run_id_action_id_key;
CREATE UNIQUE INDEX receipts_run_action_executed ON ledger.receipts (run_id, action_id) WHERE decision = 'EXECUTED';
