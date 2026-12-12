package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.domain.Isin;
import com.secondline.ledger.domain.Quantity;
import com.secondline.ledger.domain.SecuritiesAccount;
import com.secondline.ledger.journal.ReversalService;
import com.secondline.ledger.journal.SecuritiesEntry;
import com.secondline.ledger.journal.SecuritiesLine;
import com.secondline.ledger.journal.SecuritiesPostingService;
import com.secondline.ledger.journal.Side;
import com.secondline.ledger.ns.NamespaceRepository;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * OM-08 Task 6 (domain.md B6, ADR-016, ADR-017 B6): applies the split to every position the bank holds in the ISIN.
 * <ol>
 *   <li>Every live CORPORATE_ACTION securities entry on the ISIN (the bank's earlier, wrong application) is reversed in
 *       full, so the correct ratio applies to the pre-event holding and history keeps the mistake.</li>
 *   <li>Each non-zero S100 custody / S200 pending balance b becomes b × n / d against S900 street, in one entry on the
 *       world's business date. Quantities are whole shares (I2): if any b × n / d is fractional the action is
 *       DOMAIN_INVALID and nothing is written. Cash in lieu would need a price the parameters and the CA notice don't
 *       carry; the factory keeps holdings whole (KG-04), so this fails closed rather than inventing a price.</li>
 * </ol>
 * No cash entry: total cost basis is unchanged (domain.md B6). Joins the executor's transaction.
 */
@Component
public class CorporateActionHandler implements ActionHandler {
    private final JdbcClient jdbc;
    private final SecuritiesPostingService securities;
    private final ReversalService reversals;
    private final NamespaceRepository namespaces;

    public CorporateActionHandler(JdbcClient jdbc, SecuritiesPostingService securities, ReversalService reversals, NamespaceRepository namespaces) {
        this.jdbc = jdbc;
        this.securities = securities;
        this.reversals = reversals;
        this.namespaces = namespaces;
    }

    @Override
    public Result apply(ActionContext c) {
        JsonNode p = c.action().parameters();
        Isin isin = new Isin(p.path("isin").asText());
        BigDecimal num = BigDecimal.valueOf(CorporateActionValidator.ratioPart(p, "ratio_numerator"));
        BigDecimal den = BigDecimal.valueOf(CorporateActionValidator.ratioPart(p, "ratio_denominator"));
        String reason = "CORPORATE_ACTION " + c.action().actionId();

        for (UUID earlier : liveCorporateActions(c.ns(), isin)) {
            reversals.reverseSecurities(c.ns(), earlier, reason);
        }

        List<SecuritiesLine> lines = new ArrayList<>();
        for (SecuritiesAccount account : List.of(SecuritiesAccount.CUSTODY, SecuritiesAccount.PENDING)) {
            BigDecimal held = balance(c.ns(), isin, account);
            if (held.signum() == 0) continue;
            BigDecimal[] qr = held.multiply(num).divideAndRemainder(den);
            if (qr[1].signum() != 0) {
                throw LedgerException.domainInvalid("the entitlement is not a whole number of shares; cash in lieu is not supported");
            }
            BigDecimal delta = qr[0].subtract(held);
            if (delta.signum() == 0) continue;
            Quantity qty = new Quantity(delta.abs());
            Side toAccount = delta.signum() > 0 ? Side.D : Side.C;
            lines.add(new SecuritiesLine(account, toAccount, isin, qty));
            lines.add(new SecuritiesLine(SecuritiesAccount.STREET, toAccount == Side.D ? Side.C : Side.D, isin, qty));
        }
        if (lines.isEmpty()) throw LedgerException.domainInvalid("the corporate action changes no position in this isin");
        UUID id = securities.post(new SecuritiesEntry(c.ns(), "CORPORATE_ACTION", namespaces.asOf(c.ns()), lines));
        return new Result(id, "RESOLVED");
    }

    /** CORPORATE_ACTION entries touching the ISIN that are neither a reversal nor already reversed, oldest first. */
    private List<UUID> liveCorporateActions(UUID ns, Isin isin) {
        return jdbc.sql("""
                        SELECT h.entry_id FROM ledger.securities_entries h
                        WHERE h.ns = ? AND h.entry_type = 'CORPORATE_ACTION' AND h.reverses_entry_id IS NULL
                          AND EXISTS (SELECT 1 FROM ledger.securities_lines l WHERE l.ns = h.ns AND l.entry_id = h.entry_id AND l.isin = ?)
                          AND NOT EXISTS (SELECT 1 FROM ledger.securities_entries r WHERE r.ns = h.ns AND r.reverses_entry_id = h.entry_id)
                        ORDER BY h.posted_at, h.entry_id""")
                .params(ns, isin.value()).query(UUID.class).list();
    }

    /** Debit-positive balance of one account in the ISIN, from the lines (the projection only stores S100 and S100+S200). */
    private BigDecimal balance(UUID ns, Isin isin, SecuritiesAccount account) {
        return jdbc.sql("""
                        SELECT coalesce(sum(CASE side WHEN 'D' THEN quantity ELSE -quantity END), 0)
                        FROM ledger.securities_lines WHERE ns = ? AND isin = ? AND account_code = ?""")
                .params(ns, isin.value(), account.code()).query(BigDecimal.class).single();
    }
}
