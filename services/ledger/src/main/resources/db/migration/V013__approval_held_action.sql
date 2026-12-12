-- OM-21 (§17, SEC-10): the checker sees what it approves. held_action = exactly the ADR-011 digest fields of the held
-- action (JCS; re-digests to action_digest). Never agent_explanation (untrusted narrative, C6). NULL for older holds.
-- approval_requests stays immutable (V010 trigger): the column is written once, at INSERT.
ALTER TABLE ledger.approval_requests ADD COLUMN held_action jsonb
    CHECK (held_action IS NULL OR (jsonb_typeof(held_action) = 'object' AND NOT held_action ? 'agent_explanation'));
