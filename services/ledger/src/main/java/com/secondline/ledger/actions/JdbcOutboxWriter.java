package com.secondline.ledger.actions;

import com.secondline.contracts.CanonicalJson;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/** ledger.outbox_events (V008): append-only; only published_at may be stamped, once. */
@Component
public class JdbcOutboxWriter implements OutboxWriter {
    private final JdbcClient jdbc;

    public JdbcOutboxWriter(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public void append(ActionContext c, Event e) {
        jdbc.sql("""
                        INSERT INTO ledger.outbox_events (ns, event_id, event_type, aggregate_id, aggregate_version, envelope, payload)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""")
                .params(c.ns(), java.util.UUID.fromString(e.envelope().get("event_id").asText()), e.envelope().get("event_type").asText(),
                        e.envelope().get("aggregate_id").asText(), e.envelope().get("aggregate_version").asLong(),
                        CanonicalJson.canonicalize(e.envelope()), e.payloadJcs())
                .update();
    }
}
