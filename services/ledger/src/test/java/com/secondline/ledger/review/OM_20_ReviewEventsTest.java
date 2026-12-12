package com.secondline.ledger.review;

import static org.assertj.core.api.Assertions.assertThat;

import com.secondline.ledger.decisions.OM_05_DecisionLogTest;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.stream.Stream;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.web.server.LocalServerPort;

/**
 * OM-20 card done criterion (SIMULATED, local Testcontainers): SSE delivers a run's new receipt in < 1 s; a reconnect
 * with Last-Event-ID resumes after the last event; no token = 403. Same Spring context as OM_20_ReviewApiTest.
 */
@org.springframework.boot.test.context.SpringBootTest(webEnvironment = org.springframework.boot.test.context.SpringBootTest.WebEnvironment.RANDOM_PORT)
class OM_20_ReviewEventsTest {
    @org.springframework.test.context.DynamicPropertySource
    static void db(org.springframework.test.context.DynamicPropertyRegistry r) {
        OM_20_ReviewApiTest.db(r);
    }

    @LocalServerPort int port;

    static String[] hold() throws Exception {
        return OM_20_ReviewApiTest.hold();
    }

    String token(String user) throws Exception {
        HttpResponse<String> r = CLIENT.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/review/v1/login"))
                .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(
                        "{\"user_id\":\"" + user + "\",\"login_secret\":\"" + OM_20_ReviewApiTest.SECRET + "\"}")).build(),
                HttpResponse.BodyHandlers.ofString());
        assertThat(r.statusCode()).as(r.body()).isEqualTo(200);
        return com.secondline.contracts.Contracts.MAPPER.readTree(r.body()).get("token").asText();
    }
    static final HttpClient CLIENT = HttpClient.newHttpClient();

    /** Lines of the stream, pumped on a daemon thread into a queue. */
    BlockingQueue<String> open(String runId, String token, String lastEventId) throws Exception {
        HttpRequest.Builder b = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/review/v1/runs/" + runId + "/events"))
                .header("Authorization", "Bearer " + token).header("Accept", "text/event-stream").GET();
        if (lastEventId != null) b.header("Last-Event-ID", lastEventId);
        HttpResponse<Stream<String>> r = CLIENT.send(b.build(), HttpResponse.BodyHandlers.ofLines());
        assertThat(r.statusCode()).isEqualTo(200);
        assertThat(r.headers().firstValue("Content-Type").orElse("")).startsWith("text/event-stream");
        BlockingQueue<String> q = new LinkedBlockingQueue<>();
        Thread t = new Thread(() -> r.body().forEach(q::add));
        t.setDaemon(true);
        t.start();
        return q;
    }

    /** The next `event:` / `id:` / `data:` triple of the given kind, or null after the timeout. */
    static String[] next(BlockingQueue<String> q, String kind, long millis) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(millis);
        String event = null, id = null;
        while (System.nanoTime() < deadline) {
            String line = q.poll(Math.max(1, TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime())), TimeUnit.MILLISECONDS);
            if (line == null) break;
            if (line.startsWith("event:")) event = line.substring(6).trim();
            else if (line.startsWith("id:")) id = line.substring(3).trim();
            else if (line.startsWith("data:") && kind.equals(event)) return new String[] {id, line.substring(5).trim()};
            else if (line.isEmpty()) event = null;
        }
        return null;
    }

    @Test
    void OM_20_sseDeliversANewReceiptInUnderOneSecond() throws Exception {
        String[] h = hold();
        String t = token("usr_00000104");
        BlockingQueue<String> q = open(h[1], t, null);
        String[] first = next(q, "receipt", 5000); // replay: the hold's REVIEW_REQUIRED receipt
        assertThat(first).isNotNull();
        assertThat(first[1]).contains("\"decision\":\"REVIEW_REQUIRED\"");

        long start = System.nanoTime();
        OM_05_DecisionLogTest.send(UUID.fromString(h[0]), OM_05_DecisionLogTest.entry(UUID.fromString(h[1]))
                .put("action_id", UUID.randomUUID().toString()).put("action_type", "ADJUSTMENT").put("break_id", "brk_0000F001")
                .put("action_digest", "sha256:" + "d".repeat(64)));
        String[] live = next(q, "receipt", 1000);
        long ms = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start);
        assertThat(live).as("receipt event within 1 s").isNotNull();
        assertThat(live[1]).contains("\"decision\":\"DENY\"");
        assertThat(ms).isLessThan(1000);
        assertThat(next(q, "decision", 1000)).as("the decision-log entry streams too").isNotNull();

        // reconnect after the live receipt: only what came later (the decision), never the replayed receipts
        BlockingQueue<String> resumed = open(h[1], t, live[0]);
        assertThat(next(resumed, "receipt", 1500)).isNull();
    }

    @Test
    void OM_20_sseNeedsAReviewerToken() throws Exception {
        String[] h = hold();
        HttpResponse<String> r = CLIENT.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/review/v1/runs/" + h[1] + "/events"))
                .timeout(Duration.ofSeconds(5)).GET().build(), HttpResponse.BodyHandlers.ofString());
        assertThat(r.statusCode()).isEqualTo(403);
        HttpResponse<String> unknown = CLIENT.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/review/v1/runs/"
                        + UUID.randomUUID() + "/events")).header("Authorization", "Bearer " + token("usr_00000104"))
                .timeout(Duration.ofSeconds(5)).GET().build(), HttpResponse.BodyHandlers.ofString());
        assertThat(unknown.statusCode()).isEqualTo(403);
    }
}
