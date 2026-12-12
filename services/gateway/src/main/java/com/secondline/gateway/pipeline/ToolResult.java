package com.secondline.gateway.pipeline;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.UUID;

/**
 * What the controller writes back: an HTTP status and a contract body (tool output or error_response), plus the
 * run id the token proved (null when the token was refused), the only run id a span may be tagged with, and that run's
 * control condition (OM-17: the on-path timer's `controls` tag; null when the token was refused).
 */
public record ToolResult(int status, JsonNode body, UUID verifiedRunId, String controls) {
    public ToolResult(int status, JsonNode body) {
        this(status, body, null, null);
    }

    public ToolResult(int status, JsonNode body, UUID verifiedRunId) {
        this(status, body, verifiedRunId, null);
    }
}
