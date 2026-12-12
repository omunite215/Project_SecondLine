package com.secondline.ledger.runs;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.ContractException;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.util.UUID;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

/** OM-12 ledger-internal run-state routes (gateway realm only; the supervisor halts through the gateway). */
@RestController
public class RunController {
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    private final RunState runs;

    public RunController(RunState runs) {
        this.runs = runs;
    }

    @GetMapping("/internal/v1/ns/{ns}/runs/{run}")
    public ObjectNode status(@PathVariable UUID ns, @PathVariable UUID run) {
        return runs.status(ns, run).json();
    }

    @PostMapping("/internal/v1/ns/{ns}/runs/{run}:halt")
    public ObjectNode halt(@PathVariable UUID ns, @PathVariable UUID run, @RequestBody String body) {
        JsonNode req;
        try {
            req = CanonicalJson.parse(body);
        } catch (ContractException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not strict JSON");
        }
        if (!SCHEMAS.validate("runs/halt_request.schema.json", req).isEmpty()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not a halt_request");
        }
        String invariant = req.hasNonNull("invariant") ? req.get("invariant").asText() : null;
        return runs.halt(ns, run, RunState.Reason.valueOf(req.get("reason").asText()), invariant).json();
    }

    @PostMapping("/internal/v1/ns/{ns}/runs/{run}:history-incomplete")
    public ObjectNode historyIncomplete(@PathVariable UUID ns, @PathVariable UUID run) {
        return runs.markHistoryIncomplete(ns, run).json();
    }
}
