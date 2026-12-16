package com.secondline.gateway.config;

import com.secondline.contracts.SchemaRegistry;
import com.secondline.gateway.client.DecisionLog;
import com.secondline.gateway.client.LedgerClient;
import com.secondline.gateway.client.PolicyClient;
import com.secondline.gateway.client.ServiceTokens;
import com.secondline.gateway.guard.DurableRunGuard;
import com.secondline.gateway.token.SupervisorTokens;
import com.secondline.gateway.token.SupervisorTrust;
import com.secondline.gateway.guard.LedgerDurableRuns;
import com.secondline.gateway.guard.RedisEpoch;
import com.secondline.gateway.guard.RedisRunStore;
import com.secondline.gateway.guard.RunLimits;
import com.secondline.gateway.guard.RunGuard;
import com.secondline.gateway.pipeline.ToolPipeline;
import com.secondline.gateway.runs.OperatorCredential;
import com.secondline.gateway.runs.RunService;
import com.secondline.gateway.schema.InputSchemas;
import com.secondline.gateway.token.RunTokens;
import com.secondline.gateway.token.SigningKeys;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Wires the pipeline stages (OM-05). The signing key is loaded at startup: an unset, missing or unreadable key
 * stops the gateway (G4). Dependency URLs come from compose (GATEWAY_LEDGER_URL, GATEWAY_OPA_URL).
 */
@Configuration
public class GatewayConfig {

    /** OM-15: only allowlisted span attributes are exported (static: a BeanPostProcessor must not need this config). */
    @Bean
    static com.secondline.gateway.observe.SpanExporterAllowlist spanExporterAllowlist() {
        return new com.secondline.gateway.observe.SpanExporterAllowlist();
    }

    @Bean
    Clock clock() {
        return Clock.systemUTC();
    }

    @Bean
    SigningKeys signingKeys(@Value("${gateway.signing-jwk-path:}") String path) {
        if (path.isBlank()) throw new IllegalStateException("gateway.signing-jwk-path (GATEWAY_SIGNING_JWK_PATH) is not set");
        return SigningKeys.load(Path.of(path));
    }

    @Bean
    RunTokens runTokens(SigningKeys keys, Clock clock, @Value("${gateway.run-token.ttl:30m}") Duration ttl) {
        return new RunTokens(keys, clock, ttl);
    }

    @Bean
    LedgerClient ledgerClient(SigningKeys runKeys, Clock clock, @Value("${gateway.service-jwk-path:}") String servicePath,
                              @Value("${gateway.ledger-url}") String url, @Value("${gateway.ledger-timeout:2s}") Duration timeout,
                              com.secondline.gateway.client.TraceHeaders trace, io.micrometer.core.instrument.MeterRegistry meters) {
        // OM-07: a separate service key (the ledger trusts only its public half); one key for both would let any
        // run token's signature verify at the ledger, leaving typ/aud as the only barrier.
        if (servicePath.isBlank()) throw new IllegalStateException("gateway.service-jwk-path (GATEWAY_SERVICE_JWK_PATH) is not set");
        SigningKeys serviceKeys = SigningKeys.load(Path.of(servicePath));
        if (serviceKeys.kid().equals(runKeys.kid()) || serviceKeys.publicJwk().getX().equals(runKeys.publicJwk().getX())) {
            throw new IllegalStateException("gateway.service-jwk-path must be a different key from gateway.signing-jwk-path");
        }
        return new LedgerClient(url, new ServiceTokens(serviceKeys, clock), timeout, trace, meters);
    }

    /**
     * OM-17, SH-06 decision (h): raw per-call on-path samples, written off the request thread. A sample that fails its
     * schema or that the ledger refuses (4xx) counts as missed at once; a 5xx or an unreachable ledger is retried with
     * backoff first (review #110). Either way it is gateway.onpath_sample_missed, and a response never changes.
     */
    @Bean(destroyMethod = "close")
    com.secondline.gateway.observe.OnPathSampleWriter onPathSampleWriter(LedgerClient ledger, SchemaRegistry schemas,
            io.micrometer.core.instrument.MeterRegistry meters, @Value("${gateway.onpath-sample.capacity:10000}") int capacity) {
        return new com.secondline.gateway.observe.OnPathSampleWriter((ns, sample) -> {
            if (!schemas.validate("runs/onpath_sample.schema.json", sample).isEmpty()) {
                throw new com.secondline.gateway.observe.OnPathSampleWriter.Rejected("on-path sample fails runs/onpath_sample.schema.json");
            }
            int status = ledger.appendOnPathSample(ns, sample).status();
            if (status >= 400 && status < 500) {
                throw new com.secondline.gateway.observe.OnPathSampleWriter.Rejected("ledger refused the on-path sample: " + status);
            }
            if (status >= 300) throw new IllegalStateException("ledger answered " + status + " to the on-path sample"); // retried
        }, meters, capacity);
    }

    /** OM-17 security review: inbound trace context is dropped before Spring's server observation (HIGHEST_PRECEDENCE + 1). */
    @Bean
    org.springframework.boot.web.servlet.FilterRegistrationBean<com.secondline.gateway.observe.UntrustedTraceContextFilter> untrustedTraceContext() {
        var reg = new org.springframework.boot.web.servlet.FilterRegistrationBean<>(new com.secondline.gateway.observe.UntrustedTraceContextFilter());
        reg.setOrder(org.springframework.core.Ordered.HIGHEST_PRECEDENCE);
        return reg;
    }

    /** OM-17: the current span's W3C context for ledger calls; no tracer (or no span) = no headers. */
    @Bean
    com.secondline.gateway.client.TraceHeaders traceHeaders(
            org.springframework.beans.factory.ObjectProvider<io.micrometer.tracing.Tracer> tracer,
            org.springframework.beans.factory.ObjectProvider<io.micrometer.tracing.propagation.Propagator> propagator) {
        return header -> {
            io.micrometer.tracing.Tracer t = tracer.getIfAvailable();
            io.micrometer.tracing.propagation.Propagator p = propagator.getIfAvailable();
            io.micrometer.tracing.Span span = t == null ? null : t.currentSpan();
            if (p == null || span == null) return;
            p.inject(span.context(), header, (h, k, v) -> h.accept(k, v));
        };
    }

    @Bean
    PolicyClient policyClient(@Value("${gateway.opa-url}") String url, @Value("${gateway.opa-timeout:200ms}") Duration timeout) {
        return new PolicyClient(url, timeout);
    }

    @Bean
    SchemaRegistry schemaRegistry() {
        return SchemaRegistry.load();
    }

    @Bean
    DecisionLog decisionLog(LedgerClient ledger, SchemaRegistry schemas) {
        return new DecisionLog(ledger, schemas);
    }

    /** OM-12: the supervisor's public service key; unset or unreadable stops startup (golden rule 7). */
    @Bean
    SupervisorTokens supervisorTokens(@Value("${gateway.supervisor-jwk-path:}") String path, Clock clock) {
        return new SupervisorTokens(SupervisorTrust.load(path), clock);
    }

    /** OM-12: the run-state mirror (Redis, no persistence in compose); the ledger stays authoritative. */
    @Bean(destroyMethod = "close")
    RedisRunStore runStore(@Value("${gateway.redis.uri:redis://redis:6379}") String uri,
                           @Value("${gateway.redis.timeout:PT0.5S}") Duration timeout) {
        return new RedisRunStore(uri, timeout);
    }

    /**
     * G10 harness caps (ADR-014: on in every condition; PLANNED defaults until SH-10). C_msg is per run (placeholder:
     * the run's break count), looked up by the pipeline.
     */
    @Bean
    RunGuard runGuard(RedisRunStore store, LedgerClient ledger, Clock clock,
                      @Value("${gateway.budget.max-calls:500}") int maxCalls,
                      @Value("${gateway.budget.max-wall:PT2H}") Duration maxWall,
                      @Value("${gateway.budget.max-cost:2500}") long maxCost) {
        return new DurableRunGuard(store, new LedgerDurableRuns(ledger), new RunLimits(maxCalls, maxWall, maxCost,
                maxWall.plusHours(1)), clock);
    }

    /** G5: an unset GATEWAY_OPERATOR_TOKEN denies every run creation. */
    @Bean
    RunService runService(@Value("${gateway.operator-token:}") String operatorToken, LedgerClient ledger, RunTokens tokens,
                          SchemaRegistry schemas, @Value("${gateway.idempotency.capacity:10000}") int capacity) {
        // insecure-defaults: a set-but-short operator secret is guessable; make bootstrap generates 32 random bytes.
        OperatorCredential.configured(operatorToken);
        return new RunService(operatorToken, ledger, tokens, schemas, capacity);
    }

    /** OM-36: the same operator secret guards GET /v1/redis-epoch (unset = nobody; short = no start). */
    @Bean
    OperatorCredential operatorCredential(@Value("${gateway.operator-token:}") String operatorToken) {
        return OperatorCredential.configured(operatorToken);
    }

    /** OM-36 (ADR-014 Addendum F): Redis's restart identity, read per request through the run store's connection. */
    @Bean
    RedisEpoch redisEpoch(RedisRunStore store) {
        return new RedisEpoch(store);
    }

    @Bean
    ToolPipeline toolPipeline(RunTokens tokens, SchemaRegistry schemas, RunGuard guard, PolicyClient policy,
                              LedgerClient ledger, DecisionLog log, Clock clock, io.micrometer.core.instrument.MeterRegistry meters) {
        return new ToolPipeline(tokens, new InputSchemas(schemas), guard, policy, ledger, log, clock, meters);
    }
}
