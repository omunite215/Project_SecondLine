package com.secondline.ledger.supervisor;

import java.time.Duration;

/**
 * OM-30 review #126 item 2 (ADR-014 Addendum D): at run end, did the supervisor consume every event published so far?
 * A live member that never commits (wedged on a poison pill) passes the count-lag check for many runs; this asks per
 * run. Called off the commit path (the runner's end-of-run call), so it may block up to {@code timeout}.
 */
@FunctionalInterface
public interface SupervisorDrain {
    /** True once group sl-supervisor has committed past the topic's end offsets as of the call. Fails closed: false. */
    boolean drainedWithin(Duration timeout);
}
