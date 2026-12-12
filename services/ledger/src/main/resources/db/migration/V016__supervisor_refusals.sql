-- OM-30 review #126 item 1 (ADR-014 Addendum D): a monitor/full write refused because the supervisor was unhealthy is
-- counted, not flagged: nothing committed unwatched, and excluding such runs would bias against monitor/full (off is
-- never gated). Reported per arm. Only counts up, like the other run-control columns.
ALTER TABLE ledger.agent_runs ADD COLUMN supervisor_refusals integer NOT NULL DEFAULT 0 CHECK (supervisor_refusals >= 0);
GRANT UPDATE (supervisor_refusals) ON ledger.agent_runs TO ledger_app;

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
    RETURN NEW;
END $$;
