package com.secondline.ledger.approvals;

/**
 * Who decided an approval (ADR-014 Addendum C, review #98). Set by the ledger from the route that took the decision,
 * never from the request body. HUMAN = the reviewer realm (OM-20); SCRIPTED = the operator-realm admin route used by
 * the harness, only with {@code ledger.approvals.scripted-checker.enabled}. Stored per decision so a run's
 * maker-checker is reported as SCRIPTED whenever any of its approvals was.
 */
public enum CheckerKind {
    HUMAN,
    SCRIPTED
}
