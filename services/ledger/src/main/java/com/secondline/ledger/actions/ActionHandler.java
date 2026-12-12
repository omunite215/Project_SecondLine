package com.secondline.ledger.actions;

import java.util.UUID;

/** Applies one action type's domain change (only through the posting services) and names the break's next status. */
public interface ActionHandler {
    record Result(UUID ledgerTransactionId, String newStatus) {}

    Result apply(ActionContext c);
}
