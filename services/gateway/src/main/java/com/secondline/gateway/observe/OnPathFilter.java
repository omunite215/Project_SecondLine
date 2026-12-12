package com.secondline.gateway.observe;

import com.secondline.gateway.route.ToolRoute;
import com.secondline.gateway.route.ToolRoutes;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Clock;
import java.time.Duration;
import java.time.temporal.ChronoUnit;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * gateway.onpath (G13, MET-09, NFR-08): request received → response sent for every tool call, so it includes body
 * parsing, the pipeline and serialisation, and excludes the MCP hop (ADR-013). It is the H2 latency source: its
 * boundaries don't move without SH-06 sign-off. Tags: tool (a §10 name or "unknown", so random paths can't
 * explode cardinality) and the HTTP status.
 * OM-17, SH-06 decision (h): the same nanoTime pair also becomes the call's raw on-path sample (verified runs only),
 * handed to the sink after the timer stopped; the H2(3) p99 is computed from those samples, never from the histogram.
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class OnPathFilter extends OncePerRequestFilter {
    static final Duration[] SLO = {Duration.ofMillis(1), Duration.ofMillis(2), Duration.ofMillis(5), Duration.ofMillis(10),
            Duration.ofMillis(20), Duration.ofMillis(50), Duration.ofMillis(100), Duration.ofMillis(200), Duration.ofMillis(500)};
    private static final Pattern TOOL_PATH = Pattern.compile("^/v1/runs/[^/]+/tools/([^/]+)$");
    private static final Set<String> TOOLS = ToolRoutes.all().stream().map(ToolRoute::tool).collect(Collectors.toUnmodifiableSet());

    /** Request attribute the controller sets to the verified run's condition (OM-17); absent = "none" (token refused). */
    public static final String CONTROLS = "sl.controls";
    private static final Set<String> CONDITIONS = Set.of("off", "monitor", "full");

    private final MeterRegistry meters;
    private final OnPathSampleSink samples;
    private final Clock clock;

    @Autowired
    public OnPathFilter(MeterRegistry meters, OnPathSampleSink samples, Clock clock) {
        this.meters = meters;
        this.samples = samples;
        this.clock = clock;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        return !TOOL_PATH.matcher(request.getRequestURI()).matches();
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        Matcher m = TOOL_PATH.matcher(req.getRequestURI());
        String tool = m.matches() && TOOLS.contains(m.group(1)) ? m.group(1) : "unknown";
        OnPathContext.begin(tool);
        long start = System.nanoTime();
        try {
            chain.doFilter(req, res);
        } finally {
            long nanos = System.nanoTime() - start; // the one measurement: histogram and sample both use it
            try {
                Object c = req.getAttribute(CONTROLS);
                OnPathContext.State ctx = OnPathContext.state();
                String controls = c instanceof String s && CONDITIONS.contains(s) ? s : "none";
                Timer.builder("gateway.onpath").description("tool call, request received to response sent (H2)")
                        .tag("tool", tool).tag("status", Integer.toString(res.getStatus())).tag("controls", controls)
                        .publishPercentileHistogram().serviceLevelObjectives(SLO)
                        .register(meters).record(Duration.ofNanos(nanos));
                if (ctx != null && ctx.runId != null && ctx.ns != null && ctx.requestId != null && CONDITIONS.contains(ctx.controls)) {
                    sample(ctx, tool, res.getStatus(), ctx.controls, nanos);
                }
            } finally {
                OnPathContext.end();
            }
        }
    }

    private void sample(OnPathContext.State ctx, String tool, int status, String controls, long nanos) {
        try {
            ObjectNode s = Contracts.MAPPER.createObjectNode().put("request_id", ctx.requestId.toString()).put("run_id", ctx.runId.toString())
                    .put("tool", tool).put("http_status", status).put("controls", controls).put("onpath_ms", ms(nanos))
                    .put("ledger_ms", ms(ctx.ledgerNanos)).put("decision_log_ms", ms(ctx.decisionLogNanos))
                    .put("at", clock.instant().truncatedTo(ChronoUnit.MILLIS).toString());
            samples.submit(ctx.ns, s);
        } catch (RuntimeException e) {
            meters.counter("gateway.onpath_sample_missed").increment(); // a lost sample never changes the response
        }
    }

    /** ms with 3 decimals (µs), truncated: a duration, not money, so no rounding rule applies beyond dropping sub-µs. */
    static String ms(long nanos) {
        return new BigDecimal(Math.max(0, nanos)).movePointLeft(6).setScale(3, RoundingMode.DOWN).toPlainString();
    }
}
