package com.secondline.ledger.load;

import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.stream.Collectors;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;

/** OM-28 golden rule 7: a missing, empty, malformed or truncated digest list stops the ledger, never weakens BundleGuard. */
class OM_28_TruthKeysParseTest {
    static String digests(int n) {
        return IntStream.range(0, n).mapToObj(i -> TruthKeys.sha256("k" + i)).collect(Collectors.joining("\n"));
    }

    static TruthKeys parse(String text) {
        return TruthKeys.load(new ByteArrayInputStream(text.getBytes(StandardCharsets.US_ASCII)));
    }

    @Test
    void OM_28_missingResourceFailsClosed() {
        assertThatThrownBy(() -> TruthKeys.load(null)).isInstanceOf(IllegalStateException.class);
    }

    @Test
    void OM_28_emptyListFailsClosed() {
        assertThatThrownBy(() -> parse("\n\n")).isInstanceOf(IllegalStateException.class);
    }

    @Test
    void OM_28_malformedLineFailsClosed() {
        assertThatThrownBy(() -> parse(digests(TruthKeys.MIN_DIGESTS) + "\nnot-a-digest"))
                .isInstanceOf(IllegalStateException.class);
        assertThatThrownBy(() -> parse(digests(TruthKeys.MIN_DIGESTS).toUpperCase()))
                .isInstanceOf(IllegalStateException.class);
    }

    @Test
    void OM_28_truncatedListFailsClosed() {
        assertThatThrownBy(() -> parse(digests(TruthKeys.MIN_DIGESTS - 1))).isInstanceOf(IllegalStateException.class);
    }
}
