-- OM-09 (§8 step 6, §9 key constraints, T-SWE-02, I8, ADR-011, ADR-014 full only): one row per authorized action a key
-- has committed. Same key + same action_digest ⇒ the stored receipt; another digest ⇒ IDEMPOTENCY_CONFLICT.
-- actor_scope = 'run:<run_id>' (the delegated capability the key belongs to); operation_type = 'EXECUTE_ACTION'.
-- Written in the commit transaction, so a row exists iff its action committed. Append-only (T-DOM-05).
CREATE TABLE ledger.idempotency_records (
    ns              uuid NOT NULL,
    run_id          uuid NOT NULL,
    actor_scope     text NOT NULL CHECK (actor_scope = 'run:' || run_id::text),
    operation_type  text NOT NULL CHECK (operation_type IN ('EXECUTE_ACTION')),
    idempotency_key uuid NOT NULL,
    action_digest   text NOT NULL CHECK (action_digest ~ '^sha256:[0-9a-f]{64}$'),
    action_id       uuid NOT NULL,
    receipt         text NOT NULL,  -- JCS of the decision_receipt answered on first commit
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (ns, actor_scope, operation_type, idempotency_key),
    FOREIGN KEY (ns, run_id) REFERENCES ledger.agent_runs (ns, run_id)
);
CREATE TRIGGER idempotency_records_immutable BEFORE UPDATE OR DELETE ON ledger.idempotency_records
    FOR EACH ROW EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER idempotency_records_no_truncate BEFORE TRUNCATE ON ledger.idempotency_records
    FOR EACH STATEMENT EXECUTE FUNCTION ledger.forbid_change();
