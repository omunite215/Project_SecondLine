package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import com.secondline.ledger.domain.Isin;
import com.secondline.ledger.domain.Quantity;
import com.secondline.ledger.domain.SecuritiesAccount;
import com.secondline.ledger.journal.SecuritiesEntry;
import com.secondline.ledger.journal.SecuritiesLine;
import com.secondline.ledger.journal.Side;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-08 Task 6 (domain.md B6, ADR-016, ADR-017 B6): CORPORATE_ACTION scales every S100 / S200 balance of the ISIN by
 * the ratio against S900, in whole shares; a live CORPORATE_ACTION entry the bank already booked on the ISIN (the
 * factory's wrong_entitlement variant) is reversed first, so history keeps it. Cost basis does not move. A fractional
 * entitlement is DOMAIN_INVALID with nothing written: cash in lieu needs a price that neither the parameters nor the
 * CA notice carry (gap recorded in docs/plans/OM-08.md). Runs in off: the validator is covered in
 * OM_08_CorrectionAndCaTest and approval (always required in full, ADR-014) by OM-11.
 */
class OM_08_CorporateActionTest {
    static final String BRK = "brk_0000F001";
    static final Isin ISIN = new Isin("XS0000000012"); // trd_0000B001: BUY 300, SETTLED → S100 = 300

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static ObjectNode ca(UUID run, int num, int den) {
        ObjectNode a = OM_08_ExecutorTest.escalate(run, BRK, 0).put("type", "CORPORATE_ACTION").put("reason_code", "CORPORATE_ACTION_SPLIT");
        a.putObject("parameters").put("ca_event_id", "cae_0000A001").put("isin", ISIN.value())
                .put("ratio_numerator", num).put("ratio_denominator", den);
        a.putArray("evidence_refs").addObject().put("record_id", "evd_0000E001").put("version", 1); // schema: ≥ 1; I3 is full-only
        return a;
    }

    static String settled(UUID ns) throws Exception {
        return query(app(), "SELECT settled_qty::text || '/' || trading_qty::text FROM ledger.positions WHERE ns = ? AND isin = ?", ns, ISIN.value());
    }

    @Test
    void OM_08_caAppliesToEveryPositionInTheIsin() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        UUID ns = nr[0];
        String cash = query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns);
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, ca(nr[1], 3, 2).toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        String tx = OM_05_DecisionLogTest.json(r).get("ledger_transaction_id").asText();

        assertThat(query(app(), "SELECT string_agg(account_code || ':' || side || ':' || quantity, ',' ORDER BY line_no)"
                + " FROM ledger.securities_lines WHERE ns = ? AND entry_id = ?::uuid", ns, tx)).isEqualTo("S100:D:150,S900:C:150");
        // D7(e): off skips I3, and the receipt says so instead of claiming VALID
        assertThat(OM_05_DecisionLogTest.json(r).get("evidence_validation").asText()).isEqualTo("NOT_CHECKED");
        assertThat(com.secondline.contracts.SchemaRegistry.load().validate("receipts/decision_receipt.schema.json", OM_05_DecisionLogTest.json(r))).isEmpty();
        // D7(b): the event names the action and carries the posting's transaction id
        com.fasterxml.jackson.databind.JsonNode env = com.secondline.contracts.CanonicalJson.parse(
                query(app(), "SELECT envelope FROM ledger.outbox_events WHERE ns = ?", ns));
        assertThat(env.get("event_type").asText()).isEqualTo("ledger.corporate_action_applied");
        assertThat(env.get("transaction_id").asText()).isEqualTo(tx);
        assertThat(query(app(), "SELECT entry_type FROM ledger.securities_entries WHERE ns = ? AND entry_id = ?::uuid", ns, tx))
                .isEqualTo("CORPORATE_ACTION");
        assertThat(settled(ns)).isEqualTo("450/450");
        assertThat(Services.positions().stored(ns, ISIN)).isEqualTo(Services.positions().recompute(ns).get(ISIN));
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ?", ns)).as("cost basis unchanged").isEqualTo(cash);
        assertThat(query(app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK)).isEqualTo("RESOLVED");
    }

    @Test
    void OM_08_caReversesTheBanksWrongEntitlementFirst() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        UUID ns = nr[0];
        // the bank applied 2-for-1 instead of 3-for-2: +300 into custody
        UUID wrong = Services.securities().post(new SecuritiesEntry(ns, "CORPORATE_ACTION", LocalDate.parse("2026-03-02"), List.of(
                new SecuritiesLine(SecuritiesAccount.CUSTODY, Side.D, ISIN, Quantity.of("300")),
                new SecuritiesLine(SecuritiesAccount.STREET, Side.C, ISIN, Quantity.of("300")))));
        assertThat(settled(ns)).isEqualTo("600/600");

        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, ca(nr[1], 3, 2).toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.securities_entries WHERE ns = ? AND reverses_entry_id = ?", ns, wrong))
                .isEqualTo("1");
        assertThat(settled(ns)).isEqualTo("450/450");
        assertThat(Services.positions().stored(ns, ISIN)).isEqualTo(Services.positions().recompute(ns).get(ISIN));
    }

    @Test
    void OM_08_reverseSplitMovesSharesBackToStreet() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], ca(nr[1], 1, 3).toString());
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        String tx = OM_05_DecisionLogTest.json(r).get("ledger_transaction_id").asText();
        assertThat(query(app(), "SELECT string_agg(account_code || ':' || side || ':' || quantity, ',' ORDER BY line_no)"
                + " FROM ledger.securities_lines WHERE ns = ? AND entry_id = ?::uuid", nr[0], tx)).isEqualTo("S100:C:200,S900:D:200");
        assertThat(settled(nr[0])).isEqualTo("100/100");
    }

    @Test
    void OM_08_fractionalEntitlementIsDomainInvalidAndWritesNothing() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        UUID ns = nr[0];
        String entries = query(app(), "SELECT count(*)::text FROM ledger.securities_entries WHERE ns = ?", ns);
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), ns, ca(nr[1], 7, 8).toString()); // 300 × 7/8 = 262.5
        assertThat(OM_08_ExecutorTest.code(r)).as(r.getResponse().getContentAsString()).isEqualTo("DOMAIN_INVALID");
        assertThat(query(app(), "SELECT count(*)::text FROM ledger.securities_entries WHERE ns = ?", ns)).isEqualTo(entries);
        assertThat(settled(ns)).isEqualTo("300/300");
        assertThat(query(app(), "SELECT status FROM ledger.breaks WHERE ns = ? AND id = ?", ns, BRK)).isEqualTo("OPEN");
    }

    @Test
    void OM_08_caOnAnIsinWithNoPositionIsDomainInvalid() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        ObjectNode a = ca(nr[1], 2, 1);
        ((ObjectNode) a.get("parameters")).put("isin", "XS0000000020");
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], a.toString());
        assertThat(OM_08_ExecutorTest.code(r)).as(r.getResponse().getContentAsString()).isEqualTo("DOMAIN_INVALID");
    }

    /** Security review: the validator must not see a wrapped int while the handler applies the full long. */
    @Test
    void OM_08_ratioOutsideIntRangeIsDomainInvalid() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.minimal(), "off");
        ObjectNode a = ca(nr[1], 2, 1);
        ((ObjectNode) a.get("parameters")).put("ratio_numerator", 4_294_967_298L); // (int) == 2
        MvcResult r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], a.toString());
        assertThat(OM_08_ExecutorTest.code(r)).as(r.getResponse().getContentAsString()).isEqualTo("DOMAIN_INVALID");
        assertThat(settled(nr[0])).isEqualTo("300/300");
        assertThat(CorporateActionValidator.ratioPart(a.get("parameters"), "ratio_denominator")).isEqualTo(1);
        org.assertj.core.api.Assertions.assertThatThrownBy(() -> CorporateActionValidator.ratioPart(a.get("parameters"), "ratio_numerator"))
                .isInstanceOf(com.secondline.ledger.LedgerException.class);
    }
}
