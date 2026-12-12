package com.secondline.ledger.observe;

import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.api.common.Attributes;
import io.opentelemetry.api.common.AttributesBuilder;
import io.opentelemetry.sdk.common.CompletableResultCode;
import io.opentelemetry.sdk.trace.data.DelegatingSpanData;
import io.opentelemetry.sdk.trace.data.EventData;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import java.util.Collection;
import java.util.List;
import java.util.Set;

/**
 * OM-17 (the gateway's OM-15 rules, parity-tested): every span leaves the ledger with allowlisted attribute keys only (span, event and link
 * attributes) and a status code without its description. Anything else (a header, a token, a truth field, free text) is dropped before export, whoever tagged it.
 * Wrapped around every SpanExporter bean by {@link SpanExporterAllowlist}. A copy of the gateway's class (no shared
 * runtime module between the two services); OM_17_LedgerSpanAllowlistTest keeps the two in step.
 */
public final class FilteringSpanExporter implements SpanExporter {
    /** The gateway's keys plus the ledger's action-span tags (OM-17: tx_id = ledger_transaction_id, decision). */
    public static final Set<String> ALLOWED = Set.of(
            "run_id", "action_id", "tool", "status", "tx_id", "decision",
            // no "error" (can carry the exception message), no "http.url" (the client-chosen raw path); `uri` is the template
            "method", "uri", "outcome", "exception",
            "exception.type"); // never exception.message: free text that can carry what the log redaction masks

    /**
     * OM-17 (OM-15 audit note 2): exported span names are `http <method>` + a URI TEMPLATE, or a fixed lower-case name.
     * A segment that looks like an id (UUID, long hex/digits) never passes; anything else becomes "span".
     */
    public static final String SPAN_NAME = "^(http [a-z]+( /[A-Za-z0-9_{}/:.-]*)?|[a-z][a-z0-9_.-]{0,62})$";
    public static final String EVENT_NAME = "^[a-z][a-z0-9_.]{0,62}$";
    private static final java.util.regex.Pattern NAME = java.util.regex.Pattern.compile(SPAN_NAME);
    private static final java.util.regex.Pattern EVENT = java.util.regex.Pattern.compile(EVENT_NAME);
    private static final java.util.regex.Pattern ID_LIKE = java.util.regex.Pattern.compile("[0-9a-fA-F]{8}-|[0-9a-fA-F]{12,}|[0-9]{6,}");
    private static final AttributeKey<String> SERVICE_NAME = AttributeKey.stringKey("service.name");

    private final SpanExporter delegate;

    public FilteringSpanExporter(SpanExporter delegate) {
        this.delegate = delegate;
    }

    public SpanExporter delegate() {
        return delegate;
    }

    static String name(String n) {
        return n != null && NAME.matcher(n).matches() && !ID_LIKE.matcher(n).find() ? n : "span";
    }

    static String eventName(String n) {
        return n != null && EVENT.matcher(n).matches() ? n : "event";
    }

    /** OM-17 (OM-15 audit note 2): host, process, command line and SDK details never leave; only service.name. */
    static io.opentelemetry.sdk.resources.Resource resource(io.opentelemetry.sdk.resources.Resource r) {
        String svc = r.getAttribute(SERVICE_NAME);
        return io.opentelemetry.sdk.resources.Resource.create(svc == null ? Attributes.empty() : Attributes.of(SERVICE_NAME, svc));
    }

    static Attributes keep(Attributes in) {
        AttributesBuilder b = Attributes.builder();
        in.forEach((k, v) -> {
            if (ALLOWED.contains(k.getKey())) put(b, k, v);
        });
        return b.build();
    }

    @SuppressWarnings("unchecked")
    private static <T> void put(AttributesBuilder b, AttributeKey<T> k, Object v) {
        b.put(k, (T) v);
    }

    static SpanData filter(SpanData s) {
        Attributes attrs = keep(s.getAttributes());
        List<EventData> events = s.getEvents().stream()
                .map(e -> EventData.create(e.getEpochNanos(), eventName(e.getName()), keep(e.getAttributes())))
                .toList();
        List<io.opentelemetry.sdk.trace.data.LinkData> links = s.getLinks().stream()
                .map(l -> io.opentelemetry.sdk.trace.data.LinkData.create(l.getSpanContext(), keep(l.getAttributes())))
                .toList();
        // The status keeps its code; its description is often an exception message, so it never leaves.
        io.opentelemetry.sdk.trace.data.StatusData status = io.opentelemetry.sdk.trace.data.StatusData.create(s.getStatus().getStatusCode(), "");
        String name = name(s.getName());
        io.opentelemetry.sdk.resources.Resource resource = resource(s.getResource());
        return new DelegatingSpanData(s) {
            @Override
            public String getName() {
                return name;
            }

            @Override
            public io.opentelemetry.sdk.resources.Resource getResource() {
                return resource;
            }

            @Override
            public Attributes getAttributes() {
                return attrs;
            }

            @Override
            public int getTotalAttributeCount() {
                return attrs.size();
            }

            @Override
            public List<EventData> getEvents() {
                return events;
            }

            @Override
            public List<io.opentelemetry.sdk.trace.data.LinkData> getLinks() {
                return links;
            }

            @Override
            public io.opentelemetry.sdk.trace.data.StatusData getStatus() {
                return status;
            }
        };
    }

    @Override
    public CompletableResultCode export(Collection<SpanData> spans) {
        return delegate.export(spans.stream().map(FilteringSpanExporter::filter).toList());
    }

    @Override
    public CompletableResultCode flush() {
        return delegate.flush();
    }

    @Override
    public CompletableResultCode shutdown() {
        return delegate.shutdown();
    }
}
