package com.secondline.ledger.supervisor;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.atomic.AtomicReference;

/**
 * OM-35 (ADR-024 Addendum A, review #201): the latest heartbeat the supervisor posted, kept in memory with the time the
 * ledger received it. Live only while that heartbeat says {@code live} and is at most {@code staleAfter} old (15 s, the
 * Addendum D value); never received, stale or {@code not_evaluated} all read not live. Self-report by an authenticated,
 * honest-but-fallible detective: it catches a stalled, crashed or mis-configured supervisor, not a malicious one.
 * No financial state, no receipt, no outbox event; a ledger restart forgets it (reads not live until the next beat).
 */
public final class SupervisorI9Reading implements SupervisorI9 {
    public static final String LIVE = "live";

    private record Beat(String mode, Instant receivedAt) { }

    private final Clock clock;
    private final Duration staleAfter;
    private final AtomicReference<Beat> last = new AtomicReference<>();

    public SupervisorI9Reading(Clock clock, Duration staleAfter) {
        this.clock = clock;
        this.staleAfter = staleAfter;
    }

    /** {@code i9Mode} is a schema-checked heartbeat's {@code i9_mode}. */
    public void accept(String i9Mode) {
        last.set(new Beat(i9Mode, clock.instant()));
    }

    @Override
    public boolean live() {
        Beat b = last.get();
        if (b == null || !LIVE.equals(b.mode())) return false;
        Duration age = Duration.between(b.receivedAt(), clock.instant());
        return !age.isNegative() && age.compareTo(staleAfter) <= 0;
    }
}
