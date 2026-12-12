package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.Optional;
import java.util.UUID;

/**
 * OM-11 (ADR-021, ADR-011): maker-checker inside the commit transaction. Full only (ADR-014); every pre-commit check
 * has already passed when these run, so nothing invalid is queued for a human.
 */
public interface Approvals {
    /** Policy asked for review (gateway header), or ADR-014 always holds this type in full. */
    boolean required(ActionContext c, boolean policyAskedForReview);

    /** An APPROVED, unexpired, unused approval of this run for exactly this action digest. */
    Optional<UUID> usable(ActionContext c);

    /** Holds the action: a PENDING request + its REVIEW_REQUIRED receipt (or the stored one, if already pending). */
    ObjectNode hold(ActionContext c, UUID policyDecisionId, String policyBundleHash);

    /** Marks the approval used by this commit (single use); in the commit transaction. */
    void consume(ActionContext c, UUID approvalId);
}
