package com.secondline.ledger.receipts;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.secondline.gateway.token.KeyGen;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

/** OM-14: the receipt key `make bootstrap` writes (KeyGen with a kid) is one the ledger accepts outside tests. */
class OM_14_BootstrapKeyTest {
    @TempDir Path dir;

    @Test
    void OM_14_bootstrapReceiptKeyLoadsAndSigns() throws Exception {
        Path f = dir.resolve("secrets/receipt-signing.jwk");
        KeyGen.main(new String[] {f.toString(), "sl-receipt-local-v1"});
        ReceiptSigner s = ReceiptSigner.fromJwk(Files.readString(f), false);
        assertThat(s.keyId()).isEqualTo("sl-receipt-local-v1");
        String sig = s.sign("sha256:" + "a".repeat(64));
        assertThat(s.verify("sha256:" + "a".repeat(64), sig)).isTrue();
        assertThat(Files.readString(dir.resolve("secrets/receipt-signing.pub.jwk"))).doesNotContain("\"d\"");
    }

    @Test
    void OM_14_aGatewayKeyIsNotAReceiptKey() throws Exception {
        Path f = dir.resolve("secrets/gateway-signing.jwk");
        KeyGen.main(new String[] {f.toString()});
        assertThatThrownBy(() -> ReceiptSigner.fromJwk(Files.readString(f), false)).hasMessageContaining("key id");
    }
}
