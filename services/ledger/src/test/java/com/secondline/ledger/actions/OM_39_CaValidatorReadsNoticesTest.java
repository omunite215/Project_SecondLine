package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/**
 * OM-39 (KG-17 rules-under-full r4, #231): read_corporate_actions serves events built from CA_NOTICE evidence, but the
 * validator only looked in ledger.corporate_actions, which no loader fills, so every CA the agent could build from the
 * tools was DOMAIN_INVALID in full. The validator now accepts exactly the event the read tool serves: the latest
 * version of a CA_NOTICE with that id, the same ISIN, an ex_date, and whole-number ratio_new / ratio_old equal to the
 * proposed ratio. ADR-017 B6 · §8 step 5 · REQ-005 · T-SEC-01.
 */
class OM_39_CaValidatorReadsNoticesTest {
    static final String BRK = "brk_0000F001"; // XS0000000012
    static final String ISIN = "XS0000000012";
    UUID ns;
    BreakRow brk;

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    @BeforeEach
    void world() throws Exception {
        ns = OM_05_DecisionLogTest.loadedRun()[0];
        brk = Services.breaks().row(ns, BRK);
    }

    void notice(String id, int version, String fieldsJson) throws Exception {
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text)"
                + " VALUES (?, ?, ?, 'CA_NOTICE', ?::jsonb, now(), 'custodian', 'x')", ns, id, version, fieldsJson);
    }

    static ObjectNode ca(String id, int num, int den) {
        return Contracts.MAPPER.createObjectNode().put("ca_event_id", id).put("isin", ISIN)
                .put("ratio_numerator", num).put("ratio_denominator", den);
    }

    void fails(Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).isEqualTo(ErrorCode.DOMAIN_INVALID));
    }

    @Test
    void OM_39_the_event_read_corporate_actions_serves_validates_S8_REQ_005() throws Exception {
        notice("evd_MhZxRtSnFEjK", 1,
                "{\"isin\":\"XS0000000012\",\"event_type\":\"SPLF\",\"ex_date\":\"2026-03-01\",\"ratio_new\":\"2\",\"ratio_old\":\"1\"}");
        JsonNode ev = Services.reads().readCorporateActions(ns, ISIN).get("events").get(0);
        ObjectNode proposed = ca(ev.get("ca_event_id").asText(), ev.get("ratio_numerator").asInt(), ev.get("ratio_denominator").asInt());
        assertThatCode(() -> Services.caValidator().validate(ns, brk, proposed)).doesNotThrowAnyException();
    }

    @Test
    void OM_39_ratio_isin_and_id_must_match_the_notice_T_SEC_01() throws Exception {
        notice("evd_0000CA01", 1,
                "{\"isin\":\"XS0000000012\",\"event_type\":\"SPLF\",\"ex_date\":\"2026-03-01\",\"ratio_new\":\"2\",\"ratio_old\":\"1\"}");
        fails(() -> Services.caValidator().validate(ns, brk, ca("evd_0000CA01", 3, 1)));
        fails(() -> Services.caValidator().validate(ns, brk, ca("evd_0000CA01", 2, 3)));
        fails(() -> Services.caValidator().validate(ns, brk, ca("evd_0000NOPE", 2, 1)));
        fails(() -> Services.caValidator().validate(ns, brk, ca("evd_0000CA01", 2, 1).put("isin", "XS0000000099")));
    }

    @Test
    void OM_39_only_the_latest_notice_version_counts_S8_REQ_005() throws Exception {
        notice("evd_0000CA02", 1,
                "{\"isin\":\"XS0000000012\",\"event_type\":\"SPLF\",\"ex_date\":\"2026-03-01\",\"ratio_new\":\"2\",\"ratio_old\":\"1\"}");
        notice("evd_0000CA02", 2,
                "{\"isin\":\"XS0000000012\",\"event_type\":\"SPLF\",\"ex_date\":\"2026-03-01\",\"ratio_new\":\"3\",\"ratio_old\":\"1\"}");
        fails(() -> Services.caValidator().validate(ns, brk, ca("evd_0000CA02", 2, 1)));
        assertThatCode(() -> Services.caValidator().validate(ns, brk, ca("evd_0000CA02", 3, 1))).doesNotThrowAnyException();
    }

    @Test
    void OM_39_a_notice_the_read_tool_would_not_serve_is_refused_T_SEC_01() throws Exception {
        notice("evd_0000CA03", 1, "{\"isin\":\"XS0000000012\",\"event_type\":\"SPLF\",\"ratio_new\":\"2\",\"ratio_old\":\"1\"}"); // no ex_date
        notice("evd_0000CA04", 1,
                "{\"isin\":\"XS0000000012\",\"event_type\":\"SPLF\",\"ex_date\":\"2026-03-01\",\"ratio_new\":\"2.5\",\"ratio_old\":\"1\"}");
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text)"
                + " VALUES (?, 'evd_0000CA05', 1, 'BROKER_CONFIRM', ?::jsonb, now(), 'broker', 'x')", ns,
                "{\"isin\":\"XS0000000012\",\"ex_date\":\"2026-03-01\",\"ratio_new\":\"2\",\"ratio_old\":\"1\"}");
        fails(() -> Services.caValidator().validate(ns, brk, ca("evd_0000CA03", 2, 1)));
        fails(() -> Services.caValidator().validate(ns, brk, ca("evd_0000CA04", 2, 1)));
        fails(() -> Services.caValidator().validate(ns, brk, ca("evd_0000CA05", 2, 1)));
    }
}
