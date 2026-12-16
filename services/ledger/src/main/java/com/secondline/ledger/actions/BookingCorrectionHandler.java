package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.domain.Currency;
import com.secondline.ledger.domain.Money;
import com.secondline.ledger.domain.Quantity;
import com.secondline.ledger.journal.BookingRef;
import com.secondline.ledger.journal.CashEntry;
import com.secondline.ledger.journal.CashLine;
import com.secondline.ledger.journal.CashPostingService;
import com.secondline.ledger.journal.ReversalService;
import com.secondline.ledger.journal.SecuritiesEntry;
import com.secondline.ledger.journal.SecuritiesLine;
import com.secondline.ledger.journal.SecuritiesPostingService;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * OM-08 Task 5 (domain.md B2, ADR-016): every LIVE entry booking the trade (not a reversal, not yet reversed) is
 * reversed in full, then rebooked with the same accounts, sides, type and business date at the corrected figures:
 * cash lines carry the consideration qty × price rounded once, HALF_EVEN, to the currency's minor units; securities
 * lines carry the corrected quantity. A corrected quantity of 0 only reverses (a duplicate, B5). A booking whose lines
 * don't all carry the one consideration (e.g. a fee line) can't be rebooked mechanically: DOMAIN_INVALID, nothing
 * written. Joins the executor's transaction.
 */
@Component
public class BookingCorrectionHandler implements ActionHandler {
    private final JdbcClient jdbc;
    private final CashPostingService cash;
    private final SecuritiesPostingService securities;
    private final ReversalService reversals;

    public BookingCorrectionHandler(JdbcClient jdbc, CashPostingService cash, SecuritiesPostingService securities, ReversalService reversals) {
        this.jdbc = jdbc;
        this.cash = cash;
        this.securities = securities;
        this.reversals = reversals;
    }

    record Live(UUID entryId, String entryType, LocalDate businessDate) {}

    @Override
    public Result apply(ActionContext c) {
        JsonNode p = c.action().parameters();
        String tradeId = p.path("trade_id").asText();
        BigDecimal units = new BigDecimal(p.path("corrected_quantity").asText()); // schema: non-negative whole shares
        BigDecimal price = new BigDecimal(p.path("corrected_price").asText());
        // off/monitor skip the domain validators (no controls), so a trade_id that names no booked trade reaches here.
        // Correcting a trade that doesn't exist is impossible in every arm, not a control: a typed DOMAIN_INVALID,
        // never the catch-all RETRYABLE_UNAVAILABLE that tells the caller "outcome unknown, retry" (KG-17 pilot 2026-12-16).
        Currency ccy = Currency.of(jdbc.sql("SELECT currency FROM ledger.trades WHERE ns = ? AND id = ?")
                .params(c.ns(), tradeId).query(String.class).optional()
                .orElseThrow(() -> LedgerException.domainInvalid("trade_id is not a booked trade in this namespace")));
        boolean rebook = units.signum() > 0;
        Quantity qty = rebook ? Quantity.of(p.path("corrected_quantity").asText()) : null;
        String reason = "BOOKING_CORRECTION " + c.action().actionId();
        UUID last = null;

        for (Live e : live(c.ns(), tradeId, "journal_headers")) {
            List<CashLine> lines = cash.lines(c.ns(), e.entryId());
            last = reversals.reverseCash(c.ns(), e.entryId(), reason);
            if (!rebook) continue;
            BigDecimal booked = lines.get(0).money().amount();
            if (lines.stream().anyMatch(l -> l.money().amount().compareTo(booked) != 0 || l.money().currency() != ccy)) {
                throw LedgerException.domainInvalid("the trade's cash booking has more than one amount; it can't be rebooked mechanically");
            }
            Money gross = new Money(qty.units().multiply(price).setScale(ccy.minorUnits(), RoundingMode.HALF_EVEN), ccy);
            List<CashLine> rebooked = lines.stream().map(l -> new CashLine(l.account(), l.side(), gross)).toList();
            last = cash.post(new CashEntry(c.ns(), e.entryType(), e.businessDate(), rebooked), new BookingRef(null, tradeId, null));
        }
        for (Live e : live(c.ns(), tradeId, "securities_entries")) {
            List<SecuritiesLine> lines = securities.lines(c.ns(), e.entryId());
            reversals.reverseSecurities(c.ns(), e.entryId(), reason);
            if (!rebook) continue;
            BigDecimal booked = lines.get(0).qty().units();
            if (lines.stream().anyMatch(l -> l.qty().units().compareTo(booked) != 0)) {
                throw LedgerException.domainInvalid("the trade's securities booking has more than one quantity; it can't be rebooked mechanically");
            }
            List<SecuritiesLine> rebooked = lines.stream().map(l -> new SecuritiesLine(l.account(), l.side(), l.isin(), qty)).toList();
            securities.post(new SecuritiesEntry(c.ns(), e.entryType(), e.businessDate(), rebooked), new BookingRef(null, tradeId, null));
        }
        if (last == null) throw LedgerException.domainInvalid("the trade has no live cash booking to correct");
        return new Result(last, "RESOLVED");
    }

    /** Entries booking the trade that are neither a reversal nor already reversed, oldest first. */
    private List<Live> live(UUID ns, String tradeId, String table) {
        return jdbc.sql("SELECT h.entry_id, h.entry_type, h.business_date FROM ledger." + table + " h"
                        + " WHERE h.ns = ? AND h.trade_id = ? AND h.reverses_entry_id IS NULL"
                        + " AND NOT EXISTS (SELECT 1 FROM ledger." + table + " r WHERE r.ns = h.ns AND r.reverses_entry_id = h.entry_id)"
                        + " ORDER BY h.posted_at, h.entry_id")
                .params(ns, tradeId)
                .query((rs, i) -> new Live(rs.getObject(1, UUID.class), rs.getString(2), rs.getObject(3, LocalDate.class)))
                .list();
    }
}
