package com.secondline.ledger.review;

import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

/**
 * OM-20 §17 (SSE with polling fallback): a run's receipts (chain order) and decision-log entries as they are written.
 * Without Last-Event-ID the stream replays the run from the start (gap-free after a page load); each event's id is
 * the resume cursor `<receipt seq>_<last decision id | 0>`. One poll every 250 ms per stream (SIMULATED latency
 * target < 1 s locally; no SLA), heartbeat comment every 15 s, 30 min per stream, at most 20 streams.
 */
// web-only: its dependencies are not loaded by the one-shot migrator (profile migrate, no web server; OM-19)
@org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication(type = org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication.Type.SERVLET)
@RestController
public class ReviewEvents {
    static final long POLL_MS = 250;
    static final Duration HEARTBEAT = Duration.ofSeconds(15);
    static final Duration MAX_STREAM = Duration.ofMinutes(30);
    static final int MAX_STREAMS = 20;
    static final int BATCH = 100;
    private static final Pattern CURSOR = Pattern.compile("^([0-9]{1,9})_(0|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$");
    private static final Logger log = LoggerFactory.getLogger(ReviewEvents.class);

    private final JdbcClient jdbc;
    private final ScheduledExecutorService exec = Executors.newScheduledThreadPool(2, r -> {
        Thread t = new Thread(r, "review-sse");
        t.setDaemon(true);
        return t;
    });
    private final AtomicInteger open = new AtomicInteger();

    public ReviewEvents(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @jakarta.annotation.PreDestroy
    void stop() {
        exec.shutdownNow();
    }

    @GetMapping(path = "/review/v1/runs/{run_id}/events", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public SseEmitter events(@PathVariable("run_id") String runId,
                             @RequestHeader(name = "Last-Event-ID", required = false) String lastEventId) {
        UUID run = ReviewController.uuidOrNull(runId, false);
        jdbc.sql("SELECT 1 FROM ledger.agent_runs WHERE run_id = ?").param(run).query(Integer.class).optional()
                .orElseThrow(ReviewController::unknown);
        Cursor start = cursor(run, lastEventId);
        var auth = org.springframework.security.core.context.SecurityContextHolder.getContext().getAuthentication();
        Duration life = streamTimeout(Instant.now(), auth != null && auth.getDetails() instanceof Instant exp ? exp : null);
        if (life.isZero()) throw new LedgerException(ErrorCode.PERMISSION_DENIED, "review token expired");
        if (open.incrementAndGet() > MAX_STREAMS) {
            open.decrementAndGet();
            throw new LedgerException(ErrorCode.RETRYABLE_UNAVAILABLE, "too many open review streams; use the polling pages");
        }
        SseEmitter emitter = new SseEmitter(life.toMillis());
        Stream s = new Stream(run, emitter, start);
        ScheduledFuture<?> task = exec.scheduleWithFixedDelay(s::pump, 0, POLL_MS, TimeUnit.MILLISECONDS);
        AtomicBoolean closed = new AtomicBoolean();
        Runnable close = () -> {
            if (closed.compareAndSet(false, true)) {
                task.cancel(false);
                open.decrementAndGet();
            }
        };
        emitter.onCompletion(close);
        emitter.onTimeout(close);
        emitter.onError(e -> close.run());
        return emitter;
    }

    /** A stream ends at the token's expiry or after MAX_STREAM, whichever is first; zero = refuse (expired or unknown). */
    static Duration streamTimeout(Instant now, Instant tokenExpiresAt) {
        if (tokenExpiresAt == null || !tokenExpiresAt.isAfter(now)) return Duration.ZERO;
        Duration left = Duration.between(now, tokenExpiresAt);
        return left.compareTo(MAX_STREAM) < 0 ? left : MAX_STREAM;
    }

    record Cursor(int seq, UUID decision) {}

    private Cursor cursor(UUID run, String raw) {
        if (raw == null) return new Cursor(0, null);
        Matcher m = CURSOR.matcher(raw);
        if (!m.matches()) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "Last-Event-ID is not one this stream issued");
        UUID d = "0".equals(m.group(2)) ? null : UUID.fromString(m.group(2));
        if (d != null && jdbc.sql("SELECT 1 FROM ledger.policy_decisions WHERE run_id = ? AND decision_id = ?").params(run, d)
                .query(Integer.class).optional().isEmpty()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "Last-Event-ID is not one this stream issued");
        }
        return new Cursor(Integer.parseInt(m.group(1)), d);
    }

    private final class Stream {
        private final UUID run;
        private final SseEmitter emitter;
        private int seq;
        private UUID decision;
        private long lastSend = System.nanoTime();

        Stream(UUID run, SseEmitter emitter, Cursor c) {
            this.run = run;
            this.emitter = emitter;
            this.seq = c.seq();
            this.decision = c.decision();
        }

        private String id() {
            return seq + "_" + (decision == null ? "0" : decision.toString());
        }

        void pump() {
            try {
                List<Object[]> receipts = jdbc.sql("SELECT seq, receipt FROM ledger.receipts WHERE run_id = ? AND seq > ? ORDER BY seq LIMIT ?")
                        .params(run, seq, BATCH).query((rs, i) -> new Object[] {rs.getInt(1), rs.getString(2)}).list();
                for (Object[] r : receipts) {
                    seq = (Integer) r[0];
                    send("receipt", (String) r[1]);
                }
                List<Object[]> decisions = jdbc.sql("SELECT d.decision_id, d.entry FROM ledger.policy_decisions d WHERE d.run_id = ?"
                                + " AND (?::uuid IS NULL OR (d.at, d.decision_id) > (SELECT c.at, c.decision_id FROM ledger.policy_decisions c"
                                + " WHERE c.run_id = d.run_id AND c.decision_id = ?::uuid)) ORDER BY d.at, d.decision_id LIMIT ?")
                        .params(run, decision, decision, BATCH).query((rs, i) -> new Object[] {rs.getObject(1, UUID.class), rs.getString(2)}).list();
                for (Object[] d : decisions) {
                    decision = (UUID) d[0];
                    send("decision", (String) d[1]);
                }
                if (System.nanoTime() - lastSend > HEARTBEAT.toNanos()) {
                    emitter.send(SseEmitter.event().comment("heartbeat"));
                    lastSend = System.nanoTime();
                }
            } catch (IOException | IllegalStateException e) {
                emitter.complete(); // the client went away (or the emitter is done): stop polling
            } catch (RuntimeException e) {
                log.warn("review stream poll failed run_id={}: {}", run, e.getClass().getSimpleName());
                emitter.completeWithError(e);
            }
        }

        private void send(String kind, String json) throws IOException {
            emitter.send(SseEmitter.event().name(kind).id(id()).data(json, MediaType.APPLICATION_JSON));
            lastSend = System.nanoTime();
        }
    }
}
