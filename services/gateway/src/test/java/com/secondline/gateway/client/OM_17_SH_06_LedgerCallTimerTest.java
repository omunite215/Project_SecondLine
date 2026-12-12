package com.secondline.gateway.client;

import static org.assertj.core.api.Assertions.assertThat;

import com.secondline.contracts.Contracts;
import com.secondline.gateway.observe.OnPathContext;
import com.secondline.gateway.route.ToolRoutes;
import com.secondline.gateway.token.SigningKeys;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/** OM-17, SH-06 decision (c): gateway.ledger.call around LedgerClient read / postAction, tagged tool, kind, status. */
class OM_17_SH_06_LedgerCallTimerTest {
    static final UUID NS = UUID.fromString("11111111-1111-4111-8111-111111111111");
    static final UUID RUN = UUID.fromString("22222222-2222-4222-8222-222222222222");

    final SimpleMeterRegistry meters = new SimpleMeterRegistry();
    StubServer ledger;
    LedgerClient client;

    @BeforeEach
    void up() throws Exception {
        ledger = new StubServer();
        ServiceTokens svc = new ServiceTokens(SigningKeys.generate("gw-test-v1"), Clock.fixed(Instant.parse("2026-12-08T10:00:00Z"), ZoneOffset.UTC));
        client = new LedgerClient(ledger.url(), svc, Duration.ofMillis(500), TraceHeaders.NONE, meters);
    }

    @AfterEach
    void down() {
        ledger.close();
        OnPathContext.end();
    }

    @Test
    void OM_17_SH_06_c_a_read_is_timed_tagged_and_added_to_the_calls_ledger_time() throws Exception {
        ledger.reply = new StubServer.Reply(200, "{\"ok\":true}", 5);
        OnPathContext.begin("read_trade");
        client.read(NS, ToolRoutes.of("read_trade"), Contracts.MAPPER.readTree("{\"run_id\":\"" + RUN + "\",\"trade_id\":\"trd_00004521\"}"));
        var t = meters.find("gateway.ledger.call").tag("tool", "read_trade").tag("kind", "read").tag("status", "200").timer();
        assertThat(t).isNotNull();
        assertThat(t.count()).isEqualTo(1);
        assertThat(OnPathContext.ledgerNanos()).isGreaterThanOrEqualTo(Duration.ofMillis(5).toNanos());
        assertThat(OnPathContext.decisionLogNanos()).isZero();
    }

    @Test
    void OM_17_SH_06_c_the_decision_log_append_is_timed_apart_from_ledger_ms() throws Exception {
        ledger.reply = new StubServer.Reply(201, "", 0);
        OnPathContext.begin("propose_adjustment");
        client.appendDecision(NS, Contracts.MAPPER.createObjectNode().put("x", 1));
        assertThat(meters.find("gateway.ledger.call").tag("kind", "decision_log").timer()).isNotNull();
        assertThat(OnPathContext.ledgerNanos()).isZero();
        assertThat(OnPathContext.decisionLogNanos()).isPositive();
    }

    @Test
    void OM_17_SH_06_c_an_unanswered_call_is_tagged_error_and_still_counted() {
        ledger.reply = new StubServer.Reply(200, "{}", 2000); // beyond the 500 ms timeout
        OnPathContext.begin("read_trade");
        try {
            client.read(NS, ToolRoutes.of("read_trade"), Contracts.MAPPER.readTree("{\"run_id\":\"" + RUN + "\",\"trade_id\":\"trd_00004521\"}"));
        } catch (Exception expected) {
            // RETRYABLE_UNAVAILABLE, as before
        }
        assertThat(meters.find("gateway.ledger.call").tag("status", "error").timer()).isNotNull();
        assertThat(OnPathContext.ledgerNanos()).isPositive();
    }
}
