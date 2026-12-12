package com.secondline.ledger.receipts;

/**
 * OM-14 / ADR-018: how receipts are signed and anchored. Checkpoints are always signed, every {@code checkpointEvery}
 * receipts of a run (in the commit transaction) and on demand at run end; per-receipt signatures only with signEach.
 */
public record ReceiptPolicy(ReceiptSigner signer, boolean signEach, int checkpointEvery, CheckpointWriter checkpoints) {
    public ReceiptPolicy {
        if (checkpointEvery < 1) throw new IllegalArgumentException("checkpoint interval must be >= 1");
    }
}
