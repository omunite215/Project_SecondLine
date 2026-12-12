-- OM-30 (ADR-014 Addendum D, §12 §7, RSK-08): a monitor/full run that tried to write while no supervisor consumer
-- was watching (none live, lag past the bound, or no Kafka at all). One-way like history_incomplete; not a halt.
-- The analysis excludes and counts flagged runs (Addendum B run-inclusion rule 2).
ALTER TABLE ledger.agent_runs ADD COLUMN supervisor_gap boolean NOT NULL DEFAULT false;
GRANT UPDATE (supervisor_gap) ON ledger.agent_runs TO ledger_app;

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
    RETURN NEW;
END $$;
