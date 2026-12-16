package com.secondline.gateway.web;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.guard.RedisEpoch;
import com.secondline.gateway.guard.StoreUnavailable;
import com.secondline.gateway.runs.OperatorCredential;
import java.time.Clock;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

/**
 * GET /v1/redis-epoch (OM-36, ADR-014 Addendum F, gateway-tools.yaml): Redis's restart identity for the harness, so
 * the runner can tell a Redis restart mid-run (Addendum B rule 1). Operator credential only, checked before Redis is
 * touched; read per request, nothing written; Redis down or malformed → 503 RETRYABLE_UNAVAILABLE.
 */
@RestController
public class RedisEpochController {
    private final OperatorCredential operator;
    private final RedisEpoch epoch;
    private final Clock clock;

    public RedisEpochController(OperatorCredential operator, RedisEpoch epoch, Clock clock) {
        this.operator = operator;
        this.epoch = epoch;
        this.clock = clock;
    }

    @GetMapping(path = "/v1/redis-epoch", produces = MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<JsonNode> get(@RequestHeader(name = "Authorization", required = false) String authorization) {
        if (!operator.matches(ToolController.bearer(authorization))) {
            throw new GatewayException(ErrorCode.PERMISSION_DENIED, "operator credential required");
        }
        String runId;
        try {
            runId = epoch.read();
        } catch (StoreUnavailable e) {
            throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "redis epoch unavailable");
        }
        JsonNode body = Contracts.MAPPER.createObjectNode().put("redis_run_id", runId)
                .put("observed_at", DateTimeFormatter.ISO_INSTANT.format(clock.instant().truncatedTo(ChronoUnit.SECONDS)));
        return ResponseEntity.ok().contentType(MediaType.APPLICATION_JSON).body(body);
    }
}
