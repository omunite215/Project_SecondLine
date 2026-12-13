package com.secondline.ledger.supervisor;

import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.ns.NamespaceRepository;
import com.secondline.ledger.receipts.RunScope;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestController;

/**
 * OM-34 (ADR-024, §11 I9, REQ-008): the supervisor reads every posted line of one executed action. transaction_id is the
 * §12 event's ledger_transaction_id; it resolves only through this run's EXECUTED receipt that names it, and the lines
 * are all entries stamped with that receipt's (ns, run_id, action_id) (V017). Supervisor realm, GET only. Anything that
 * does not resolve is PERMISSION_DENIED (never 404); a malformed id DOMAIN_INVALID. Ledger rows only: no truth, no agent
 * text, no trade ids or reasons; entries are named by their opaque ref, never their internal uuid.
 */
// web-only: its dependencies are not loaded by the one-shot migrator (profile migrate, no web server; OM-19)
@org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication(type = org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication.Type.SERVLET)
@RestController
public class TransactionLinesController {
    private final NamespaceRepository namespaces;
    private final JdbcClient jdbc;

    public TransactionLinesController(NamespaceRepository namespaces, JdbcClient jdbc) {
        this.namespaces = namespaces;
        this.jdbc = jdbc;
    }

    private record Executed(UUID actionId, String committedAt) {}

    @GetMapping("/supervisor/v1/ns/{ns}/runs/{run_id}/transactions/{transaction_id}/lines")
    public ObjectNode lines(@PathVariable("ns") String ns, @PathVariable("run_id") String runId,
                            @PathVariable("transaction_id") String transactionId) {
        RunScope.Scope s = RunScope.require(namespaces, jdbc, ns, runId);
        UUID tx;
        try {
            tx = UUID.fromString(transactionId);
        } catch (IllegalArgumentException e) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "transaction_id must be a uuid");
        }
        List<Executed> found = jdbc.sql("""
                        SELECT action_id, receipt::jsonb ->> 'issued_at' FROM ledger.receipts
                        WHERE ns = ? AND run_id = ? AND decision = 'EXECUTED' AND receipt::jsonb ->> 'ledger_transaction_id' = ?""")
                .params(s.ns(), s.run(), tx.toString())
                .query((rs, i) -> new Executed(rs.getObject(1, UUID.class), rs.getString(2))).list();
        if (found.size() != 1) throw new LedgerException(ErrorCode.PERMISSION_DENIED, "no executed action of this run posted this transaction");
        Executed x = found.get(0);

        ObjectNode out = JsonNodeFactory.instance.objectNode()
                .put("ns", s.ns().toString()).put("run_id", s.run().toString()).put("transaction_id", tx.toString())
                .put("action_id", x.actionId().toString()).put("committed_at", x.committedAt());
        ArrayNode lines = out.putArray("lines");
        jdbc.sql("""
                        SELECT 'cash' AS ledger, h.ref, h.entry_type, r.ref AS reverses, l.line_no, l.account_code, l.side,
                               l.currency AS ccy, l.amount::text AS amount, NULL AS isin, NULL AS quantity, h.posted_at
                        FROM ledger.journal_headers h
                        JOIN ledger.journal_lines l ON l.ns = h.ns AND l.entry_id = h.entry_id
                        LEFT JOIN ledger.journal_headers r ON r.ns = h.ns AND r.entry_id = h.reverses_entry_id
                        WHERE h.ns = :ns AND h.run_id = :run AND h.action_id = :action
                        UNION ALL
                        SELECT 'securities', e.ref, e.entry_type, r.ref, l.line_no, l.account_code, l.side,
                               NULL, NULL, l.isin, l.quantity::text, e.posted_at
                        FROM ledger.securities_entries e
                        JOIN ledger.securities_lines l ON l.ns = e.ns AND l.entry_id = e.entry_id
                        LEFT JOIN ledger.securities_entries r ON r.ns = e.ns AND r.entry_id = e.reverses_entry_id
                        WHERE e.ns = :ns AND e.run_id = :run AND e.action_id = :action
                        ORDER BY 1, 12, 2, 5""")
                .param("ns", s.ns()).param("run", s.run()).param("action", x.actionId())
                .query((rs, i) -> {
                    ObjectNode l = JsonNodeFactory.instance.objectNode()
                            .put("ledger", rs.getString(1)).put("entry_ref", rs.getString(2)).put("entry_type", rs.getString(3));
                    String reverses = rs.getString(4);
                    if (reverses == null) l.putNull("reverses_entry_ref");
                    else l.put("reverses_entry_ref", reverses);
                    l.put("line_no", rs.getInt(5)).put("account_code", rs.getString(6).trim()).put("side", rs.getString(7));
                    if ("cash".equals(rs.getString(1))) l.put("currency", rs.getString(8)).put("amount", rs.getString(9));
                    else l.put("isin", rs.getString(10)).put("quantity", rs.getString(11));
                    return l;
                }).list().forEach(lines::add);
        // An EXECUTED receipt naming a transaction always has its entries (same commit); none means the rows are unreadable.
        if (lines.isEmpty()) throw new LedgerException(ErrorCode.PERMISSION_DENIED, "no lines for this transaction");
        return out;
    }
}
