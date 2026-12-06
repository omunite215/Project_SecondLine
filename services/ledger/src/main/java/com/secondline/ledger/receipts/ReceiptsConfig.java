package com.secondline.ledger.receipts;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * OM-14 (ADR-018, D3): the receipt signing key is an Ed25519 JWK at {@code SL_RECEIPT_SIGNING_JWK_PATH} (ADR-018 name SL_RECEIPT_SIGNING_KEY also read), outside the repo.
 * Unset or unusable = no start (as OM-07's keys). Not loaded by the one-shot migrator (profile migrate, no web).
 */
@Configuration
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
public class ReceiptsConfig {
    @Bean
    ReceiptSigner receiptSigner(@Value("${ledger.receipts.signing-key-path:}") String path,
                                @Value("${ledger.receipts.allow-test-key:false}") boolean allowTestKey) {
        if (path == null || path.isBlank()) {
            throw new IllegalStateException("ledger.receipts.signing-key-path (SL_RECEIPT_SIGNING_JWK_PATH) is not set: receipts must be signable (ADR-018)");
        }
        try {
            return ReceiptSigner.fromJwk(Files.readString(Path.of(path)), allowTestKey);
        } catch (IOException e) {
            throw new IllegalStateException("cannot read the receipt signing key file");
        }
    }

    @Bean
    CheckpointWriter checkpointWriter(JdbcClient jdbc, ReceiptSigner signer, @Value("${ledger.receipts.anchor-dir:}") String anchorDir) {
        return new CheckpointWriter(jdbc, signer, anchorDir == null || anchorDir.isBlank() ? null : Path.of(anchorDir));
    }

    @Bean
    ReceiptPolicy receiptPolicy(ReceiptSigner signer, CheckpointWriter checkpoints,
                                @Value("${ledger.receipts.sign-each:false}") boolean signEach,
                                @Value("${ledger.receipts.checkpoint-every:50}") int every) {
        return new ReceiptPolicy(signer, signEach, every, checkpoints);
    }
}
