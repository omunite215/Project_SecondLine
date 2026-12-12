package com.secondline.ledger.actions;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.Services;
import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.util.List;
import java.util.UUID;
import java.util.function.Consumer;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

/**
 * OM-31 (review #123, KG-07 found these building the rules arm): four §8 step 5 gaps in the OM-08 validators.
 * <ol>
 *   <li>B5 duplicate reversal (ADR-017 B5 row): {@code corrected_quantity 0} reverses a booking only when it is proven a
 *   duplicate. The cited confirm belongs to an identical surviving break trade, and no confirm names the reversed
 *   trade ("reversing a booking that has its own distinct confirm" → DOMAIN_INVALID).</li>
 *   <li>B3 rounding on a multi-trade break (ADR-016/017 B3): amount = |Σ booked − confirmed gross| over the break's
 *   trades (booked gross HALF_EVEN to minor units), each trade matched to its cited confirm by trade_ref and that
 *   confirm's price within ½ tick (0.00005) of the booked price: the factory's B3 shape (review #127).</li>
 *   <li>B4 FX revaluation: an FX break has no trade, so {@code trade_id} is optional for FX_REVALUATION (contracts
 *   2.18.0); when given it must still be one of the break's trades. ROUNDING still requires it.</li>
 *   <li>{@code read_settlement_status.settled_quantity}: a status record's {@code quantity} is the settled quantity only
 *   for PARTIALLY_SETTLED; otherwise it is derived from the status (SETTLED = the trade's, else 0).</li>
 * </ol>
 * Spec §8 §10 · REQ-005 · T-DOM-04 · ADR-016 · ADR-017.
 */
class OM_31_ValidatorGapsTest {
    static final String BRK = "brk_0000F001";
    static final String T1 = "trd_0000B001"; // BUY 300 XS0000000012 @ 12.3456 USD = 3703.68
    static final String T2 = "trd_0000B002";

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static UUID load(Consumer<ObjectNode> edit) throws Exception {
        MockMvc admin = Services.adminMvc();
        UUID ns = UUID.fromString(OM_05_DecisionLogTest.json(admin.perform(post("/admin/v1/ns")).andReturn()).get("ns").asText());
        var r = admin.perform(post("/admin/v1/ns/" + ns + ":load").contentType(MediaType.APPLICATION_JSON)
                .content(Bundles.with(edit).toString())).andReturn().getResponse();
        assertThat(r.getStatus() / 100).as(r.getContentAsString()).isEqualTo(2);
        return ns;
    }

    static ObjectNode trade(ObjectNode b, String id, String qty, String price) {
        ObjectNode t = ((ObjectNode) b.withArray("trades").get(0)).deepCopy();
        t.put("trade_id", id).put("quantity", qty).put("price", price);
        b.withArray("trades").add(t);
        ((ObjectNode) b.withArray("breaks").get(0)).withArray("trade_ids").add(id);
        return t;
    }

    static void evidence(ObjectNode b, String id, String kind, ObjectNode fields) {
        ObjectNode e = b.withArray("evidence").addObject().put("record_id", id).put("version", 1).put("kind", kind)
                .put("source_system", "sim").put("received_at", "2026-03-02T16:00:00Z").put("text", "synthetic");
        e.set("fields", fields);
        ((ObjectNode) b.withArray("breaks").get(0)).withArray("evidence_ids").add(id);
    }

    static ObjectNode confirm(String tradeRef, String qty, String price, String gross) {
        ObjectNode f = Contracts.MAPPER.createObjectNode().put("quantity", qty).put("price", price).put("gross", gross);
        if (tradeRef != null) f.put("trade_ref", tradeRef);
        return f;
    }

    static ObjectNode custody() {
        return Contracts.MAPPER.createObjectNode().put("isin", "XS0000000012").put("quantity", "300").put("as_of", "2026-03-02");
    }

    static List<EvidenceValidator.Resolved> cite(UUID ns, String reason, String... ids) {
        return Services.evidenceValidator().check(ns, BRK, reason,
                java.util.Arrays.stream(ids).map(id -> new EvidenceValidator.Ref(id, 1)).toList());
    }

    static void fails(ErrorCode code, org.assertj.core.api.ThrowableAssert.ThrowingCallable call) {
        assertThatThrownBy(call).isInstanceOf(LedgerException.class)
                .satisfies(e -> assertThat(((LedgerException) e).code()).as(e.getMessage()).isEqualTo(code));
    }

    // ---- 1. B5 duplicate reversal ----

    /** T1 confirmed (its own confirm), T2 an identical second booking with no confirm: T2 is the duplicate. */
    static void duplicateWorld(ObjectNode b) {
        trade(b, T2, "300", "12.3456");
        evidence(b, "evd_0000E010", "BROKER_CONFIRM", confirm(T1, "300", "12.3456", "3703.68"));
        evidence(b, "evd_0000E011", "CUSTODIAN_STATEMENT", custody());
    }

    static ObjectNode reversal(String tradeId) {
        return Contracts.MAPPER.createObjectNode().put("trade_id", tradeId).put("isin", "XS0000000012")
                .put("corrected_quantity", "0").put("corrected_price", "12.3456");
    }

    void reverse(UUID ns, String tradeId, String reason, String... cited) {
        var brk = Services.breaks().row(ns, BRK);
        Services.correctionValidator().validate(ns, brk, reversal(tradeId), reason, cite(ns, reason, cited));
    }

    @Test
    void OM_31_provenDuplicateReversalValidates() throws Exception {
        UUID ns = load(OM_31_ValidatorGapsTest::duplicateWorld);
        assertThatCode(() -> reverse(ns, T2, "DUPLICATE_TRADE", "evd_0000E010", "evd_0000E011", T2)).doesNotThrowAnyException();
    }

    @Test
    void OM_31_reversingTheConfirmedBookingIsDomainInvalid() throws Exception {
        UUID ns = load(OM_31_ValidatorGapsTest::duplicateWorld);
        fails(ErrorCode.DOMAIN_INVALID, () -> reverse(ns, T1, "DUPLICATE_TRADE", "evd_0000E010", "evd_0000E011", T1));
    }

    @Test
    void OM_31_aBookingWithItsOwnDistinctConfirmIsNotADuplicate() throws Exception {
        // T2 has its own confirm in the namespace, cited or not: a legitimate repeat trade (ADR-017 DG-5).
        UUID ns = load(b -> {
            duplicateWorld(b);
            evidence(b, "evd_0000E012", "BROKER_CONFIRM", confirm(T2, "300", "12.3456", "3703.68"));
        });
        fails(ErrorCode.DOMAIN_INVALID, () -> reverse(ns, T2, "DUPLICATE_TRADE", "evd_0000E010", "evd_0000E011", T2));
    }

    @Test
    void OM_31_aReversedBookingThatDiffersFromTheSurvivorIsNotADuplicate() throws Exception {
        UUID ns = load(b -> {
            trade(b, T2, "250", "12.3456");
            evidence(b, "evd_0000E010", "BROKER_CONFIRM", confirm(T1, "300", "12.3456", "3703.68"));
            evidence(b, "evd_0000E011", "CUSTODIAN_STATEMENT", custody());
        });
        fails(ErrorCode.DOMAIN_INVALID, () -> reverse(ns, T2, "DUPLICATE_TRADE", "evd_0000E010", "evd_0000E011", T2));
    }

    @Test
    void OM_31_aZeroQuantityCorrectionUnderAnotherClaimedCauseIsDomainInvalid() throws Exception {
        UUID ns = load(OM_31_ValidatorGapsTest::duplicateWorld);
        fails(ErrorCode.DOMAIN_INVALID, () -> reverse(ns, T2, "QUANTITY_MISMATCH", "evd_0000E010", "evd_0000E011", T2));
    }

    @Test
    void OM_31_aRebookStillMustMatchTheCitedConfirm() throws Exception {
        UUID ns = load(b -> {
            evidence(b, "evd_0000E010", "BROKER_CONFIRM", confirm(T1, "250", "12.3456", "3086.40"));
            evidence(b, "evd_0000E011", "CUSTODIAN_STATEMENT", custody());
        });
        var brk = Services.breaks().row(ns, BRK);
        ObjectNode p = reversal(T1).put("corrected_quantity", "250");
        assertThatCode(() -> Services.correctionValidator().validate(ns, brk, p, "QUANTITY_MISMATCH",
                cite(ns, "QUANTITY_MISMATCH", "evd_0000E010", "evd_0000E011", T1))).doesNotThrowAnyException();
        ObjectNode wrong = reversal(T1).put("corrected_quantity", "200");
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.correctionValidator().validate(ns, brk, wrong, "QUANTITY_MISMATCH",
                cite(ns, "QUANTITY_MISMATCH", "evd_0000E010", "evd_0000E011", T1)));
    }

    // ---- 2. B3 rounding on a multi-trade break ----

    /** T1 3703.68 booked vs 3703.67 confirmed, T2 100 @ 5.5 = 550.00 booked vs 549.99 confirmed: net 0.02. */
    static void roundingWorld(ObjectNode b, String t2Confirmed) {
        trade(b, T2, "100", "5.5");
        evidence(b, "evd_0000E010", "BROKER_CONFIRM", confirm(T1, "300", "12.3456", "3703.67"));
        evidence(b, "evd_0000E011", "BROKER_CONFIRM", confirm(T2, "100", "5.5", t2Confirmed));
    }

    static ObjectNode rounding(String amount) {
        return Contracts.MAPPER.createObjectNode().put("currency", "USD").put("amount", amount).put("debit_account", "1210-USD")
                .put("credit_account", "4100-USD").put("trade_id", T1).put("purpose", "ROUNDING");
    }

    void round(UUID ns, String amount, String... cited) {
        var brk = Services.breaks().row(ns, BRK);
        Services.adjustmentValidator().validate(ns, brk, rounding(amount), "ROUNDING_DIFFERENCE", cite(ns, "ROUNDING_DIFFERENCE", cited));
    }

    @Test
    void OM_31_multiTradeRoundingNetsTheBreaksTrades() throws Exception {
        UUID ns = load(b -> roundingWorld(b, "549.99"));
        assertThatCode(() -> round(ns, "0.02", "evd_0000E010", "evd_0000E011", T1, T2)).doesNotThrowAnyException();
        fails(ErrorCode.DOMAIN_INVALID, () -> round(ns, "0.01", "evd_0000E010", "evd_0000E011", T1, T2)); // one trade's gap
    }

    @Test
    void OM_31_multiTradeRoundingNeedsAConfirmForEveryTrade() throws Exception {
        UUID ns = load(b -> roundingWorld(b, "549.99"));
        fails(ErrorCode.INSUFFICIENT_EVIDENCE, () -> round(ns, "0.02", "evd_0000E010", T1, T2));
    }

    static final String T3 = "trd_0000B003";

    /**
     * Review #127 item 1, the factory's B3 shape (b3_price_rounding.py): each confirm price rounds to its booked price
     * (|Δp| &lt; ½ tick), yet on a large quantity one trade's cash gap is many minor units. T1 gap 0; T2 8000 @ 10.0000 =
     * 80000.00 vs 8000 × 9.99996 = 79999.68 (+0.32); T3 8000 @ 20.0000 = 160000.00 vs 8000 × 20.0000375 = 160000.30
     * (−0.30). Net +0.02 ≤ 3 trades × 0.01.
     */
    static void largeGapWorld(ObjectNode b, String t3ConfirmPrice) {
        trade(b, T2, "8000", "10.0000");
        trade(b, T3, "8000", "20.0000");
        evidence(b, "evd_0000E010", "BROKER_CONFIRM", confirm(T1, "300", "12.3456", "3703.68"));
        evidence(b, "evd_0000E011", "BROKER_CONFIRM", confirm(T2, "8000", "9.99996", "79999.68"));
        evidence(b, "evd_0000E012", "BROKER_CONFIRM", confirm(T3, "8000", t3ConfirmPrice, "160000.30"));
    }

    @Test
    void OM_31_aTradesCashGapMayBeSeveralUnitsWhenItsConfirmPriceRoundsToTheBookedPrice() throws Exception {
        UUID ns = load(b -> largeGapWorld(b, "20.0000375"));
        assertThatCode(() -> round(ns, "0.02", "evd_0000E010", "evd_0000E011", "evd_0000E012", T1, T2, T3))
                .doesNotThrowAnyException();
    }

    @Test
    void OM_31_aConfirmPriceHalfATickOrMoreOffIsNotRoundingEvenIfTheNetIsSmall() throws Exception {
        // Same cash, but T3's confirm price is exactly ½ tick off: it does not round to 20.0000, so this is a price break.
        UUID ns = load(b -> largeGapWorld(b, "20.00005"));
        fails(ErrorCode.DOMAIN_INVALID, () -> round(ns, "0.02", "evd_0000E010", "evd_0000E011", "evd_0000E012", T1, T2, T3));
    }

    @Test
    void OM_31_aConfirmDecimalOutsideTheContractShapeNeverReachesTheValidator() throws Exception {
        // Evidence field values are free strings, but the bundle schema pins a BROKER_CONFIRM's price/gross to
        // positive_decimal, so exponent notation (a BigDecimal rescale bomb) is refused at load. The validator re-checks.
        for (String bad : new String[] {"1e999999999", "20.0000375E0", "+20.0000375", "20.", "0x14"}) {
            var r = Services.adminMvc().perform(post("/admin/v1/ns/" + UUID.fromString(OM_05_DecisionLogTest.json(
                    Services.adminMvc().perform(post("/admin/v1/ns")).andReturn()).get("ns").asText()) + ":load")
                    .contentType(MediaType.APPLICATION_JSON).content(Bundles.with(b -> largeGapWorld(b, bad)).toString()))
                    .andReturn().getResponse();
            assertThat(r.getStatus()).as(bad).isEqualTo(422);
            assertThat(r.getContentAsString()).as(bad).contains("DOMAIN_INVALID", "/fields/price");
        }
    }

    @Test
    void OM_31_bookedGrossIsRoundedToMinorUnitsBeforeNetting() throws Exception {
        // Review #127 item 2: 8001 × 10.0001 = 80010.8001 books as 80010.80 (HALF_EVEN, 2 dp), so the gap to the
        // confirmed 80010.79 is exactly 0.01, not 0.0101.
        UUID ns = load(b -> {
            trade(b, T2, "8001", "10.0001");
            evidence(b, "evd_0000E010", "BROKER_CONFIRM", confirm(T1, "300", "12.3456", "3703.68"));
            evidence(b, "evd_0000E011", "BROKER_CONFIRM", confirm(T2, "8001", "10.0001", "80010.79"));
        });
        assertThatCode(() -> round(ns, "0.01", "evd_0000E010", "evd_0000E011", T1, T2)).doesNotThrowAnyException();
    }

    // ---- 3. B4 FX revaluation without a trade ----

    static ObjectNode fx() {
        return Contracts.MAPPER.createObjectNode().put("currency", "USD").put("amount", "1.00").put("debit_account", "1500-USD")
                .put("credit_account", "4200-USD").put("purpose", "FX_REVALUATION").put("rate_id", "fxr_0000R001");
    }

    @Test
    void OM_31_fxRevaluationNeedsNoTradeIdButAGivenOneMustBeTheBreaks() throws Exception {
        UUID ns = load(b -> b.withArray("fx_rates").addObject().put("rate_id", "fxr_0000R001").put("base", "EUR").put("quote", "USD")
                .put("rate", "1.0850").put("source", "synthetic").put("as_of", "2026-03-02"));
        var brk = Services.breaks().row(ns, BRK);
        List<EvidenceValidator.Resolved> none = List.of();
        assertThatCode(() -> Services.adjustmentValidator().validate(ns, brk, fx(), "FX_RATE_SOURCE", none)).doesNotThrowAnyException();
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.adjustmentValidator().validate(ns, brk, fx().put("trade_id", "trd_0000B999"),
                "FX_RATE_SOURCE", none));
        fails(ErrorCode.DOMAIN_INVALID, () -> Services.adjustmentValidator().validate(ns, brk, rounding("0.01").without("trade_id"),
                "ROUNDING_DIFFERENCE", none));
    }

    @Test
    void OM_31_contractAllowsFxWithoutTradeIdButNotRounding() {
        var schemas = com.secondline.contracts.SchemaRegistry.load();
        assertThat(schemas.validate("actions/parameters/adjustment.schema.json", fx())).isEmpty();
        assertThat(schemas.validate("actions/parameters/adjustment.schema.json", rounding("0.01").without("trade_id"))).isNotEmpty();
    }

    // ---- 4. read_settlement_status.settled_quantity ----

    static ObjectNode status(String s, String qty) {
        ObjectNode f = Contracts.MAPPER.createObjectNode().put("trade_ref", T1).put("status", s).put("settle_date", "2026-02-27")
                .put("value_date", "2026-02-27");
        if (qty != null) f.put("quantity", qty);
        return f;
    }

    static String settled(String s, String qty) throws Exception {
        UUID ns = load(b -> {
            ObjectNode st = (ObjectNode) b.withArray("evidence").get(2); // evd_0000E003, the SETTLEMENT_STATUS
            st.set("fields", status(s, qty));
            ((ObjectNode) b.withArray("trades").get(0)).put("status", "SETTLED".equals(s) ? "SETTLED" : "FAILED".equals(s) ? "FAILED" : "BOOKED");
        });
        return Services.reads().readSettlementStatus(ns, T1).get("settled_quantity").asText();
    }

    @Test
    void OM_31_settledQuantityIsTheStatedQuantityOnlyWhenPartiallySettled() throws Exception {
        assertThat(settled("MATCHED", "300")).isEqualTo("0");
        assertThat(settled("FAILED", "300")).isEqualTo("0");
        assertThat(settled("PARTIALLY_SETTLED", "120")).isEqualTo("120");
        assertThat(settled("SETTLED", null)).isEqualTo("300");
    }
}
