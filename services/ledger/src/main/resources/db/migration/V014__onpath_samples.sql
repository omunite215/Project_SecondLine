-- OM-17, SH-06 decision (h), §13 H2(3): the gateway's raw per-call on-path samples (gateway.onpath = request received →
-- response sent at OnPathFilter; ms, 3 decimals). One per request_id, bound to a run in the same ns, append-only.
-- Not part of the ns export, so the state hash is unchanged. `sample` keeps the exact JCS document for idempotency.
CREATE TABLE ledger.onpath_samples (
    ns              uuid NOT NULL REFERENCES ledger.namespaces,
    request_id      uuid NOT NULL,
    run_id          uuid NOT NULL,
    tool            text NOT NULL,
    http_status     integer NOT NULL CHECK (http_status BETWEEN 100 AND 599),
    controls        text NOT NULL CHECK (controls IN ('off', 'monitor', 'full')),
    onpath_ms       numeric(12, 3) NOT NULL CHECK (onpath_ms >= 0),
    ledger_ms       numeric(12, 3) NOT NULL CHECK (ledger_ms >= 0),
    decision_log_ms numeric(12, 3) NOT NULL CHECK (decision_log_ms >= 0),
    at              timestamptz NOT NULL,
    sample          text NOT NULL,
    recorded_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (ns, request_id),
    FOREIGN KEY (ns, run_id) REFERENCES ledger.agent_runs (ns, run_id)
);
CREATE INDEX onpath_samples_run ON ledger.onpath_samples (ns, run_id, at, request_id);

CREATE TRIGGER onpath_samples_immutable BEFORE UPDATE OR DELETE ON ledger.onpath_samples
    FOR EACH ROW EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER onpath_samples_no_truncate BEFORE TRUNCATE ON ledger.onpath_samples
    FOR EACH STATEMENT EXECUTE FUNCTION ledger.forbid_change();
