package com.secondline.ledger.supervisor;

/**
 * OM-35 (ADR-024 Addendum A): is the supervisor's I9 evaluation observed live right now? Read on every monitor/full
 * commit and at :end-check, so an implementation answers from memory and never makes a network call.
 */
@FunctionalInterface
public interface SupervisorI9 {
    boolean live();
}
