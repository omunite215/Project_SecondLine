package com.secondline.gateway.client;

import java.util.function.BiConsumer;

/**
 * OM-17 §18: W3C trace context for outgoing ledger calls (the JDK HttpClient isn't instrumented). LedgerClient forwards
 * only {@code traceparent} (ids + flags), never tracestate or baggage (free text) or a header it sets itself. The
 * context is always the gateway's own: inbound agent trace headers are dropped by UntrustedTraceContextFilter.
 */
@FunctionalInterface
public interface TraceHeaders {
    TraceHeaders NONE = h -> {};

    void inject(BiConsumer<String, String> header);
}
