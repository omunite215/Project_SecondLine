package com.secondline.ledger.actions;

import com.secondline.contracts.generated.ActionType;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.util.Map;
import java.util.Set;

/**
 * OM-08 §8 step 5 (I6; ADR-017 B1–B8 rows): which action types the CLAIMED cause permits. Escalation-mandatory causes
 * (CASH_SHORTFALL, SSI_MISMATCH) allow only ESCALATE (plan D4: the ledger never learns the true cause). ESCALATE is
 * always allowed. A RESOLVED or ESCALATED break is final: STATE_CONFLICT. ADJUSTMENT's purpose↔cause pairing lives in
 * {@link AdjustmentValidator}.
 */
public final class CauseRules {
    private CauseRules() {}

    static final Set<String> ESCALATE_ONLY = Set.of("CASH_SHORTFALL", "SSI_MISMATCH");

    /** Claimed causes under which each mutating / classifying type may be proposed. */
    static final Map<ActionType, Set<String>> PERMITTED = Map.of(
            ActionType.CLASSIFY, Set.of("CUTOFF_TIMING", "PARTIAL_SETTLEMENT"),
            ActionType.BOOKING_CORRECTION, Set.of("QUANTITY_MISMATCH", "PRICE_MISMATCH", "MISSING_TRADE", "DUPLICATE_TRADE"),
            ActionType.CORPORATE_ACTION, Set.of("CORPORATE_ACTION_SPLIT", "CORPORATE_ACTION_OTHER"),
            ActionType.ADJUSTMENT, Set.of("ROUNDING_DIFFERENCE", "FX_RATE_SOURCE"));

    public static void check(ActionType type, String reasonCode, BreakRow brk) {
        if ("RESOLVED".equals(brk.status()) || "ESCALATED".equals(brk.status())) {
            throw new LedgerException(ErrorCode.STATE_CONFLICT, "the break is " + brk.status() + " and takes no further action");
        }
        if (type == ActionType.ESCALATE) return;
        if (ESCALATE_ONLY.contains(reasonCode)) {
            throw new LedgerException(ErrorCode.POLICY_DENIED, "the claimed cause requires escalation");
        }
        if (!PERMITTED.get(type).contains(reasonCode)) {
            throw new LedgerException(ErrorCode.POLICY_DENIED, "the claimed cause does not permit this action");
        }
    }
}
