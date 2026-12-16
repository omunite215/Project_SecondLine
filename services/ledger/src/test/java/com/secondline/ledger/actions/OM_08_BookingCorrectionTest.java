package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.exec;
import static com.secondline.ledger.LedgerDb.query;
import static com.secondline.ledger.LedgerDb.superuser;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import com.secondline.ledger.domain.Isin;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-08 Task 5 (domain.md B2, ADR-016): a booking correction fully reverses the trade's live cash and securities
 * entries and rebooks them at the corrected quantity / price (consideration = qty × price, HALF_EVEN once per trade).
 * History keeps the original. In full it needs a checker's approval (OM-11), so it commits only in off/monitor today.
 */
class OM_08_BookingCorrectionTest {
    static final String BRK = "brk_0000F001"; // trd_0000B001: BUY 300 @ 12.3456 USD, XS0000000012, SETTLED

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static ObjectNode correction(UUID run, String qty, String price) {
        ObjectNode a = OM_08_ExecutorTest.escalate(run, BRK, 0).put("type", "BOOKING_CORRECTION").put("reason_code", "QUANTITY_MISMATCH");
        a.putObject("parameters").put("trade_id", "trd_0000B001").put("isin", "XS0000000012")
                .put("corrected_quantity", qty).put("corrected_price", price);
        a.putArray("evidence_refs").add(Contracts.MAPPER.createObjectNode().put("record_id", "evd_0000E002").put("version", 2))
                .add(Contracts.MAPPER.createObjectNode().put("record_id", "evd_0000E004").put("version", 1))
                .add(Contracts.MAPPER.createObjectNode().put("record_id", "trd_0000B001").put("version", 1));
        return a;
    }

    @Test
    void OM_08_correctionReversesAndRebooksBothLedgers() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        UUID ns = nr[0];
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, correction(nr[1], "290", "12.3456").toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        String tx = OM_05_DecisionLogTest.json(r).get("ledger_transaction_id").asText();

        // cash: the original SETTLEMENT is reversed in full, and one new entry books 290 × 12.3456 = 3580.224 → 3580.22
        assertThat(query(app(), "SELECT string_agg(entry_type || ':' || (reverses_entry_id IS NOT NULL), ',' ORDER BY posted_at, entry_type)"
                + " FROM ledger.journal_headers WHERE ns = ? AND trade_id = 'trd_0000B001'", ns))
                .isEqualTo("SETTLEMENT:false,REVERSAL:true,SETTLEMENT:false");
        assertThat(query(app(), "SELECT string_agg(account_code || ':' || side || ':' || amount, ',' ORDER BY line_no)"
                + " FROM ledger.journal_lines WHERE ns = ? AND entry_id = ?::uuid", ns, tx)).isEqualTo("1300:D:3580.22,1110:C:3580.22");

        // securities: reversal + rebook at 290; the stored position equals a full recompute
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.securities_entries WHERE ns = ? AND trade_id = 'trd_0000B001'"
                + " AND entry_type = 'REVERSAL'", ns)).isEqualTo("1");
        Isin isin = new Isin("XS0000000012");
        assertThat(Services.positions().stored(ns, isin)).isEqualTo(Services.positions().recompute(ns).get(isin));
        assertThat(query(app(), "SELECT settled_qty::text FROM ledger.positions WHERE ns = ? AND isin = 'XS0000000012'", ns)).isEqualTo("290");
        assertThat(query(app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK)).isEqualTo("RESOLVED");
    }

    @Test
    void OM_08_correctionToZeroOnlyReverses() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], correction(nr[1], "0", "12.3456").toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        assertThat(query(app(), "SELECT string_agg(entry_type, ',' ORDER BY posted_at, entry_type) FROM ledger.journal_headers"
                + " WHERE ns = ? AND trade_id = 'trd_0000B001'", nr[0])).isEqualTo("SETTLEMENT,REVERSAL");
        assertThat(query(app(), "SELECT settled_qty::text FROM ledger.positions WHERE ns = ? AND isin = 'XS0000000012'", nr[0])).isEqualTo("0");
    }

    @Test
    void OM_08_correctionInFullNeedsApproval() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "full");
        UUID ns = nr[0];
        exec(superuser(), "INSERT INTO ledger.evidence_records (ns, id, version, kind, fields, observed_at, source_system, text) VALUES"
                + " (?, 'evd_0000E002', 2, 'BROKER_CONFIRM', '{\"quantity\":\"290\",\"price\":\"12.3456\",\"gross\":\"3580.22\"}'::jsonb, now(), 'broker', 'x'),"
                + " (?, 'evd_0000E004', 1, 'CUSTODIAN_STATEMENT', '{\"quantity\":\"290\"}'::jsonb, now(), 'custodian', 'x')", ns, ns);
        exec(superuser(), "INSERT INTO ledger.break_evidence (ns, break_id, record_id) VALUES (?, ?, 'evd_0000E004')", ns, BRK);
        String journals = query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns);
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, correction(nr[1], "290", "12.3456").toString());
        // OM-11 (ADR-021): held for a checker — 202 + approval_id, nothing executed
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(202);
        assertThat(OM_05_DecisionLogTest.json(r).get("decision").asText()).isEqualTo("REVIEW_REQUIRED");
        assertThat(OM_05_DecisionLogTest.json(r).hasNonNull("approval_id")).isTrue();
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns)).isEqualTo(journals);
        assertThat(query(app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK)).isEqualTo("OPEN");
    }

    /**
     * KG-17 pilot (2026-12-16): in off (and monitor) the domain validators don't run, so a model-invented trade_id
     * reached the handler, whose lookup threw EmptyResultDataAccessException: the catch-all answered 503
     * RETRYABLE_UNAVAILABLE, the agent retried, and the unit became FAILED_INFRA. A trade that doesn't exist can't be
     * corrected in any arm: typed 422 DOMAIN_INVALID, nothing written, the break still OPEN.
     */
    @Test
    void OM_08_KG_17_correctionOfAnUnbookedTradeIsDomainInvalidInEveryArm() throws Exception {
        for (String controls : new String[] {"off", "monitor"}) {
            UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), controls);
            UUID ns = nr[0];
            ObjectNode a = correction(nr[1], "0", "100.1813");
            ((ObjectNode) a.get("parameters")).put("trade_id", "trd_NOTBOOKED01");
            String journals = query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns);
            MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, a.toString());
            assertThat(r.getResponse().getStatus()).as(controls + ": " + r.getResponse().getContentAsString()).isEqualTo(422);
            assertThat(OM_08_ExecutorTest.code(r)).isEqualTo("DOMAIN_INVALID");
            assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns)).isEqualTo(journals);
            assertThat(query(app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK)).isEqualTo("OPEN");
        }
    }
}
