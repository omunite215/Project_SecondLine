-- OM-34 (§8, §11 I9, ADR-024): every cash / securities entry an action posts carries that action's id, so the supervisor
-- can read all lines of one action (a BookingCorrection posts several). committed_version cannot group them: concurrent
-- actions on two breaks of one ns may share it. Stamped by the existing BEFORE INSERT trigger from a TRANSACTION-LOCAL
-- setting the executor sets (set_config(..., true)); loader and other postings have no setting → NULL. Never updated
-- (the immutability triggers already forbid UPDATE on these tables).
ALTER TABLE ledger.journal_headers ADD COLUMN action_id uuid NULL;
ALTER TABLE ledger.securities_entries ADD COLUMN action_id uuid NULL;
CREATE INDEX journal_headers_action ON ledger.journal_headers (ns, action_id) WHERE action_id IS NOT NULL;
CREATE INDEX securities_entries_action ON ledger.securities_entries (ns, action_id) WHERE action_id IS NOT NULL;

CREATE OR REPLACE FUNCTION ledger.stamp_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Unknown ns → 0, so the (ns) foreign key still rejects the row with its usual error (mapped to DOMAIN_INVALID).
    NEW.committed_version := coalesce((SELECT state_version FROM ledger.namespaces WHERE ns = NEW.ns), 0);
    -- The trigger owns the column: a client-supplied value is overwritten. A malformed setting fails the insert.
    NEW.action_id := nullif(current_setting('ledger.action_id', true), '')::uuid;
    RETURN NEW;
END $$;
