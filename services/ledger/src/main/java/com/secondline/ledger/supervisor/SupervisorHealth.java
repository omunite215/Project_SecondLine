package com.secondline.ledger.supervisor;

/**
 * OM-30 (ADR-014 Addendum D): is the detective layer watching? Read on every monitor/full commit, so an
 * implementation answers from a cached reading and never makes a network call on the commit path (H2's span).
 */
@FunctionalInterface
public interface SupervisorHealth {
    enum State { HEALTHY, UNHEALTHY, NOT_CONFIGURED }

    /** A reason is free text for logs and the audit line; it never names a run, a token or event content. */
    record Reading(State state, String reason) {
        public static Reading healthy() {
            return new Reading(State.HEALTHY, "");
        }

        public static Reading unhealthy(String reason) {
            return new Reading(State.UNHEALTHY, reason);
        }

        /** No Kafka configured: no events are published, so no supervisor can be watching. */
        public static Reading notConfigured() {
            return new Reading(State.NOT_CONFIGURED, "no Kafka bootstrap: events stay in the outbox, nothing consumes them");
        }
    }

    Reading current();
}
