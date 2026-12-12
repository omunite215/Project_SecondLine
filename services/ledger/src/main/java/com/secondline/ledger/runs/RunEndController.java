package com.secondline.ledger.runs;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.UUID;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

/** OM-30 review #126: POST /admin/v1/ns/{ns}/runs/{run_id}:end-check (operator realm), called by the runner at run end. */
@org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication(type = org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication.Type.SERVLET)
@RestController
public class RunEndController {
    private final RunEndCheck check;

    public RunEndController(RunEndCheck check) {
        this.check = check;
    }

    @PostMapping("/admin/v1/ns/{ns}/runs/{run}:end-check")
    public ObjectNode endCheck(@PathVariable UUID ns, @PathVariable UUID run) {
        return check.check(ns, run).json();
    }
}
