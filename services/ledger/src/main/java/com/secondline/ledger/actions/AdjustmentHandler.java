package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.ledger.domain.CashAccount;
import com.secondline.ledger.domain.Currency;
import com.secondline.ledger.domain.Money;
import com.secondline.ledger.journal.BookingRef;
import com.secondline.ledger.journal.CashEntry;
import com.secondline.ledger.journal.CashLine;
import com.secondline.ledger.journal.CashPostingService;
import com.secondline.ledger.journal.Side;
import com.secondline.ledger.ns.NamespaceRepository;
import java.util.List;
import java.util.UUID;
import org.springframework.stereotype.Component;

/**
 * OM-08 Task 4: one balanced cash entry, debit_account D / credit_account C, booked against the trade on the world's
 * business date (I1 is re-checked by CashEntry and by the DB at commit, in every condition). Entry type per plan D5:
 * ROUNDING → ADJUSTMENT, FX_REVALUATION → FX_REVALUATION. Joins the executor's transaction.
 */
@Component
public class AdjustmentHandler implements ActionHandler {
    private final CashPostingService cash;
    private final NamespaceRepository namespaces;

    public AdjustmentHandler(CashPostingService cash, NamespaceRepository namespaces) {
        this.cash = cash;
        this.namespaces = namespaces;
    }

    @Override
    public Result apply(ActionContext c) {
        JsonNode p = c.action().parameters();
        Money amount = Money.of(p.path("amount").asText(), Currency.of(p.path("currency").asText()));
        String entryType = "ROUNDING".equals(p.path("purpose").asText()) ? "ADJUSTMENT" : "FX_REVALUATION";
        CashEntry entry = new CashEntry(c.ns(), entryType, namespaces.asOf(c.ns()), List.of(
                new CashLine(account(p, "debit_account"), Side.D, amount),
                new CashLine(account(p, "credit_account"), Side.C, amount)));
        UUID id = cash.post(entry, new BookingRef(null, p.path("trade_id").asText(null), null));
        return new Result(id, "RESOLVED");
    }

    /** "4100-USD" → ROUNDING_PNL; the suffix was checked against the currency by the schema and, in full, the validator. */
    private static CashAccount account(JsonNode p, String field) {
        String v = p.path(field).asText();
        return CashAccount.fromCode(v.substring(0, v.indexOf('-')));
    }
}
