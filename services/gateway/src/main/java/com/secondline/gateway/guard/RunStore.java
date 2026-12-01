package com.secondline.gateway.guard;

import java.time.Duration;
import java.util.UUID;

/** The fast, non-authoritative mirror of a run's budget and halt state (Redis in production). Every call may throw
 * {@link StoreUnavailable}; callers then fall back to the ledger or fail closed. */
public interface RunStore {
    record Counts(long calls, long cost, long startMillis) {}

    /** Atomically +1 call, +cost units, and remember the first-call time; refreshes the TTL. */
    Counts count(UUID run, int cost, long nowMillis, Duration ttl);

    String haltReason(UUID run);

    /** Keeps an existing reason (first one wins). */
    void setHalt(UUID run, String reason, Duration ttl);

    /** The run's C_msg, storing {@code capIfAbsent} on first use. */
    long messageCap(UUID run, long capIfAbsent, Duration ttl);

    /** The stored C_msg, or null before first use. */
    Long messageCap(UUID run);

    long incrMessages(UUID run, Duration ttl);

    /** A lock token, or null when another holder has it. */
    String tryLock(UUID run, Duration lease);

    /** Releases only if {@code token} still holds the lock. */
    void unlock(UUID run, String token);
}
