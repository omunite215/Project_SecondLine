package com.secondline.gateway.observe;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Collections;
import java.util.Enumeration;
import java.util.Locale;
import java.util.Set;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * OM-17 security review: the agent is untrusted, so trace context it sends (W3C traceparent/tracestate, baggage, B3)
 * never reaches the server observation. Every agent call starts a new root trace: the agent can't choose trace ids,
 * force sampling, or carry free text into the gateway's or ledger's spans. Agent-side traces join on run_id instead.
 * Registered ahead of Spring's ServerHttpObservationFilter.
 */
public class UntrustedTraceContextFilter extends OncePerRequestFilter {
    static final Set<String> HIDDEN = Set.of("traceparent", "tracestate", "baggage", "b3", "x-b3-traceid", "x-b3-spanid",
            "x-b3-parentspanid", "x-b3-sampled", "x-b3-flags", "uber-trace-id");

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        chain.doFilter(new HttpServletRequestWrapper(req) {
            private boolean hidden(String name) {
                return name != null && HIDDEN.contains(name.toLowerCase(Locale.ROOT));
            }

            @Override
            public String getHeader(String name) {
                return hidden(name) ? null : super.getHeader(name);
            }

            @Override
            public Enumeration<String> getHeaders(String name) {
                return hidden(name) ? Collections.emptyEnumeration() : super.getHeaders(name);
            }

            @Override
            public Enumeration<String> getHeaderNames() {
                return Collections.enumeration(Collections.list(super.getHeaderNames()).stream().filter(n -> !hidden(n)).toList());
            }
        }, res);
    }
}
