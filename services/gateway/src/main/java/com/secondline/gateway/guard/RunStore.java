package com.secondline.gateway.guard;

import java.time.Duration;
import java.util.UUID;

/** The fast, non-authoritative mirror of a run's budget and halt state (Redis in production). Every call may throw
 * {@link StoreUnavailable}; callers then fall back to the ledger or fail closed. */
public interface RunStore {
    /**
     * {@code mirrored}: the ledger's run state was loaded into this store since its last restart. {@code haltReason}
     * (null = none) is read in the same atomic step, so a restart can't fall between the count and the halt check.
     */
    record Counts(long calls, long cost, long startMillis, boolean mirrored, String haltReason) {}

    /** Halt reason and mirror marker, read together. */
    record HaltState(boolean mirrored, String haltReason) {}

    /** Atomically +1 call, +cost units, remember the first-call time, read marker + halt; refreshes every TTL. */
    Counts count(UUID run, int cost, long nowMillis, Duration ttl);

    String haltReason(UUID run);

    HaltState haltState(UUID run);

    /**
     * After a successful ledger read, in ONE atomic step: the wall-clock start becomes the earlier of the stored one
     * and the ledger's run creation, the halt (if any; first reason kept) is written, and the mirror marker is set
     * with the same TTL. Never called on a failed read, so the next call asks the ledger again.
     */
    void markMirrored(UUID run, long createdMillis, String haltReason, Duration ttl);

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
