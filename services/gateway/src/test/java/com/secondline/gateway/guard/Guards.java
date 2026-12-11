package com.secondline.gateway.guard;

import java.time.Clock;
import java.time.Duration;

/** Test-only: a DurableRunGuard on in-memory store + durable fakes, so pipeline tests test the pipeline, not Redis. */
public final class Guards {
    private Guards() {}

    public static DurableRunGuard memory(int maxCalls) {
        return memory(maxCalls, new MemoryRunStore(), new FakeDurableRuns(), Clock.systemUTC());
    }

    public static DurableRunGuard memory(int maxCalls, RunStore store, DurableRuns durable, Clock clock) {
        return new DurableRunGuard(store, durable, new RunLimits(maxCalls, Duration.ofHours(2), 100_000, Duration.ofHours(3)), clock);
    }
}
