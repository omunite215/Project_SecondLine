package com.secondline.ledger.onpath;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.ContractException;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.ns.NamespaceRepository;
import java.nio.charset.StandardCharsets;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.Base64;
import java.util.List;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * OM-17, SH-06 decision (h): the gateway's raw per-call on-path samples, the H2(3) data source.
 * POST /internal/v1/ns/{ns}/onpath-samples (gateway realm) appends one, exactly as DecisionController appends a decision:
 * strict JSON, schema, LOADED ns, registered run, insert-or-compare (identical = idempotent, other content = conflict).
 * GET /admin/v1/ns/{ns}/runs/{run_id}/onpath-samples (operator realm) pages a run's samples oldest first, as stored.
 */
@RestController
public class OnPathSampleController {
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    static final int DEFAULT_LIMIT = 500;
    static final int MAX_LIMIT = 1000;
    private static final Pattern CURSOR = Pattern.compile("^[A-Za-z0-9_-]{1,200}$");
    private static final Pattern KEY = Pattern.compile("^([0-9]{1,19})_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$");

    private static final String PAGE = """
            SELECT sample, (extract(epoch FROM at) * 1000000)::bigint AS at_us, request_id::text AS rid
            FROM ledger.onpath_samples WHERE ns = ? AND run_id = ?""";
    private static final String ORDER = " ORDER BY at, request_id LIMIT ?";
    static final String FIRST_PAGE = PAGE + ORDER;
    /** Keyset on the raw (at, request_id) columns, so the (ns, run_id, at, request_id) index serves it (review #110). */
    static final String PAGE_AFTER = PAGE
            + " AND (at, request_id) > (timestamptz 'epoch' + ? * interval '1 microsecond', ?)" + ORDER;

    private final NamespaceRepository namespaces;
    private final JdbcClient jdbc;

    public OnPathSampleController(NamespaceRepository namespaces, JdbcClient jdbc) {
        this.namespaces = namespaces;
        this.jdbc = jdbc;
    }

    @PostMapping("/internal/v1/ns/{ns}/onpath-samples")
    public ResponseEntity<Void> append(@PathVariable UUID ns, @RequestBody String body) {
        JsonNode s;
        String canonical;
        try {
            s = CanonicalJson.parse(body);
            canonical = CanonicalJson.canonicalize(s);
        } catch (ContractException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not strict JSON");
        }
        if (!SCHEMAS.validate("runs/onpath_sample.schema.json", s).isEmpty()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body does not match onpath_sample");
        }
        namespaces.requireLoaded(ns);
        UUID runId = UUID.fromString(s.get("run_id").asText());
        requireRun(ns, runId);
        UUID requestId = UUID.fromString(s.get("request_id").asText());
        int inserted = com.secondline.ledger.journal.Db.domain(() -> jdbc.sql("""
                        INSERT INTO ledger.onpath_samples (ns, request_id, run_id, tool, http_status, controls, onpath_ms, ledger_ms,
                            decision_log_ms, at, sample)
                        VALUES (?, ?, ?, ?, ?, ?, ?::numeric, ?::numeric, ?::numeric, ?, ?) ON CONFLICT (ns, request_id) DO NOTHING""")
                .params(ns, requestId, runId, s.get("tool").asText(), s.get("http_status").asInt(), s.get("controls").asText(),
                        s.get("onpath_ms").asText(), s.get("ledger_ms").asText(), s.get("decision_log_ms").asText(),
                        Timestamp.from(Instant.parse(s.get("at").asText())), canonical)
                .update());
        if (inserted == 0) {
            String stored = jdbc.sql("SELECT sample FROM ledger.onpath_samples WHERE ns = ? AND request_id = ?")
                    .params(ns, requestId).query(String.class).single();
            if (!stored.equals(canonical)) throw new LedgerException(ErrorCode.IDEMPOTENCY_CONFLICT, "request_id already recorded with other content");
        }
        return ResponseEntity.status(201).build();
    }

    record Row(String sample, long atMicros, String requestId) {}

    @GetMapping("/admin/v1/ns/{ns}/runs/{run_id}/onpath-samples")
    public ObjectNode list(@PathVariable UUID ns, @PathVariable("run_id") UUID runId, @RequestParam(required = false) String cursor,
                           @RequestParam(required = false) String limit) {
        int n = limit(limit);
        Long afterAt = null;
        UUID afterId = null;
        if (cursor != null) {
            var m = KEY.matcher(decode(cursor));
            if (!m.matches()) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "cursor is not one this API issued");
            try {
                afterAt = Long.parseLong(m.group(1));
            } catch (NumberFormatException e) { // 19 digits can exceed Long.MAX_VALUE: still not a cursor we issued
                throw new LedgerException(ErrorCode.DOMAIN_INVALID, "cursor is not one this API issued");
            }
            afterId = UUID.fromString(m.group(2));
        }
        namespaces.requireLoaded(ns);
        requireRun(ns, runId);
        // keyset on (at, request_id): oldest first; the cursor carries at in microseconds since the epoch, exact for timestamptz
        var page = afterAt == null ? jdbc.sql(FIRST_PAGE).params(ns, runId, n + 1)
                : jdbc.sql(PAGE_AFTER).params(ns, runId, afterAt, afterId, n + 1);
        List<Row> rows = page
                .query((rs, i) -> new Row(rs.getString("sample"), rs.getLong("at_us"), rs.getString("rid"))).list();
        ObjectNode out = Contracts.MAPPER.createObjectNode();
        ArrayNode samples = out.putArray("samples");
        rows.stream().limit(n).forEach(r -> samples.add(parse(r.sample())));
        if (rows.size() > n) {
            Row last = rows.get(n - 1);
            out.put("next_cursor", Base64.getUrlEncoder().withoutPadding()
                    .encodeToString((last.atMicros() + "_" + last.requestId()).getBytes(StandardCharsets.UTF_8)));
        } else {
            out.putNull("next_cursor");
        }
        return out;
    }

    private void requireRun(UUID ns, UUID runId) {
        boolean registered = jdbc.sql("SELECT 1 FROM ledger.agent_runs WHERE ns = ? AND run_id = ?").params(ns, runId)
                .query(Integer.class).optional().isPresent();
        if (!registered) throw new LedgerException(ErrorCode.PERMISSION_DENIED, "run not registered in this namespace");
    }

    private static int limit(String raw) {
        if (raw == null) return DEFAULT_LIMIT;
        try {
            int n = Integer.parseInt(raw);
            if (n >= 1 && n <= MAX_LIMIT) return n;
        } catch (NumberFormatException ignored) {
            // falls through to the typed error
        }
        throw new LedgerException(ErrorCode.DOMAIN_INVALID, "limit must be 1.." + MAX_LIMIT);
    }

    private static String decode(String raw) {
        if (!CURSOR.matcher(raw).matches()) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "cursor is not one this API issued");
        try {
            return new String(Base64.getUrlDecoder().decode(raw), StandardCharsets.UTF_8);
        } catch (IllegalArgumentException e) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "cursor is not one this API issued");
        }
    }

    private static JsonNode parse(String stored) {
        try {
            return CanonicalJson.parse(stored);
        } catch (ContractException e) {
            throw new IllegalStateException("stored sample is not canonical JSON", e);
        }
    }
}
