package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.Optional;

/**
 * OM-09 (§8 step 6, §9, I8, ADR-011): dedupe by (actor scope, operation, idempotency_key) + the action digest. Both
 * calls run inside the executor's commit transaction, with the break locked FOR UPDATE.
 */
public interface IdempotencyGuard {
    /** The stored receipt if this key already committed this digest; IDEMPOTENCY_CONFLICT if it committed another. */
    Optional<ObjectNode> replay(ActionContext c);

    /** Records the committed action's receipt under its key; a concurrent winner on the same key ⇒ IDEMPOTENCY_CONFLICT. */
    void remember(ActionContext c, ObjectNode receipt);

    /** For tests that exercise the executor without dedupe. */
    IdempotencyGuard PASS_THROUGH = new IdempotencyGuard() {
        public Optional<ObjectNode> replay(ActionContext c) {
            return Optional.empty();
        }

        public void remember(ActionContext c, ObjectNode receipt) {}
    };
}
