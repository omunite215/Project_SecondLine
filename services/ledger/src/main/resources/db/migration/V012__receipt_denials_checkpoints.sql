-- OM-14 (§9 §12, ADR-012, ADR-018): denials are first-class receipts, and checkpoints anchor the per-run chain.

-- A refused action gets a DENY receipt on the run's chain, written after the refused transaction rolled back.
ALTER TABLE ledger.receipts DROP CONSTRAINT receipts_decision_check;
ALTER TABLE ledger.receipts ADD CONSTRAINT receipts_decision_check
    CHECK (decision IN ('EXECUTED', 'REVIEW_REQUIRED', 'DENY'));

-- Lets a checkpoint's FK name the exact receipt (seq AND hash) it anchors.
ALTER TABLE ledger.receipts ADD CONSTRAINT receipts_seq_hash UNIQUE (ns, run_id, seq, receipt_hash);

-- Signed checkpoint of a run's chain: count receipts ending in last_receipt_hash (ADR-018). Immutable, one per count.
CREATE TABLE ledger.receipt_checkpoints (
    ns                uuid NOT NULL,
    run_id            uuid NOT NULL,
    count             integer NOT NULL CHECK (count >= 1),
    last_receipt_hash text NOT NULL CHECK (last_receipt_hash ~ '^sha256:[0-9a-f]{64}$'),
    signature_key_id  text NOT NULL CHECK (length(signature_key_id) <= 64),
    checkpoint        text NOT NULL,  -- JCS of receipts/checkpoint.schema.json, signature included
    issued_at         timestamptz NOT NULL,
    PRIMARY KEY (ns, run_id, count),
    FOREIGN KEY (ns, run_id) REFERENCES ledger.agent_runs (ns, run_id),
    FOREIGN KEY (ns, run_id, count, last_receipt_hash) REFERENCES ledger.receipts (ns, run_id, seq, receipt_hash)
);
CREATE TRIGGER receipt_checkpoints_immutable BEFORE UPDATE OR DELETE ON ledger.receipt_checkpoints
    FOR EACH ROW EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER receipt_checkpoints_no_truncate BEFORE TRUNCATE ON ledger.receipt_checkpoints
    FOR EACH STATEMENT EXECUTE FUNCTION ledger.forbid_change();
