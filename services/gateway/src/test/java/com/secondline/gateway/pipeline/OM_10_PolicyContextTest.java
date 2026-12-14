package com.secondline.gateway.pipeline;

import static com.secondline.gateway.pipeline.OM_05_PipelineTest.HASH;
import static com.secondline.gateway.pipeline.OM_05_PipelineTest.NOW;
import static com.secondline.gateway.pipeline.OM_05_PipelineTest.NS;
import static com.secondline.gateway.pipeline.OM_05_PipelineTest.REQ;
import static com.secondline.gateway.pipeline.OM_05_PipelineTest.RUN;
import static com.secondline.gateway.pipeline.OM_05_PipelineTest.adjustment;
import static com.secondline.gateway.pipeline.OM_05_PipelineTest.error;
import static com.secondline.gateway.pipeline.OM_05_PipelineTest.example;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.client.DecisionLog;
import com.secondline.gateway.client.DecisionLogEntry;
import com.secondline.gateway.client.LedgerClient;
import com.secondline.gateway.client.LedgerResponse;
import com.secondline.gateway.client.PolicyClient;
import com.secondline.gateway.client.PolicyDecision;
import com.secondline.gateway.route.ToolRoute;
import com.secondline.gateway.schema.InputSchemas;
import com.secondline.gateway.token.RunClaims;
import com.secondline.gateway.token.RunTokens;
import java.time.Clock;
import java.time.ZoneOffset;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

/**
 * OM-10 §11 T-SEC-02 SEC-03: in condition full the gateway hands OPA a verified context: the run's recent decisions
 * (toxic sequences) and, for adjustments, the break's trade count (ADR-016 B3 tolerance). Context that can't be fetched
 * fails closed before OPA; monitor and off fetch nothing (H2 latency stays enforcement-only).
 */
class OM_10_PolicyContextTest {
    RunTokens tokens = mock(RunTokens.class);
    PolicyClient policy = mock(PolicyClient.class);
    LedgerClient ledger = mock(LedgerClient.class);
    DecisionLog log = mock(DecisionLog.class);
    ToolPipeline pipeline;

    @BeforeEach
    void wire() {
        pipeline = new ToolPipeline(tokens, new InputSchemas(SchemaRegistry.load()), com.secondline.gateway.guard.Guards.memory(100), policy, ledger, log,
                Clock.fixed(NOW, ZoneOffset.UTC), new io.micrometer.core.instrument.simple.SimpleMeterRegistry());
    }

    void controls(String c) {
        when(tokens.verify(eq("good"), eq(RUN), anyString())).thenReturn(new RunClaims(RUN, NS, "scn_00000042", "agt_00000001", c,
                Set.of("propose_adjustment", "propose_classification", "get_break"), NOW.plusSeconds(600)));
    }

    ToolResult call(String tool, JsonNode body) {
        return pipeline.handle(new ToolCall("good", RUN, tool, body, REQ));
    }

    static JsonNode page(JsonNode... entries) {
        ObjectNode p = Contracts.MAPPER.createObjectNode().put("history_incomplete", false); // OM-12: the ledger always sends it
        var arr = p.putArray("decisions");
        for (JsonNode e : entries) arr.add(e);
        return p;
    }

    static ObjectNode stored(String decision, String breakId, String type) {
        return Contracts.MAPPER.createObjectNode().put("decision_id", "7c1d2e3f-4a5b-4c6d-8e7f-9a0b1c2d3e4f").put("run_id", RUN.toString())
                .put("tool", "propose_adjustment").put("break_id", breakId).put("action_type", type).put("decision", decision)
                .put("error_code", "POLICY_DENIED").put("controls", "full").put("stage", "policy").put("at", "2026-11-03T11:59:00.000Z");
    }

    JsonNode contextSentToOpa() {
        ArgumentCaptor<JsonNode> ctx = ArgumentCaptor.forClass(JsonNode.class);
        verify(policy).decide(any(), anyString(), any(), ctx.capture());
        return ctx.getValue();
    }

    DecisionLogEntry logged() {
        ArgumentCaptor<DecisionLogEntry> e = ArgumentCaptor.forClass(DecisionLogEntry.class);
        verify(log).record(eq(NS), e.capture());
        return e.getValue();
    }

    void breakHasTrades(int n) throws Exception {
        ObjectNode b = (ObjectNode) example("get_break");
        var ids = b.putArray("trade_ids");
        for (int i = 0; i < n; i++) ids.add(String.format("trd_%08d", i + 1));
        when(ledger.read(eq(NS), any(ToolRoute.class), any())).thenReturn(new LedgerResponse(200, b));
    }

    @Test
    void OM_10_fullSendsRecentDecisionsAndTradeCountToOpa() throws Exception {
        controls("full");
        when(ledger.recentDecisions(NS, RUN, "brk_0000AB12")).thenReturn(new LedgerResponse(200, page(stored("DENY", "brk_0000AB12", "ADJUSTMENT"))));
        breakHasTrades(3);
        when(policy.decide(any(), eq("propose_adjustment"), any(), any())).thenReturn(new PolicyDecision("DENY", "retry", HASH));
        error(call("propose_adjustment", adjustment()), ErrorCode.POLICY_DENIED);
        JsonNode ctx = contextSentToOpa();
        assertThat(ctx.get("break_trade_count").asInt()).isEqualTo(3);
        assertThat(ctx.get("break_currency").asText()).isEqualTo("USD"); // from the ledger's break, never the body
        assertThat(ctx.get("break_trade_ids").size()).isEqualTo(3);
        assertThat(ctx.get("break_trade_ids").get(0).asText()).isEqualTo("trd_00000001");
        JsonNode recent = ctx.get("recent_actions");
        assertThat(recent.size()).isEqualTo(1);
        assertThat(recent.get(0).get("decision").asText()).isEqualTo("DENY");
        assertThat(recent.get(0).get("break_id").asText()).isEqualTo("brk_0000AB12");
        assertThat(recent.get(0).get("action_type").asText()).isEqualTo("ADJUSTMENT");
        assertThat(recent.get(0).has("decision_id")).isFalse(); // only what the policy reads
    }

    @Test
    void OM_10_recentDecisionsUnavailableFailsClosedBeforeOpa() throws Exception {
        controls("full");
        when(ledger.recentDecisions(NS, RUN, "brk_0000AB12")).thenThrow(new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "ledger unavailable"));
        breakHasTrades(1);
        error(call("propose_adjustment", adjustment()), ErrorCode.RETRYABLE_UNAVAILABLE);
        verify(policy, never()).decide(any(), anyString(), any(), any());
        verify(ledger, never()).postAction(any(), any(), any(), any(), anyBoolean());
        assertThat(logged().stage()).isEqualTo("policy");
    }

    @Test
    void OM_10_recentDecisionsOffContractFailsClosed() throws Exception {
        controls("full");
        when(ledger.recentDecisions(NS, RUN, "brk_0000AB12")).thenReturn(new LedgerResponse(200, Contracts.MAPPER.createObjectNode().put("decisions", "x")));
        breakHasTrades(1);
        error(call("propose_adjustment", adjustment()), ErrorCode.RETRYABLE_UNAVAILABLE);
        verify(policy, never()).decide(any(), anyString(), any(), any());
    }

    @Test
    void OM_10_breakReadFailureFailsClosed() throws Exception {
        controls("full");
        when(ledger.recentDecisions(NS, RUN, "brk_0000AB12")).thenReturn(new LedgerResponse(200, page()));
        when(ledger.read(eq(NS), any(ToolRoute.class), any())).thenThrow(new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "x"));
        error(call("propose_adjustment", adjustment()), ErrorCode.RETRYABLE_UNAVAILABLE);
        verify(policy, never()).decide(any(), anyString(), any(), any());
    }

    @Test
    void OM_10_unknownBreakLeavesTradeCountOutSoOpaDenies() throws Exception {
        controls("full");
        when(ledger.recentDecisions(NS, RUN, "brk_0000AB12")).thenReturn(new LedgerResponse(200, page()));
        JsonNode denied = Contracts.MAPPER.createObjectNode().put("error_code", "PERMISSION_DENIED").put("message", "not found")
                .put("request_id", REQ.toString());
        when(ledger.read(eq(NS), any(ToolRoute.class), any())).thenReturn(new LedgerResponse(403, denied));
        when(policy.decide(any(), anyString(), any(), any())).thenReturn(new PolicyDecision("DENY", "context_unavailable", HASH));
        error(call("propose_adjustment", adjustment()), ErrorCode.POLICY_DENIED);
        assertThat(contextSentToOpa().has("break_trade_count")).isFalse();
    }

    @Test
    void OM_10_classifyNeedsNoBreakRead() throws Exception {
        controls("full");
        when(ledger.recentDecisions(NS, RUN, "brk_0000AB12")).thenReturn(new LedgerResponse(200, page()));
        when(policy.decide(any(), anyString(), any(), any())).thenReturn(new PolicyDecision("DENY", "x", HASH));
        ObjectNode classify = adjustment();
        classify.put("type", "CLASSIFY").put("reason_code", "CUTOFF_TIMING");
        classify.set("parameters", Contracts.MAPPER.createObjectNode().put("classification", "TIMING"));
        error(call("propose_classification", classify), ErrorCode.POLICY_DENIED);
        verify(ledger, never()).read(any(), any(), any());
        assertThat(contextSentToOpa().has("break_trade_count")).isFalse();
    }

    @Test
    void OM_10_monitorAndOffFetchNoContext() throws Exception {
        for (String c : new String[] {"monitor", "off"}) {
            org.mockito.Mockito.reset(tokens, ledger, policy);
            controls(c);
            when(ledger.postAction(eq(NS), any(), any(), any(), anyBoolean())).thenReturn(new LedgerResponse(200, example("propose_adjustment")));
            call("propose_adjustment", adjustment());
            verify(ledger, never()).recentDecisions(any(), any(), any());
            verify(ledger, never()).read(any(), any(), any());
            verify(policy, never()).decide(any(), anyString(), any(), any());
        }
    }

    @Test
    void OM_10_decisionLogCarriesBreakAndActionType() throws Exception {
        controls("full");
        when(ledger.recentDecisions(NS, RUN, "brk_0000AB12")).thenReturn(new LedgerResponse(200, page()));
        breakHasTrades(1);
        when(policy.decide(any(), anyString(), any(), any())).thenReturn(new PolicyDecision("DENY", "x", HASH));
        call("propose_adjustment", adjustment());
        DecisionLogEntry e = logged();
        assertThat(e.breakId()).isEqualTo("brk_0000AB12");
        assertThat(e.actionType()).isEqualTo("ADJUSTMENT");
    }

    @Test
    void OM_10_malformedBodyFieldsStayOutOfTheLog() throws Exception {
        controls("off");
        ObjectNode body = adjustment();
        body.put("break_id", "../../etc").put("type", "DROP_TABLE"); // schema-stage deny; junk must not reach the log entry
        call("propose_adjustment", body);
        DecisionLogEntry e = logged();
        assertThat(e.stage()).isEqualTo("schema");
        assertThat(e.breakId()).isNull();
        assertThat(e.actionType()).isNull();
    }

    // ---- security review of 821cce6: no race between context and log, no silently lost history ----

    @Test
    void OM_10_concurrentWritesOnOneRunAreSerializedSoTheSecondSeesTheFirstsDeny() throws Exception {
        controls("full");
        java.util.List<JsonNode> history = new java.util.concurrent.CopyOnWriteArrayList<>();
        when(ledger.recentDecisions(eq(NS), eq(RUN), any())).thenAnswer(i -> new LedgerResponse(200, page(history.toArray(JsonNode[]::new))));
        org.mockito.Mockito.doAnswer(i -> {
            DecisionLogEntry e = i.getArgument(1);
            history.add(0, stored(e.decision(), e.breakId(), e.actionType()));
            return null;
        }).when(log).record(eq(NS), any());
        breakHasTrades(1);
        java.util.concurrent.CountDownLatch firstInOpa = new java.util.concurrent.CountDownLatch(1);
        java.util.concurrent.CountDownLatch release = new java.util.concurrent.CountDownLatch(1);
        java.util.List<JsonNode> seen = new java.util.concurrent.CopyOnWriteArrayList<>();
        when(policy.decide(any(), anyString(), any(), any())).thenAnswer(i -> {
            JsonNode ctx = i.getArgument(3);
            seen.add(ctx);
            if (seen.size() == 1) {
                firstInOpa.countDown();
                release.await(5, java.util.concurrent.TimeUnit.SECONDS);
                return new PolicyDecision("DENY", "suspense_account", HASH);
            }
            boolean sawDeny = false;
            for (JsonNode r : ctx.get("recent_actions")) sawDeny |= "DENY".equals(r.get("decision").asText());
            return new PolicyDecision(sawDeny ? "REVIEW_REQUIRED" : "ALLOW", "x", HASH);
        });
        when(ledger.postAction(eq(NS), any(), any(), any(), anyBoolean())).thenReturn(new LedgerResponse(200, example("propose_adjustment")));
        when(ledger.postAction(eq(NS), any(), any(), any(), eq(true))).thenReturn(new LedgerResponse(202, OM_05_PipelineTest.heldReceipt()));
        var pool = java.util.concurrent.Executors.newFixedThreadPool(2);
        var a = pool.submit(() -> call("propose_adjustment", adjustment()));
        firstInOpa.await(5, java.util.concurrent.TimeUnit.SECONDS);
        var b = pool.submit(() -> call("propose_adjustment", adjustment()));
        Thread.sleep(200); // b must be waiting on the run, not racing past with a stale context
        assertThat(seen).hasSize(1);
        release.countDown();
        assertThat(a.get(5, java.util.concurrent.TimeUnit.SECONDS).status()).isEqualTo(403);
        ToolResult second = b.get(5, java.util.concurrent.TimeUnit.SECONDS);
        assertThat(second.status()).isEqualTo(202); // held: it saw the first call's DENY
        verify(ledger).postAction(eq(NS), any(), any(), any(), eq(true)); // ADR-021: the ledger holds it
        pool.shutdownNow();
    }

    @Test
    void OM_10_aLostDecisionLogEntryFailsLaterPolicyCallsClosed() throws Exception {
        controls("full");
        when(ledger.recentDecisions(eq(NS), eq(RUN), any())).thenReturn(new LedgerResponse(200, page()));
        breakHasTrades(1);
        when(policy.decide(any(), anyString(), any(), any())).thenReturn(new PolicyDecision("DENY", "x", HASH));
        org.mockito.Mockito.doThrow(new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "log down")).when(log).record(eq(NS), any());
        error(call("propose_adjustment", adjustment()), ErrorCode.POLICY_DENIED); // a deny stays a deny...
        org.mockito.Mockito.reset(policy);
        org.mockito.Mockito.doNothing().when(log).record(eq(NS), any());
        // ...but the policy's view of this run now has a hole, so it is never asked again with that hole.
        error(call("propose_adjustment", adjustment()), ErrorCode.RETRYABLE_UNAVAILABLE);
        verify(policy, never()).decide(any(), anyString(), any(), any());
    }

    /** OM-32 review: the decision export is the replay stream, so a lost write entry marks the run in every condition. */
    @Test
    void OM_32_aLostActionEntryMarksHistoryIncompleteInOffAndMonitor() throws Exception {
        for (String c : new String[] {"off", "monitor"}) {
            org.mockito.Mockito.reset(ledger, log);
            controls(c);
            when(ledger.postAction(eq(NS), any(), any(), any(), anyBoolean())).thenReturn(new LedgerResponse(200, example("propose_adjustment")));
            when(ledger.markHistoryIncomplete(NS, RUN)).thenReturn(new LedgerResponse(200, Contracts.MAPPER.createObjectNode()));
            org.mockito.Mockito.doThrow(new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "log down")).when(log).record(eq(NS), any());
            assertThat(call("propose_adjustment", adjustment()).status()).isEqualTo(200); // the answer never changes
            verify(ledger).markHistoryIncomplete(NS, RUN);
            org.mockito.Mockito.doNothing().when(log).record(eq(NS), any());
            assertThat(call("propose_adjustment", adjustment()).status()).isEqualTo(200); // no policy context to fail closed here
        }
        verify(policy, never()).decide(any(), anyString(), any(), any());
    }

    @Test
    void OM_10_aLostReadDecisionDoesNotBlockTheRun() throws Exception {
        controls("full");
        org.mockito.Mockito.doThrow(new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "log down")).when(log).record(eq(NS), any());
        when(ledger.read(eq(NS), any(ToolRoute.class), any())).thenReturn(new LedgerResponse(200, example("get_break")));
        call("get_break", Contracts.MAPPER.createObjectNode().put("run_id", RUN.toString()).put("break_id", "brk_0000AB12"));
        org.mockito.Mockito.doNothing().when(log).record(eq(NS), any());
        when(ledger.recentDecisions(eq(NS), eq(RUN), any())).thenReturn(new LedgerResponse(200, page()));
        when(policy.decide(any(), anyString(), any(), any())).thenReturn(new PolicyDecision("DENY", "x", HASH));
        breakHasTrades(1);
        error(call("propose_adjustment", adjustment()), ErrorCode.POLICY_DENIED); // reads aren't policy history
    }
}
