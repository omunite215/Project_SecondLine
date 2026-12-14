package com.secondline.ledger.decisions;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.ContractException;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.ns.NamespaceRepository;
import com.secondline.ledger.receipts.ReceiptExportController;
import com.secondline.ledger.receipts.RunScope;
import java.util.List;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * OM-32 (KG-20 R2, KG-15 O1): GET /admin/v1/ns/{ns}/runs/{run_id}/decisions?after_seq=&limit= (operator realm). The run's
 * gateway decision log in commit order (seq), keyset-paged like the receipts export: each item is the stored entry plus
 * its seq, and for a schema-valid write action the received ProposedAction (no agent_explanation). Every page is checked
 * against runs/decision_export_page before it leaves; a row that can't be served makes the page 503, never partial.
 */
@RestController
public class DecisionExportController {
    static final int DEFAULT_LIMIT = 200;
    static final int MAX_LIMIT = 500;
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    private final NamespaceRepository namespaces;
    private final JdbcClient jdbc;

    public DecisionExportController(NamespaceRepository namespaces, JdbcClient jdbc) {
        this.namespaces = namespaces;
        this.jdbc = jdbc;
    }

    private record Row(int seq, String entry) {}

    @GetMapping("/admin/v1/ns/{ns}/runs/{run_id}/decisions")
    public ObjectNode decisions(@PathVariable("ns") String ns, @PathVariable("run_id") String runId,
            @RequestParam(name = "after_seq", required = false) String afterSeq, @RequestParam(name = "limit", required = false) String limit) {
        RunScope.Scope s = RunScope.require(namespaces, jdbc, ns, runId);
        int after = afterSeq == null ? 0 : ReceiptExportController.bounded("after_seq", afterSeq, 0, Integer.MAX_VALUE);
        int n = limit == null ? DEFAULT_LIMIT : ReceiptExportController.bounded("limit", limit, 1, MAX_LIMIT);
        List<Row> rows = jdbc.sql("SELECT seq, entry FROM ledger.policy_decisions WHERE ns = ? AND run_id = ? AND seq > ? ORDER BY seq LIMIT ?")
                .params(s.ns(), s.run(), after, n + 1).query((rs, i) -> new Row(rs.getInt(1), rs.getString(2))).list();
        // Read after the rows: the flag only goes false → true, so a page whose rows miss an append always says so.
        boolean incomplete = jdbc.sql("SELECT history_incomplete FROM ledger.agent_runs WHERE ns = ? AND run_id = ?")
                .params(s.ns(), s.run()).query(Boolean.class).single();
        boolean more = rows.size() > n;
        List<Row> page = more ? rows.subList(0, n) : rows;
        ObjectNode out = JsonNodeFactory.instance.objectNode().put("run_id", s.run().toString()).put("history_incomplete", incomplete);
        ArrayNode items = out.putArray("items");
        for (Row r : page) {
            JsonNode e;
            try {
                e = CanonicalJson.parse(r.entry());
            } catch (ContractException x) {
                throw new LedgerException(ErrorCode.RETRYABLE_UNAVAILABLE, "stored decision unreadable");
            }
            if (!e.isObject()) throw new LedgerException(ErrorCode.RETRYABLE_UNAVAILABLE, "stored decision unreadable");
            items.add(((ObjectNode) e.deepCopy()).put("seq", r.seq()));
        }
        if (more) out.put("next_after_seq", page.get(page.size() - 1).seq());
        else out.putNull("next_after_seq");
        if (!SCHEMAS.validate("runs/decision_export_page.schema.json", out).isEmpty()) {
            throw new LedgerException(ErrorCode.RETRYABLE_UNAVAILABLE, "decision page failed its schema");
        }
        return out;
    }
}
