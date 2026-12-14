package com.secondline.ledger.receipts;

import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import com.secondline.ledger.ns.NamespaceRepository;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;

/** The receipt, supervisor and decision-export routes' scope check: uuids (else DOMAIN_INVALID), a loaded ns, a run registered in it (else PERMISSION_DENIED). */
public final class RunScope {
    private RunScope() {}

    public record Scope(UUID ns, UUID run) {}

    public static Scope require(NamespaceRepository namespaces, JdbcClient jdbc, String ns, String runId) {
        UUID n;
        UUID r;
        try {
            n = UUID.fromString(ns);
            r = UUID.fromString(runId);
        } catch (IllegalArgumentException e) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "ns and run_id must be uuids");
        }
        namespaces.requireLoaded(n);
        boolean registered = jdbc.sql("SELECT EXISTS (SELECT 1 FROM ledger.agent_runs WHERE ns = ? AND run_id = ?)").params(n, r)
                .query(Boolean.class).single();
        if (!registered) throw new LedgerException(ErrorCode.PERMISSION_DENIED, "run not registered in this namespace");
        return new Scope(n, r);
    }
}
