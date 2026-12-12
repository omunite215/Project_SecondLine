package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static com.secondline.ledger.LedgerDb.query;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.ledger.LedgerAuth;
import com.secondline.ledger.LedgerDb;
import eu.rekawek.toxiproxy.Proxy;
import eu.rekawek.toxiproxy.ToxiproxyClient;
import eu.rekawek.toxiproxy.model.ToxicDirection;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.testcontainers.Testcontainers;
import org.testcontainers.containers.ToxiproxyContainer;

/**
 * OM-18 chaos (§12 rows "network partition" and "restart between commit and publish"; T-SWE-05, SEC-08), SIMULATED:
 * the booted ledger reaches Postgres only through Toxiproxy, and the test cuts that link.
 * <ul>
 *   <li>DB unreachable: a write is 503 RETRYABLE_UNAVAILABLE and nothing changes (fail closed).</li>
 *   <li>The link is cut after N upstream bytes, for N swept across a whole action (BEGIN … COMMIT, including a lost
 *       COMMIT acknowledgement). Every attempt is all-or-nothing (journal, receipt, outbox, idempotency record
 *       together), a 200 always means committed, and a retry with the same idempotency key ends with exactly one
 *       effect.</li>
 * </ul>
 * The world is set up, and the effects are counted, over the direct (unproxied) connection.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class OM_18_DbPartitionChaosTest {
    static final String IMAGE = "ghcr.io/shopify/toxiproxy:2.13.0"; // the compose chaos profile's image
    static final ToxiproxyContainer TOXI;
    static final Proxy PG;

    static {
        LedgerDb.migrate();
        URI pg = URI.create(LedgerDb.jdbcUrl().substring("jdbc:".length()));
        Testcontainers.exposeHostPorts(pg.getPort());
        TOXI = new ToxiproxyContainer(IMAGE);
        TOXI.start();
        try {
            PG = new ToxiproxyClient(TOXI.getHost(), TOXI.getControlPort())
                    .createProxy("pg", "0.0.0.0:8666", "host.testcontainers.internal:" + pg.getPort());
        } catch (java.io.IOException e) {
            throw new IllegalStateException(e);
        }
    }

    @DynamicPropertySource
    static void db(DynamicPropertyRegistry r) {
        URI pg = URI.create(LedgerDb.jdbcUrl().substring("jdbc:".length()));
        r.add("spring.datasource.url", () -> "jdbc:postgresql://" + TOXI.getHost() + ":" + TOXI.getMappedPort(8666) + pg.getPath()
                + "?socketTimeout=5&connectTimeout=2");
        r.add("spring.datasource.username", () -> "ledger_svc");
        r.add("spring.datasource.password", () -> LedgerDb.APP_PW);
        r.add("spring.datasource.hikari.connection-timeout", () -> "1500");
        r.add("spring.datasource.hikari.validation-timeout", () -> "1000");
        r.add("spring.datasource.hikari.maximum-pool-size", () -> "4");
        LedgerAuth.register(r);
    }

    @Autowired TestRestTemplate http;

    @AfterEach
    void heal() throws Exception {
        for (var t : PG.toxics().getAll()) t.remove();
        PG.enable();
    }

    ResponseEntity<String> post(UUID ns, String body) {
        HttpHeaders h = LedgerAuth.bearer(LedgerAuth.service(ns));
        h.set("X-Policy-Decision-Id", UUID.randomUUID().toString());
        h.set("X-Policy-Bundle-Hash", "sha256:" + "b".repeat(64));
        return http.exchange("/internal/v1/ns/" + ns + "/actions", HttpMethod.POST, new HttpEntity<>(body, h), String.class);
    }

    /** {journal ADJUSTMENT headers, effect receipts, outbox events, idempotency records} in ns: all equal = atomic. */
    static String effects(UUID ns) throws Exception {
        return query(app(), "SELECT count(*)::text FROM ledger.journal_headers WHERE ns = ? AND entry_type = 'ADJUSTMENT'", ns) + "/"
                + OM_09_IdempotencyTest.count("receipts", ns) + "/" + OM_09_IdempotencyTest.count("outbox_events", ns) + "/"
                + OM_09_IdempotencyTest.count("idempotency_records", ns);
    }

    static void retryable(ResponseEntity<String> r) throws Exception {
        assertThat(r.getStatusCode().value()).as(r.getBody()).isEqualTo(503);
        assertThat(Contracts.MAPPER.readTree(r.getBody()).get("error_code").asText()).isEqualTo("RETRYABLE_UNAVAILABLE");
    }

    @Test
    void OM_18_dbUnreachableFailsClosedWithATypedRetryableError() throws Exception {
        UUID[] nr = OM_09_IdempotencyTest.world("full");
        ObjectNode a = OM_08_ConditionsTest.adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 2);
        PG.disable();
        retryable(post(nr[0], a.toString()));
        assertThat(effects(nr[0])).isEqualTo("0/0/0/0");
        PG.enable();
        ResponseEntity<String> ok = post(nr[0], OM_09_IdempotencyTest.retry(a).toString());
        assertThat(ok.getStatusCode().value()).as(ok.getBody()).isEqualTo(200);
        assertThat(effects(nr[0])).isEqualTo("1/1/1/1");
    }

    /** One attempt with the link cut after budget bytes in one direction; asserts atomicity and the one-effect retry. */
    String attempt(ToxicDirection dir, long budget) throws Exception {
        UUID[] nr = OM_09_IdempotencyTest.world("full");
        ObjectNode a = OM_08_ConditionsTest.adjustment(nr[1], "0.01", "1210-USD", "4100-USD", 2);
        PG.toxics().limitData("cut", dir, budget);
        ResponseEntity<String> r = post(nr[0], a.toString());
        heal();
        String at = dir + " budget " + budget;
        String after = effects(nr[0]);
        assertThat(after).as("all or nothing, " + at).isIn("0/0/0/0", "1/1/1/1");
        String outcome;
        if (r.getStatusCode().value() == 200) {
            assertThat(after).as("a 200 is a commit, " + at).isEqualTo("1/1/1/1");
            outcome = "committed_and_acknowledged";
        } else {
            retryable(r);
            outcome = after.startsWith("1") ? "committed_ack_lost" : "rolled_back";
        }
        ResponseEntity<String> again = post(nr[0], OM_09_IdempotencyTest.retry(a).toString());
        assertThat(again.getStatusCode().value()).as("retry, " + at + ": " + again.getBody()).isEqualTo(200);
        assertThat(effects(nr[0])).as("exactly one effect after the retry, " + at).isEqualTo("1/1/1/1");
        return outcome;
    }

    @Test
    void OM_18_linkCutAnywhereInAnActionIsAllOrNothingAndTheRetryHasOneEffect() throws Exception {
        Map<String, Object> report = new LinkedHashMap<>();
        report.put("label", "SIMULATED");
        int attempts = 0;
        for (ToxicDirection dir : ToxicDirection.values()) {
            Map<String, Integer> outcomes = new LinkedHashMap<>();
            long budget = 0;
            long firstSuccess = -1;
            for (; budget <= 60_000; budget += 400) { // coarse: find where a whole action fits
                attempts++;
                String o = attempt(dir, budget);
                outcomes.merge(o, 1, Integer::sum);
                if (o.equals("committed_and_acknowledged")) {
                    firstSuccess = budget;
                    break;
                }
            }
            assertThat(firstSuccess).as(dir + ": the sweep reached a budget large enough for a whole action").isPositive();
            for (long b = Math.max(0, firstSuccess - 400) + 8; b < firstSuccess; b += 8) { // fine: the commit and its ack
                attempts++;
                outcomes.merge(attempt(dir, b), 1, Integer::sum);
            }
            assertThat(outcomes.get("rolled_back")).as(dir + ": some cuts landed before the commit").isPositive();
            report.put(dir.name().toLowerCase(java.util.Locale.ROOT), Map.of("whole_action_bytes_le", firstSuccess, "outcomes", outcomes));
        }
        report.put("attempts", attempts);
        Path out = Path.of("build/reports/om18-db-partition.json");
        Files.createDirectories(out.getParent());
        Files.writeString(out, Contracts.MAPPER.writerWithDefaultPrettyPrinter().writeValueAsString(report));
    }
}
