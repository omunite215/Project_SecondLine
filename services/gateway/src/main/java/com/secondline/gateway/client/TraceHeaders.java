package com.secondline.gateway.client;

import java.util.function.BiConsumer;

/**
 * OM-17 §18: W3C trace context for outgoing ledger calls (the JDK HttpClient isn't instrumented). LedgerClient forwards
 * only {@code traceparent} and {@code tracestate}: never baggage (free-form) and never a header it sets itself.
 */
@FunctionalInterface
public interface TraceHeaders {
    TraceHeaders NONE = h -> {};

    void inject(BiConsumer<String, String> header);
}
