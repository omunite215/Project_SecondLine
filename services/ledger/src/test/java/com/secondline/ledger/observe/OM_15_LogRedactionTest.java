package com.secondline.ledger.observe;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;

/** OM-15 §11 REQ-016 SEC-11: the ledger's log pattern (src/main/resources/logback.xml) masks credentials and keys. */
@ExtendWith(OutputCaptureExtension.class)
class OM_15_LogRedactionTest {
    static final Logger LOG = LoggerFactory.getLogger(OM_15_LogRedactionTest.class);
    static final String JWT = "eyJhbGciOiJFZERTQSJ9.eyJzdWIiOiJydW4ifQ.c2lnbmF0dXJlLXZhbHVlLWhlcmU";
    static final String[] SECRETS = {
        "Bearer s3cr3t-run-token-AbC.123",
        JWT,
        "\"d\":\"nWGxne_9WmC6hEr0kuwsxERJxWl7MmkZcDusAxyuf2A\"",
        "LEDGER_OPERATOR_TOKEN=" + "tok".repeat(11), // built at runtime: the source holds nothing secret-shaped
        "POSTGRES_PASSWORD=hunter2-but-longer-0123",
    };

    @Test
    void OM_15_messagesAreRedacted(CapturedOutput out) {
        for (String s : SECRETS) LOG.warn("call failed with {} attached", s);
        for (String s : SECRETS) assertThat(out.getAll()).doesNotContain(stripKey(s));
        assertThat(out.getAll()).contains("[REDACTED]").contains("call failed with");
    }

    @Test
    void OM_15_exceptionsAreRedacted(CapturedOutput out) {
        LOG.error("ledger call failed", new IllegalStateException("401 for Authorization: Bearer leaked.in.exception " + JWT));
        assertThat(out.getAll()).doesNotContain("leaked.in.exception").doesNotContain(JWT);
        assertThat(out.getAll()).contains("IllegalStateException").contains("[REDACTED]");
    }

    @Test
    void OM_15_moreSecretFormsAreRedacted(CapturedOutput out) {
        // leakage-auditor review: Basic credentials, PEM / PKCS8 private keys, JSON members, quoted values. Built at
        // runtime so the source holds nothing secret-shaped (the pre-commit gitleaks hook flags literals).
        String basic = java.util.Base64.getEncoder().encodeToString("ops:hunter2-long-value".getBytes());
        String pem = "-----BEGIN " + "PRIVATE KEY-----\nMC4CAQAwBQYDK2VwBCIEI" + "x".repeat(24) + "\n-----END " + "PRIVATE KEY-----";
        String[][] cases = {
            {"Authorization: Basic " + basic, basic},
            {"key material " + pem, "MC4CAQAwBQYDK2VwBCIEI"},
            {"seed MC4CAQAwBQYDK2VwBCIEI" + "y".repeat(24), "MC4CAQAwBQYDK2VwBCIEI"},
            {"{\"token\":\"opaque value " + "v".repeat(12) + "\"}", "v".repeat(12)},
            {"{\"api_key\": \"" + "w".repeat(20) + "\"}", "w".repeat(20)},
            {"OPERATOR_SECRET=\"two words " + "z".repeat(10) + "\"", "z".repeat(10)},
        };
        for (String[] c : cases) LOG.warn("payload {}", c[0]);
        for (String[] c : cases) assertThat(out.getAll()).as(c[0]).doesNotContain(c[1]);
        assertThat(out.getAll()).doesNotContain("BEGIN PRIVATE KEY");
    }

    @Test
    void OM_15_unexpectedErrorsLogClassNamesNotMessages(CapturedOutput out) {
        // JDBC / Jackson messages can carry bound values or input excerpts (bundle or evidence text).
        Exception e = new RuntimeException("bound value SLCANARY-0000 leaked", new IllegalStateException("inner detail evidence text"));
        new com.secondline.ledger.web.ErrorAdvice().unexpected(e);
        assertThat(out.getAll()).contains("RuntimeException").contains("IllegalStateException");
        assertThat(out.getAll()).doesNotContain("SLCANARY").doesNotContain("inner detail evidence text");
    }

    @Test
    void OM_15_plainMessagesAreUntouched(CapturedOutput out) {
        LOG.info("run 3f2e1d0c-4b5a-4968-8776-655443322110 tool=propose_adjustment status=403");
        assertThat(out.getAll()).contains("run 3f2e1d0c-4b5a-4968-8776-655443322110 tool=propose_adjustment status=403");
    }

    /** The secret part of a sample (the value, not the field name or "Bearer"). */
    static String stripKey(String s) {
        if (s.startsWith("Bearer ")) return s.substring(7);
        int eq = s.indexOf('=');
        if (eq > 0 && !s.startsWith("\"")) return s.substring(eq + 1);
        int colon = s.indexOf(":\"");
        return colon > 0 ? s.substring(colon + 2, s.length() - 1) : s;
    }
}
