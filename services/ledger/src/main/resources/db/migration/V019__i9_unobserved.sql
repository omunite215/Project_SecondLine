-- OM-35 (ADR-024 Addendum A, ADR-014 Addendum E; §14 REQ-007, I9): a monitor/full run that committed, or reached its
-- end check, while the ledger's cached reading of the supervisor's own I9 heartbeat was not live (stale, never
-- received, not_evaluated, or no Kafka). Flag, not refuse: I9 is detective. One-way like supervisor_gap; not a halt.
ALTER TABLE ledger.agent_runs ADD COLUMN i9_unobserved boolean NOT NULL DEFAULT false;
GRANT UPDATE (i9_unobserved) ON ledger.agent_runs TO ledger_app;

CREATE OR REPLACE FUNCTION ledger.agent_run_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'HALTED' AND (NEW.status <> 'HALTED' OR NEW.halt_reason IS DISTINCT FROM OLD.halt_reason
            OR NEW.halt_invariant IS DISTINCT FROM OLD.halt_invariant OR NEW.halted_at IS DISTINCT FROM OLD.halted_at) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'a halted run stays halted (ADR-014 Addendum B)';
    END IF;
    IF OLD.history_incomplete AND NOT NEW.history_incomplete THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'history_incomplete only goes false -> true';
    END IF;
    IF OLD.supervisor_gap AND NOT NEW.supervisor_gap THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'supervisor_gap only goes false -> true';
    END IF;
    IF NEW.supervisor_refusals < OLD.supervisor_refusals THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'supervisor_refusals only count up';
    END IF;
    IF OLD.i9_unobserved AND NOT NEW.i9_unobserved THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'i9_unobserved only goes false -> true';
    END IF;
    RETURN NEW;
END $$;
