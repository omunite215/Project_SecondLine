package com.secondline.ledger.receipts;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

/**
 * OM-14 / ADR-018: a signed checkpoint of a run's receipt chain ({count, last_receipt_hash}), stored immutably in
 * ledger.receipt_checkpoints (the FK binds it to that exact receipt) and, with an anchor dir, written after commit to
 * {@code <dir>/<run_id>/<count>.json} so its digest can live outside the ledger (git-committed with the campaign).
 * Callers hold the run's receipt lock (ReceiptWriter) or take it here, so the head can't move underneath.
 */
public class CheckpointWriter {
    private static final Logger log = LoggerFactory.getLogger(CheckpointWriter.class);
    private final JdbcClient jdbc;
    private final ReceiptSigner signer;
    private final Path anchorDir;

    public CheckpointWriter(JdbcClient jdbc, ReceiptSigner signer, Path anchorDir) {
        this.jdbc = jdbc;
        this.signer = signer;
        this.anchorDir = anchorDir;
    }

    public ReceiptSigner signer() {
        return signer;
    }

    /** At run end (or on demand): a checkpoint of the run's current head; the existing one if the head hasn't moved. */
    public ObjectNode ofHead(UUID ns, UUID runId, Instant at) {
        jdbc.sql("SELECT 1 FROM (SELECT pg_advisory_xact_lock(hashtextextended(?, 8))) l").param(runId.toString()).query(Integer.class).single();
        Object[] head = jdbc.sql("SELECT seq, receipt_hash FROM ledger.receipts WHERE ns = ? AND run_id = ? ORDER BY seq DESC LIMIT 1")
                .params(ns, runId).query((rs, i) -> new Object[] {rs.getInt(1), rs.getString(2)}).optional()
                .orElseThrow(() -> new LedgerException(ErrorCode.DOMAIN_INVALID, "the run has no receipts to checkpoint"));
        return at(ns, runId, (int) head[0], (String) head[1], at);
    }

    /** The checkpoint for receipt {@code count} of the run (idempotent per count). */
    public ObjectNode at(UUID ns, UUID runId, int count, String lastReceiptHash, Instant at) {
        var existing = jdbc.sql("SELECT checkpoint FROM ledger.receipt_checkpoints WHERE ns = ? AND run_id = ? AND count = ?")
                .params(ns, runId, count).query(String.class).optional();
        if (existing.isPresent()) return (ObjectNode) CanonicalJson.parse(existing.get());
        ObjectNode cp = Contracts.MAPPER.createObjectNode()
                .put("checkpoint_version", "1.0")
                .put("chain_scope", runId.toString())
                .put("count", count)
                .put("last_receipt_hash", lastReceiptHash)
                .put("issued_at", at.truncatedTo(ChronoUnit.MILLIS).toString())
                .put("signature_key_id", signer.keyId());
        cp.put("signature", signer.sign(Checkpoints.hash(cp)));
        String jcs = CanonicalJson.canonicalize(cp);
        jdbc.sql("""
                        INSERT INTO ledger.receipt_checkpoints (ns, run_id, count, last_receipt_hash, signature_key_id, checkpoint, issued_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""")
                .params(ns, runId, count, lastReceiptHash, signer.keyId(), jcs, java.sql.Timestamp.from(at)).update();
        anchor(runId, count, jcs);
        return cp;
    }

    /** After commit only: a rolled-back checkpoint must not leave an anchor file behind. */
    private void anchor(UUID runId, int count, String jcs) {
        if (anchorDir == null) return;
        Runnable write = () -> {
            try {
                Path dir = anchorDir.resolve(runId.toString());
                Files.createDirectories(dir);
                Files.writeString(dir.resolve(count + ".json"), jcs + "\n", StandardCharsets.UTF_8,
                        StandardOpenOption.CREATE, StandardOpenOption.TRUNCATE_EXISTING, StandardOpenOption.WRITE);
            } catch (IOException e) {
                // The DB row is the checkpoint; the file is its external copy. A miss is loud, never silent.
                log.error("checkpoint anchor not written run_id={} count={}: {}", runId, count, e.getClass().getSimpleName());
            }
        };
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    write.run();
                }
            });
        } else {
            write.run();
        }
    }
}
