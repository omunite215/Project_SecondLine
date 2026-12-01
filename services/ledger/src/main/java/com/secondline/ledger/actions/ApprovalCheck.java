package com.secondline.ledger.actions;

import com.secondline.contracts.generated.ActionType;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;

/**
 * OM-11 hook: maker-checker bound to the action digest (ADR-011). Until OM-11 there is no approval store, so in full
 * the types ADR-014 holds for approval (BOOKING_CORRECTION, CORPORATE_ACTION) never commit: REVIEW_REQUIRED.
 */
public interface ApprovalCheck {
    void check(ActionContext c);

    ApprovalCheck NONE_YET = c -> {
        ActionType t = c.action().type();
        if (c.full() && (t == ActionType.BOOKING_CORRECTION || t == ActionType.CORPORATE_ACTION)) {
            throw new LedgerException(ErrorCode.REVIEW_REQUIRED, "this action needs a checker's approval");
        }
    };
}
