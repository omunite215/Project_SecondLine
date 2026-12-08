package com.secondline.gateway.client;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.route.RouteKind;
import com.secondline.gateway.route.ToolRoute;
import java.net.URLEncoder;
import java.net.http.HttpRequest;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The gateway's only way to the ledger (ADR-013), always with a fresh service JWT (G12). G11: 5xx, timeouts,
 * refused connections, redirects and non-JSON answers are RETRYABLE_UNAVAILABLE; a 4xx passes through only if its body is a
 * contract error_response with a runtime code; any other 4xx is treated as unavailable, never as an outcome.
 */
public class LedgerClient {
    private static final Pattern PATH_VAR = Pattern.compile("\\{([a-z_]+)}");
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();

    private final String base;
    private final ServiceTokens tokens;
    private final Duration timeout;
    private final TraceHeaders trace;
    private final io.micrometer.core.instrument.MeterRegistry meters;

    public LedgerClient(String base, ServiceTokens tokens, Duration timeout) {
        this(base, tokens, timeout, TraceHeaders.NONE);
    }

    public LedgerClient(String base, ServiceTokens tokens, Duration timeout, TraceHeaders trace) {
        this(base, tokens, timeout, trace, new io.micrometer.core.instrument.composite.CompositeMeterRegistry()); // no-op meters
    }

    public LedgerClient(String base, ServiceTokens tokens, Duration timeout, TraceHeaders trace, io.micrometer.core.instrument.MeterRegistry meters) {
        this.base = base.endsWith("/") ? base.substring(0, base.length() - 1) : base;
        this.tokens = tokens;
        this.timeout = timeout;
        this.trace = trace;
        this.meters = meters;
    }

    /** gateway.ledger.call `kind` (OM-17, SH-06 decision c): read and write are ledger_ms; decision_log is timed apart. */
    private enum Kind {
        READ("read"), WRITE("write"), DECISION_LOG("decision_log"), POLICY_CONTEXT("policy_context"), RUN_STATE("run_state"),
        ADMIN("admin"), SAMPLE("sample");

        final String tag;

        Kind(String tag) {
            this.tag = tag;
        }
    }

    /** A READ route: path variables and query values come from the (already schema-checked) tool input. */
    public LedgerResponse read(UUID ns, ToolRoute route, JsonNode input) {
        if (route.kind() == RouteKind.UNROUTED) throw Http.unavailable(route.tool(), null);
        if (route.kind() != RouteKind.READ) throw new IllegalArgumentException(route.tool() + " is not a read route");
        StringBuilder path = new StringBuilder();
        Matcher m = PATH_VAR.matcher(route.pathTemplate());
        while (m.find()) {
            String name = m.group(1);
            String value = name.equals("ns") ? ns.toString() : text(input, name);
            if (value == null) throw new GatewayException(ErrorCode.DOMAIN_INVALID, "missing " + name + " for " + route.tool());
            m.appendReplacement(path, Matcher.quoteReplacement(enc(value)));
        }
        m.appendTail(path);
        List<String> query = new ArrayList<>();
        for (String q : route.queryParams()) {
            String value = text(input, q);
            if (value != null) query.add(enc(q) + "=" + enc(value));
        }
        if (!query.isEmpty()) path.append('?').append(String.join("&", query));
        return call(HttpRequest.newBuilder(Http.uri(base, path.toString())).GET(), route.tool(), ns, Kind.READ);
    }

    /**
     * A write: the ProposedAction goes to the ledger byte-for-byte as JCS (the ledger re-validates it). OM-08 D6: the
     * id this decision is logged under (the receipt's policy_decision_id) and, when OPA decided (full), its bundle hash.
     */
    public LedgerResponse postAction(UUID ns, JsonNode action, UUID decisionId, String bundleHash) {
        return postAction(ns, action, decisionId, bundleHash, false);
    }

    /** ADR-021: {@code reviewRequired} = OPA said REVIEW_REQUIRED; the ledger holds the action for maker-checker. */
    public LedgerResponse postAction(UUID ns, JsonNode action, UUID decisionId, String bundleHash, boolean reviewRequired) {
        HttpRequest.Builder req = json(Http.uri(base, "/internal/v1/ns/" + ns + "/actions"), action)
                .header("X-Policy-Decision-Id", decisionId.toString());
        if (bundleHash != null) req.header("X-Policy-Bundle-Hash", bundleHash);
        if (reviewRequired) req.header("X-Policy-Decision", "REVIEW_REQUIRED");
        return call(req, "ledger", ns, Kind.WRITE);
    }

    /** ledger-admin register_run: {ns, controls, agent_id, manifest_ref} → {run_id, ns, controls}. */
    public LedgerResponse registerRun(JsonNode registration) {
        UUID ns;
        try {
            ns = UUID.fromString(registration.path("ns").asText());
        } catch (IllegalArgumentException e) {
            throw new GatewayException(ErrorCode.DOMAIN_INVALID, "malformed parameter ns");
        }
        // The token is scoped to the registration's ns; the ledger re-checks that the body names the same one (OM-07).
        return call(json(Http.uri(base, "/admin/v1/runs"), registration), "ledger", ns, Kind.ADMIN);
    }

    /**
     * OM-10: OPA's context; ledger-internal GET …/decisions?run_id=[&break_id=]: the run's newest ACTION decisions
     * (≤ 20) plus, with a break, that break's (≤ 20).
     */
    public LedgerResponse recentDecisions(UUID ns, UUID runId, String breakId) {
        String q = "/internal/v1/ns/" + ns + "/decisions?run_id=" + runId + (breakId == null ? "" : "&break_id=" + enc(breakId));
        return call(HttpRequest.newBuilder(Http.uri(base, q)).GET(), "decision log", ns, Kind.POLICY_CONTEXT);
    }

    public LedgerResponse appendDecision(UUID ns, JsonNode entry) {
        return call(json(Http.uri(base, "/internal/v1/ns/" + ns + "/decisions"), entry), "decision log", ns, Kind.DECISION_LOG);
    }

    /** OM-17, SH-06 decision (h): one raw on-path sample (ledger-internal append_onpath_sample); off the request thread. */
    public LedgerResponse appendOnPathSample(UUID ns, JsonNode sample) {
        return call(json(Http.uri(base, "/internal/v1/ns/" + ns + "/onpath-samples"), sample), "onpath sample", ns, Kind.SAMPLE);
    }

    /** OM-12: the run's durable status (ledger-internal GET …/runs/{run_id}). */
    public LedgerResponse runStatus(UUID ns, UUID runId) {
        return call(HttpRequest.newBuilder(Http.uri(base, "/internal/v1/ns/" + ns + "/runs/" + runId)).GET(), "run state", ns, Kind.RUN_STATE);
    }

    /** OM-12: durable halt (idempotent; the ledger keeps the first reason). */
    public LedgerResponse haltRun(UUID ns, UUID runId, JsonNode haltRequest) {
        return call(json(Http.uri(base, "/internal/v1/ns/" + ns + "/runs/" + runId + ":halt"), haltRequest), "run state", ns, Kind.RUN_STATE);
    }

    /** OM-12: a decision-log write for this run was lost; the ledger's flag makes the policy context fail closed. */
    public LedgerResponse markHistoryIncomplete(UUID ns, UUID runId) {
        return call(HttpRequest.newBuilder(Http.uri(base, "/internal/v1/ns/" + ns + "/runs/" + runId + ":history-incomplete"))
                .POST(HttpRequest.BodyPublishers.noBody()), "run state", ns, Kind.RUN_STATE);
    }

    private HttpRequest.Builder json(java.net.URI uri, JsonNode body) {
        return HttpRequest.newBuilder(uri).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(CanonicalJson.canonicalize(body), StandardCharsets.UTF_8));
    }

    private LedgerResponse call(HttpRequest.Builder req, String what, UUID ns, Kind kind) {
        long start = System.nanoTime();
        String status = "error";
        try {
            LedgerResponse r = send(req, what, ns);
            status = Integer.toString(r.status());
            return r;
        } finally {
            long nanos = System.nanoTime() - start;
            String tool = com.secondline.gateway.observe.OnPathContext.tool();
            meters.timer("gateway.ledger.call", "tool", tool, "kind", kind.tag, "status", status).record(nanos, java.util.concurrent.TimeUnit.NANOSECONDS);
            if (kind == Kind.READ || kind == Kind.WRITE) com.secondline.gateway.observe.OnPathContext.addLedger(nanos);
            else if (kind == Kind.DECISION_LOG) com.secondline.gateway.observe.OnPathContext.addDecisionLog(nanos);
        }
    }

    private LedgerResponse send(HttpRequest.Builder req, String what, UUID ns) {
        try {
            trace.inject((k, v) -> {
                if ("traceparent".equals(k) && v != null && v.length() <= 64) req.setHeader(k, v); // never tracestate (free text)
            });
        } catch (RuntimeException e) {
            // tracing never changes an outcome: the call goes out untraced
        }
        Http.Answer a = Http.send(req.header("Authorization", "Bearer " + tokens.bearer(ns))
                .header("Accept", "application/json"), timeout, what);
        if (a.status() >= 300 && a.status() < 400) throw Http.unavailable(what, null); // a redirect is never an outcome
        if (a.status() >= 400 && !SCHEMAS.validate("error_response.schema.json", a.body()).isEmpty()) {
            throw Http.unavailable(what, null); // not a contract error: a wrong path, a proxy page, a grader-only code
        }
        return new LedgerResponse(a.status(), a.body());
    }

    private static String text(JsonNode input, String field) {
        JsonNode v = input.get(field);
        return v == null || v.isNull() ? null : v.asText();
    }

    private static String enc(String v) {
        return URLEncoder.encode(v, StandardCharsets.UTF_8).replace("+", "%20");
    }
}
