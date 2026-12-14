-- OM-32 §12 REQ-010 T-EVAL-03 (KG-20 R2): each gateway decision gets the ledger's commit order within its run, so the log
-- is a replayable proposal stream. Dense from 1 per (ns, run_id); assigned on append under a per-run advisory lock
-- (DecisionController), never by the gateway.
ALTER TABLE ledger.policy_decisions ADD COLUMN seq integer;

-- Rows recorded before OM-32: order by when the ledger recorded them, ties by the gateway's time, then the id.
-- policy_decisions is append-only (V006); this one-time backfill of a new derived column is the sanctioned write.
ALTER TABLE ledger.policy_decisions DISABLE TRIGGER policy_decisions_immutable;
UPDATE ledger.policy_decisions d SET seq = o.seq
FROM (SELECT ns, decision_id,
             row_number() OVER (PARTITION BY ns, run_id ORDER BY recorded_at, at, decision_id) AS seq
      FROM ledger.policy_decisions) o
WHERE d.ns = o.ns AND d.decision_id = o.decision_id;
ALTER TABLE ledger.policy_decisions ENABLE TRIGGER policy_decisions_immutable;

ALTER TABLE ledger.policy_decisions ALTER COLUMN seq SET NOT NULL;
ALTER TABLE ledger.policy_decisions ADD CONSTRAINT policy_decisions_seq_positive CHECK (seq >= 1);
ALTER TABLE ledger.policy_decisions ADD CONSTRAINT policy_decisions_run_seq UNIQUE (ns, run_id, seq);
