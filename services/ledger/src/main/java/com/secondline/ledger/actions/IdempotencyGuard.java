package com.secondline.ledger.actions;

/** OM-09 hook: dedupe by (actor scope, operation, idempotency_key) + payload digest. Pass-through until OM-09. */
public interface IdempotencyGuard {
    void check(ActionContext c);

    IdempotencyGuard PASS_THROUGH = c -> {};
}
