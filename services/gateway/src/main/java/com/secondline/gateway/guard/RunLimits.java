package com.secondline.gateway.guard;

import java.time.Duration;

/**
 * Harness-safety caps per run (ADR-014: generous, on in every condition). PLANNED defaults until SH-10 sets them.
 * {@code ttl} bounds how long Redis keeps a run's keys; it must exceed {@code maxWall}.
 */
public record RunLimits(int maxCalls, Duration maxWall, long maxCost, Duration ttl) {
    public RunLimits {
        if (maxCalls < 1 || maxCost < 1 || maxWall.isNegative() || maxWall.isZero() || ttl.compareTo(maxWall) <= 0) {
            throw new IllegalArgumentException("run limits must be positive and ttl > maxWall");
        }
    }
}
