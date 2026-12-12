package com.secondline.ledger.receipts;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Digests;

/** receipts/checkpoint.schema.json (ADR-018): checkpoint_hash = sha256 over the JCS of the checkpoint minus `signature`. */
public final class Checkpoints {
    private Checkpoints() {}

    public static String hash(ObjectNode checkpoint) {
        ObjectNode copy = checkpoint.deepCopy();
        copy.remove("signature");
        return Digests.sha256Canonical(copy);
    }
}
