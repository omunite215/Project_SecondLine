package com.secondline.ledger.receipts;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.ledger.ns.NamespaceRepository;
import java.time.Instant;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

/** OM-14: POST /admin/v1/ns/{ns}/runs/{run_id}:checkpoint (operator realm): the runner anchors a run's chain at run end. */
// web-only: its dependencies are not loaded by the one-shot migrator (profile migrate, no web server; OM-19)
@org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication(type = org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication.Type.SERVLET)
@RestController
public class CheckpointController {
    private final NamespaceRepository namespaces;
    private final JdbcClient jdbc;
    private final TransactionTemplate tx;
    private final CheckpointWriter checkpoints;

    public CheckpointController(NamespaceRepository namespaces, JdbcClient jdbc, TransactionTemplate tx, CheckpointWriter checkpoints) {
        this.namespaces = namespaces;
        this.jdbc = jdbc;
        this.tx = tx;
        this.checkpoints = checkpoints;
    }

    @PostMapping("/admin/v1/ns/{ns}/runs/{run_id}:checkpoint")
    public ObjectNode checkpoint(@PathVariable("ns") String ns, @PathVariable("run_id") String runId) {
        RunScope.Scope s0 = RunScope.require(namespaces, jdbc, ns, runId);
        return com.secondline.ledger.journal.Db.domain(() -> tx.execute(s -> checkpoints.ofHead(s0.ns(), s0.run(), Instant.now())));
    }
}
