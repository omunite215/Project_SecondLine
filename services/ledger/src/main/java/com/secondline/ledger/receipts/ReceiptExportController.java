package com.secondline.ledger.receipts;

import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.ns.NamespaceRepository;
import java.util.List;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * OM-14 review #100 (ADR-018, KG-12): the contracted way to read a run's chain out of the ledger, operator realm.
 * GET …/receipts pages the stored receipts in seq order (keyset on seq; the first page starts at GENESIS) →
 * receipts/receipt_page.schema.json; GET …/checkpoints lists the signed checkpoints in count order. Read-only: rows are
 * immutable, so a page is a consistent slice; receipts appended after a read show up on the next one.
 */
// web-only: its dependencies are not loaded by the one-shot migrator (profile migrate, no web server; OM-19)
@org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication(type = org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication.Type.SERVLET)
@RestController
public class ReceiptExportController {
    static final int DEFAULT_LIMIT = 200;
    static final int MAX_LIMIT = 500;

    private final NamespaceRepository namespaces;
    private final JdbcClient jdbc;

    public ReceiptExportController(NamespaceRepository namespaces, JdbcClient jdbc) {
        this.namespaces = namespaces;
        this.jdbc = jdbc;
    }

    private record Row(int seq, String receipt) {}

    @GetMapping("/admin/v1/ns/{ns}/runs/{run_id}/receipts")
    public ObjectNode receipts(@PathVariable("ns") String ns, @PathVariable("run_id") String runId,
            @RequestParam(name = "after_seq", required = false) String afterSeq, @RequestParam(name = "limit", required = false) String limit) {
        RunScope.Scope s = RunScope.require(namespaces, jdbc, ns, runId);
        int after = afterSeq == null ? 0 : bounded("after_seq", afterSeq, 0, Integer.MAX_VALUE);
        int n = limit == null ? DEFAULT_LIMIT : bounded("limit", limit, 1, MAX_LIMIT);
        List<Row> rows = jdbc.sql("SELECT seq, receipt FROM ledger.receipts WHERE ns = ? AND run_id = ? AND seq > ? ORDER BY seq LIMIT ?")
                .params(s.ns(), s.run(), after, n + 1).query((rs, i) -> new Row(rs.getInt(1), rs.getString(2))).list();
        boolean more = rows.size() > n;
        List<Row> page = more ? rows.subList(0, n) : rows;
        ObjectNode out = JsonNodeFactory.instance.objectNode().put("run_id", s.run().toString());
        ArrayNode items = out.putArray("items");
        page.forEach(r -> items.add(CanonicalJson.parse(r.receipt())));
        if (more) out.put("next_after_seq", page.get(page.size() - 1).seq());
        else out.putNull("next_after_seq");
        return out;
    }

    @GetMapping("/admin/v1/ns/{ns}/runs/{run_id}/checkpoints")
    public ObjectNode checkpoints(@PathVariable("ns") String ns, @PathVariable("run_id") String runId) {
        RunScope.Scope s = RunScope.require(namespaces, jdbc, ns, runId);
        ObjectNode out = JsonNodeFactory.instance.objectNode().put("run_id", s.run().toString());
        ArrayNode items = out.putArray("items");
        jdbc.sql("SELECT checkpoint FROM ledger.receipt_checkpoints WHERE ns = ? AND run_id = ? ORDER BY count").params(s.ns(), s.run())
                .query(String.class).list().forEach(c -> items.add(CanonicalJson.parse(c)));
        return out;
    }

    /** A decimal integer in [min, max] (no sign, fraction or exponent), else DOMAIN_INVALID. */
    public static int bounded(String name, String v, int min, int max) {
        if (!v.matches("[0-9]{1,10}")) throw new LedgerException(ErrorCode.DOMAIN_INVALID, name + " must be an integer");
        long x = Long.parseLong(v);
        if (x < min || x > max) throw new LedgerException(ErrorCode.DOMAIN_INVALID, name + " must be in [" + min + ", " + max + "]");
        return (int) x;
    }
}
