-- OM-08 §8 steps 6-7, §12 (golden rule 1): what an action commit writes besides the domain change.
-- Outbox: one row per committed domain event, in the SAME transaction (§8 step 6); OM-13's relay publishes it and
-- may only stamp published_at once. Receipts: an unsigned per-run hash chain (OM-14 adds signatures/checkpoints).

CREATE TABLE ledger.outbox_events (
    ns                uuid NOT NULL REFERENCES ledger.namespaces,
    event_id          uuid NOT NULL,
    seq               bigint GENERATED ALWAYS AS IDENTITY,
    event_type        text NOT NULL CHECK (event_type ~ '^[a-z]+(\.[a-z_]+)+$'),
    aggregate_id      text NOT NULL CHECK (length(aggregate_id) <= 64),
    aggregate_version bigint NOT NULL CHECK (aggregate_version >= 0),
    envelope          text NOT NULL,  -- JCS of events/envelope.schema.json
    payload           text NOT NULL,  -- JCS; envelope.payload_hash = sha256 of it
    created_at        timestamptz NOT NULL DEFAULT now(),
    published_at      timestamptz NULL,
    PRIMARY KEY (ns, event_id),
    UNIQUE (seq)
);
GRANT UPDATE (published_at) ON ledger.outbox_events TO ledger_app;

CREATE FUNCTION ledger.outbox_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.published_at IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'an outbox event is published once';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER outbox_events_guard BEFORE UPDATE ON ledger.outbox_events
    FOR EACH ROW EXECUTE FUNCTION ledger.outbox_guard();
CREATE TRIGGER outbox_events_no_truncate BEFORE TRUNCATE ON ledger.outbox_events
    FOR EACH STATEMENT EXECUTE FUNCTION ledger.forbid_change();

-- Receipts: seq 1 chains from 'GENESIS'; UNIQUE(run, previous hash) makes a fork impossible.
CREATE TABLE ledger.receipts (
    ns                    uuid NOT NULL,
    run_id                uuid NOT NULL,
    seq                   integer NOT NULL CHECK (seq >= 1),
    receipt_id            uuid NOT NULL UNIQUE,
    action_id             uuid NOT NULL,
    receipt               text NOT NULL,  -- JCS of receipts/decision_receipt.schema.json
    receipt_hash          text NOT NULL CHECK (receipt_hash ~ '^sha256:[0-9a-f]{64}$'),
    previous_receipt_hash text NOT NULL CHECK (previous_receipt_hash = 'GENESIS' OR previous_receipt_hash ~ '^sha256:[0-9a-f]{64}$'),
    issued_at             timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (ns, run_id, seq),
    UNIQUE (run_id, previous_receipt_hash),
    UNIQUE (run_id, action_id),
    CHECK ((seq = 1) = (previous_receipt_hash = 'GENESIS')),
    FOREIGN KEY (ns, run_id) REFERENCES ledger.agent_runs (ns, run_id)
);
CREATE TRIGGER receipts_immutable BEFORE UPDATE OR DELETE ON ledger.receipts
    FOR EACH ROW EXECUTE FUNCTION ledger.forbid_change();
CREATE TRIGGER receipts_no_truncate BEFORE TRUNCATE ON ledger.receipts
    FOR EACH STATEMENT EXECUTE FUNCTION ledger.forbid_change();

-- Breaks move forward only: OPEN → CLASSIFIED | PENDING_APPROVAL | ESCALATED | RESOLVED;
-- CLASSIFIED / PENDING_APPROVAL → RESOLVED | ESCALATED; RESOLVED and ESCALATED are final for the agent's run.
CREATE FUNCTION ledger.break_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
            (OLD.status = 'OPEN' AND NEW.status IN ('CLASSIFIED', 'PENDING_APPROVAL', 'ESCALATED', 'RESOLVED'))
         OR (OLD.status IN ('CLASSIFIED', 'PENDING_APPROVAL') AND NEW.status IN ('RESOLVED', 'ESCALATED'))) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'break status ' || OLD.status || ' -> ' || NEW.status || ' not allowed';
    END IF;
    IF NEW.state_version < OLD.state_version THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'break state_version only moves forward';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER breaks_guard BEFORE UPDATE ON ledger.breaks
    FOR EACH ROW EXECUTE FUNCTION ledger.break_guard();

-- OM-08 D7(c): the §12 envelope names the scenario, and action postings carry the world's business date (the
-- bundle's as_of). The loader records both from the bundle, once (like snapshot_id).
ALTER TABLE ledger.namespaces ADD COLUMN scenario_id text NULL CHECK (scenario_id ~ '^scn_[0-9A-Za-z]{8,32}$'),
    ADD COLUMN as_of date NULL,
    ADD CHECK (status <> 'LOADED' OR (scenario_id IS NOT NULL AND as_of IS NOT NULL));
GRANT UPDATE (scenario_id, as_of) ON ledger.namespaces TO ledger_app;

CREATE FUNCTION ledger.namespace_scenario_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.scenario_id IS NOT NULL AND NEW.scenario_id IS DISTINCT FROM OLD.scenario_id THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'namespace scenario_id is write-once (ADR-015)';
    END IF;
    IF OLD.as_of IS NOT NULL AND NEW.as_of IS DISTINCT FROM OLD.as_of THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'namespace as_of is write-once (ADR-015)';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER namespaces_scenario_guard BEFORE UPDATE ON ledger.namespaces
    FOR EACH ROW EXECUTE FUNCTION ledger.namespace_scenario_guard();
