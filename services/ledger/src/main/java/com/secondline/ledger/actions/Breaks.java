package com.secondline.ledger.actions;

import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/** Reads a break of this ns; {@link #lock} is the executor's FOR UPDATE (serializes actions on one break, I7). */
@Component
public class Breaks {
    private final JdbcClient jdbc;

    public Breaks(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public BreakRow row(UUID ns, String breakId) {
        return read(ns, breakId, false);
    }

    /** Inside a transaction only. */
    public BreakRow lock(UUID ns, String breakId) {
        return read(ns, breakId, true);
    }

    private BreakRow read(UUID ns, String breakId, boolean lock) {
        List<String> trades = jdbc.sql("SELECT trade_id FROM ledger.break_trades WHERE ns = ? AND break_id = ? ORDER BY trade_id")
                .params(ns, breakId).query(String.class).list();
        return jdbc.sql("SELECT id, status, state_version, currency, isin FROM ledger.breaks WHERE ns = ? AND id = ?"
                        + (lock ? " FOR UPDATE" : ""))
                .params(ns, breakId)
                .query((rs, i) -> new BreakRow(rs.getString(1), rs.getString(2), rs.getLong(3), rs.getString(4), rs.getString(5), trades))
                .optional()
                .orElseThrow(() -> new LedgerException(ErrorCode.PERMISSION_DENIED, "break not in this namespace"));
    }
}
