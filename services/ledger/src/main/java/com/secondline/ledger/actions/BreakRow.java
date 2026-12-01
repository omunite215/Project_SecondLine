package com.secondline.ledger.actions;

import java.util.List;

/** A break as the verifier sees it (agent-visible columns only; no truth). {@code tradeIds} from break_trades. */
public record BreakRow(String id, String status, long stateVersion, String currency, String isin, List<String> tradeIds) {
    public BreakRow {
        tradeIds = List.copyOf(tradeIds);
    }
}
