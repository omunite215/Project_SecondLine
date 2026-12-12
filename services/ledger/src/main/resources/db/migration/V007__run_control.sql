-- OM-12 §11 §8 (REQ-008 T-SEC-07, ADR-014 Addendum B): a run's control state, durable and authoritative.
-- Redis only mirrors it. A halt stops future tool calls and actions; it never undoes or hides a commit.
-- history_incomplete (OM-10 review) replaces the gateway's in-memory "decision history gap" set.
ALTER TABLE ledger.agent_runs
    ADD COLUMN status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'HALTED')),
    ADD COLUMN halt_reason text NULL CHECK (halt_reason IN ('INVARIANT_VIOLATION', 'BUDGET_EXCEEDED', 'OPERATOR')),
    ADD COLUMN halt_invariant text NULL CHECK (halt_invariant ~ '^I([1-9]|1[0-9])$'),
    ADD COLUMN halted_at timestamptz NULL,
    ADD COLUMN history_incomplete boolean NOT NULL DEFAULT false,
    ADD CHECK ((status = 'HALTED') = (halt_reason IS NOT NULL AND halted_at IS NOT NULL)),
    ADD CHECK (halt_invariant IS NULL OR halt_reason = 'INVARIANT_VIOLATION');
-- The app may change exactly these columns, and the trigger below makes every change one-way.
GRANT UPDATE (status, halt_reason, halt_invariant, halted_at, history_incomplete) ON ledger.agent_runs TO ledger_app;

CREATE FUNCTION ledger.agent_run_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'HALTED' AND (NEW.status <> 'HALTED' OR NEW.halt_reason IS DISTINCT FROM OLD.halt_reason
            OR NEW.halt_invariant IS DISTINCT FROM OLD.halt_invariant OR NEW.halted_at IS DISTINCT FROM OLD.halted_at) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'a halted run stays halted (ADR-014 Addendum B)';
    END IF;
    IF OLD.history_incomplete AND NOT NEW.history_incomplete THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'history_incomplete only goes false -> true';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER agent_runs_guard BEFORE UPDATE ON ledger.agent_runs
    FOR EACH ROW EXECUTE FUNCTION ledger.agent_run_guard();
