package com.secondline.gateway.observe;

import java.util.UUID;

/**
 * OM-17, SH-06 decisions (c) and (h): what one tool call's on-path sample needs, held for exactly that call on its
 * request thread. OnPathFilter opens it before the chain and closes it in `finally`; the controller sets the request id,
 * the pipeline marks the run once the token proved it, and LedgerClient adds the ledger time it spends. Outside a tool
 * call every method is a no-op, so nothing here can fail a request.
 */
public final class OnPathContext {
    static final class State {
        final String tool;
        UUID requestId;
        UUID ns;
        UUID runId;
        String controls;
        long ledgerNanos;
        long decisionLogNanos;

        State(String tool) {
            this.tool = tool;
        }
    }

    private static final ThreadLocal<State> CURRENT = new ThreadLocal<>();

    private OnPathContext() {}

    public static void begin(String tool) {
        CURRENT.set(new State(tool));
    }

    public static void end() {
        CURRENT.remove();
    }

    public static boolean active() {
        return CURRENT.get() != null;
    }

    static State state() {
        return CURRENT.get();
    }

    /** The tool of the call in progress, or "none" outside one (a bounded metric tag). */
    public static String tool() {
        State s = CURRENT.get();
        return s == null ? "none" : s.tool;
    }

    public static void requestId(UUID id) {
        State s = CURRENT.get();
        if (s != null) s.requestId = id;
    }

    /** Only after the run token verified: a sample is never written for a run nobody proved. */
    public static void verified(UUID ns, UUID runId, String controls) {
        State s = CURRENT.get();
        if (s != null) {
            s.ns = ns;
            s.runId = runId;
            s.controls = controls;
        }
    }

    /** Time inside LedgerClient read / postAction (decision c). */
    public static void addLedger(long nanos) {
        State s = CURRENT.get();
        if (s != null) s.ledgerNanos += nanos;
    }

    /** Time inside the decision-log append, kept apart from ledger time. */
    public static void addDecisionLog(long nanos) {
        State s = CURRENT.get();
        if (s != null) s.decisionLogNanos += nanos;
    }

    public static long ledgerNanos() {
        State s = CURRENT.get();
        return s == null ? 0 : s.ledgerNanos;
    }

    public static long decisionLogNanos() {
        State s = CURRENT.get();
        return s == null ? 0 : s.decisionLogNanos;
    }
}
