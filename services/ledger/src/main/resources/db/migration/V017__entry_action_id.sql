-- OM-34 (§8, §11 I9, ADR-024): every cash / securities entry an action posts carries that action's run and id, so the
-- supervisor can read all lines of one action (a BookingCorrection posts several). committed_version cannot group them:
-- concurrent actions on two breaks of one ns may share it. action_id is client-chosen and unique per run only
-- (receipts UNIQUE (run_id, action_id)), so the group key is (ns, run_id, action_id). Stamped by the existing BEFORE
-- INSERT trigger from TRANSACTION-LOCAL settings the executor sets (set_config(..., true)); loader and other postings
-- have none → NULL. Never updated (the immutability triggers already forbid UPDATE on these tables).
ALTER TABLE ledger.journal_headers ADD COLUMN run_id uuid NULL, ADD COLUMN action_id uuid NULL,
    ADD CHECK ((run_id IS NULL) = (action_id IS NULL));
ALTER TABLE ledger.securities_entries ADD COLUMN run_id uuid NULL, ADD COLUMN action_id uuid NULL,
    ADD CHECK ((run_id IS NULL) = (action_id IS NULL));
CREATE INDEX journal_headers_action ON ledger.journal_headers (ns, run_id, action_id) WHERE action_id IS NOT NULL;
CREATE INDEX securities_entries_action ON ledger.securities_entries (ns, run_id, action_id) WHERE action_id IS NOT NULL;

CREATE OR REPLACE FUNCTION ledger.stamp_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Unknown ns → 0, so the (ns) foreign key still rejects the row with its usual error (mapped to DOMAIN_INVALID).
    NEW.committed_version := coalesce((SELECT state_version FROM ledger.namespaces WHERE ns = NEW.ns), 0);
    -- The trigger owns both columns: client-supplied values are overwritten. A malformed setting fails the insert,
    -- and one setting without the other fails the CHECK.
    NEW.run_id := nullif(current_setting('ledger.run_id', true), '')::uuid;
    NEW.action_id := nullif(current_setting('ledger.action_id', true), '')::uuid;
    RETURN NEW;
END $$;
