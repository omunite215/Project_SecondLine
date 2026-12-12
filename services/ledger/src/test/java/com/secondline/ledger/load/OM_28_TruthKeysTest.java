package com.secondline.ledger.load;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.Locale;
import org.junit.jupiter.api.Test;

/**
 * OM-28 §9 §15 (REQ-006 T-SEC-06): the ledger recognises every truth key from the shipped digests alone; the truth
 * schema itself is not on its classpath.
 */
class OM_28_TruthKeysTest {
    static final TruthKeys KEYS = TruthKeys.load();

    @Test
    void OM_28_truthSchemaIsNotOnTheLedgerClasspath() {
        ClassLoader cl = OM_28_TruthKeysTest.class.getClassLoader();
        assertThat(cl.getResource("contracts/scenario/truth.schema.json")).isNull();
        assertThat(cl.getResource("contracts/scenario/run_manifest.schema.json")).isNull();
        assertThat(cl.getResource("contracts/denylist/truth-keys.sha256")).isNotNull();
    }

    @Test
    void OM_28_everyTruthKeyIsRecognisedFromDigests() {
        assertThat(TruthKeyNames.fromSchemas()).hasSizeGreaterThan(5).allSatisfy(k -> {
            assertThat(KEYS.contains(k)).as(k).isTrue();
            assertThat(KEYS.contains(k.toUpperCase(Locale.ROOT))).as(k + " upper-case").isTrue();
        });
    }

    @Test
    void OM_28_sharedVisibleNamesAreNotTruthKeys() {
        for (String k : new String[] {"break_id", "breaks", "isin", "currency", "account", "scenario_id", "trades"}) {
            assertThat(KEYS.contains(k)).as(k).isFalse();
        }
    }
}
