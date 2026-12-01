package com.secondline.gateway.guard;

import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

/** Test-only DurableRuns: the ledger's agent_runs semantics (monotonic halt, first reason kept) in memory. */
public final class FakeDurableRuns implements DurableRuns {
    private final Map<UUID, String> halts = new ConcurrentHashMap<>();
    public volatile boolean down;
    public final AtomicInteger statusReads = new AtomicInteger();

    @Override
    public State status(UUID ns, UUID run) {
        statusReads.incrementAndGet();
        if (down) throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "ledger down (test)");
        return state(run);
    }

    @Override
    public State halt(UUID ns, UUID run, String reason, String invariant) {
        if (down) throw new GatewayException(ErrorCode.RETRYABLE_UNAVAILABLE, "ledger down (test)");
        halts.putIfAbsent(run, reason);
        return state(run);
    }

    private State state(UUID run) {
        String r = halts.get(run);
        var body = Contracts.MAPPER.createObjectNode().put("run_id", run.toString()).put("status", r == null ? "ACTIVE" : "HALTED");
        if (r != null) body.put("halt_reason", r).put("halted_at", "2026-12-01T10:00:00Z");
        body.put("history_incomplete", false);
        return new State(r != null, r, body);
    }
}
