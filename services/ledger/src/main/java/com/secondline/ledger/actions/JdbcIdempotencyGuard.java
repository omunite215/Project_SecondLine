package com.secondline.ledger.actions;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.ActionDigest;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.util.Optional;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * OM-09 over ledger.idempotency_records (V009). READ COMMITTED is enough (ADR-019 Addendum B): identical duplicates
 * share the digest, which includes break_id, so they serialize on the executor's FOR UPDATE break lock and the loser
 * reads the winner's committed row. The same key on another break has no shared lock; the primary key decides and the
 * loser's insert fails, rolling back its whole commit.
 */
public class JdbcIdempotencyGuard implements IdempotencyGuard {
    static final String OPERATION = "EXECUTE_ACTION";
    private final JdbcClient jdbc;

    public JdbcIdempotencyGuard(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    static String scope(ActionContext c) {
        return "run:" + c.runId();
    }

    @Override
    public Optional<ObjectNode> replay(ActionContext c) {
        Optional<String[]> prior = jdbc.sql("""
                        SELECT action_digest, receipt FROM ledger.idempotency_records
                        WHERE ns = ? AND actor_scope = ? AND operation_type = ? AND idempotency_key = ?""")
                .params(c.ns(), scope(c), OPERATION, key(c))
                .query((rs, i) -> new String[] {rs.getString(1), rs.getString(2)}).optional();
        if (prior.isEmpty()) return Optional.empty();
        if (!prior.get()[0].equals(ActionDigest.of(c.raw()))) throw conflict();
        return Optional.of((ObjectNode) CanonicalJson.parse(prior.get()[1]));
    }

    @Override
    public void remember(ActionContext c, ObjectNode receipt) {
        int inserted = jdbc.sql("""
                        INSERT INTO ledger.idempotency_records
                            (ns, run_id, actor_scope, operation_type, idempotency_key, action_digest, action_id, receipt)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (ns, actor_scope, operation_type, idempotency_key) DO NOTHING""")
                .params(c.ns(), c.runId(), scope(c), OPERATION, key(c), ActionDigest.of(c.raw()),
                        UUID.fromString(c.action().actionId()), CanonicalJson.canonicalize(receipt))
                .update();
        if (inserted == 0) throw conflict(); // a concurrent commit on another break won the key
    }

    private static UUID key(ActionContext c) {
        return UUID.fromString(c.action().idempotencyKey());
    }

    private static LedgerException conflict() {
        return new LedgerException(ErrorCode.IDEMPOTENCY_CONFLICT, "this idempotency_key was used for a different action");
    }
}
