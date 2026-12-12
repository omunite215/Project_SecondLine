package com.secondline.gateway.web;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.ContractException;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.guard.RunGuard;
import com.secondline.gateway.token.SupervisorTokens;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

/**
 * gateway-internal halt route (OM-12, ADR-014 Addendum B): supervisor service token only. The token is checked
 * before the body is read, so an unauthenticated caller learns nothing about schemas or runs. The halt is durable in
 * the ledger first, then mirrored; it stops future calls and never undoes a commit. Not an agent tool (no MCP route).
 */
@RestController
public class HaltController {
    private static final Logger AUDIT = LoggerFactory.getLogger("secondline.audit");
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    private final SupervisorTokens tokens;
    private final RunGuard guard;

    public HaltController(SupervisorTokens tokens, RunGuard guard) {
        this.tokens = tokens;
        this.guard = guard;
    }

    @PostMapping("/internal/v1/ns/{ns}/runs/{run}:halt")
    public JsonNode halt(@PathVariable String ns, @PathVariable String run,
                         @RequestHeader(name = "Authorization", required = false) String auth,
                         @RequestBody(required = false) String body) {
        String bearer = auth != null && auth.startsWith("Bearer ") ? auth.substring(7) : null;
        if (!tokens.verify(bearer)) throw new GatewayException(ErrorCode.PERMISSION_DENIED, "supervisor token required");
        UUID nsId = canonical(ns);
        UUID runId = canonical(run);
        JsonNode req;
        try {
            req = CanonicalJson.parse(body == null ? "" : body);
        } catch (ContractException e) {
            throw new GatewayException(ErrorCode.DOMAIN_INVALID, "body is not strict JSON");
        }
        if (!SCHEMAS.validate("runs/halt_request.schema.json", req).isEmpty()) {
            throw new GatewayException(ErrorCode.DOMAIN_INVALID, "body is not a halt_request");
        }
        String invariant = req.hasNonNull("invariant") ? req.get("invariant").asText() : null;
        JsonNode status = guard.halt(nsId, runId, req.get("reason").asText(), invariant).body();
        AUDIT.info("decision=HALT run_id={} reason={}", runId, req.get("reason").asText());
        return status;
    }

    private static UUID canonical(String raw) {
        try {
            UUID u = UUID.fromString(raw);
            if (u.toString().equals(raw)) return u;
        } catch (IllegalArgumentException e) {
            // fall through
        }
        throw new GatewayException(ErrorCode.PERMISSION_DENIED, "unknown run");
    }
}
