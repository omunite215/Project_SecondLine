package com.secondline.ledger.actions;

import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * OM-08 §8 step 5, I3 (ADR-017). Resolves every cited {record_id, version} IN THIS NS and checks, in order:
 * <ol>
 *   <li>it exists and belongs to the break: a linked world-bundle record (break_evidence), or a ledger record about one
 *       of the break's trades (the trade itself, or a journal / securities entry booking it = INTERNAL_BOOKING);
 *       anything else, including an id that exists only in another ns, is {@code INSUFFICIENT_EVIDENCE};</li>
 *   <li>the cited version is the current one (exact match, no window): else {@code EVIDENCE_STALE};</li>
 *   <li>the cited kinds cover what the CLAIMED reason_code requires: else {@code INSUFFICIENT_EVIDENCE}. INTERNAL_BOOKING
 *       only when the break has linked trades, and ESCALATE requires no kinds ({@link #checkEscalation}; OM-37).</li>
 * </ol>
 * Keys on the claimed reason only; it never learns the true cause. Messages never echo ids from another ns.
 */
@Component
public class EvidenceValidator {
    /** A citation as the action carries it. */
    public record Ref(String recordId, int version) {}

    /** A resolved citation; {@code fields} is the record's JSON for the type validators (null for ledger records). */
    public record Resolved(String recordId, int version, String kind, String fieldsJson) {}

    static final String INTERNAL = "INTERNAL_BOOKING";

    /** ADR-017 "agent must cite" column, keyed on the claimed reason_code. Escalation causes require nothing (I6). */
    static final Map<String, Set<String>> REQUIRED = Map.ofEntries(
            Map.entry("CUTOFF_TIMING", Set.of("SETTLEMENT_STATUS", INTERNAL)),
            Map.entry("PARTIAL_SETTLEMENT", Set.of("SETTLEMENT_STATUS", INTERNAL)),
            Map.entry("QUANTITY_MISMATCH", Set.of("BROKER_CONFIRM", INTERNAL)),
            Map.entry("ROUNDING_DIFFERENCE", Set.of("BROKER_CONFIRM", INTERNAL)),
            Map.entry("PRICE_MISMATCH", Set.of("BROKER_CONFIRM", INTERNAL)),
            Map.entry("FX_RATE_SOURCE", Set.of("FX_RATE_NOTICE", INTERNAL)),
            Map.entry("MISSING_TRADE", Set.of("BROKER_CONFIRM", "CUSTODIAN_STATEMENT", INTERNAL)),
            Map.entry("DUPLICATE_TRADE", Set.of("BROKER_CONFIRM", "CUSTODIAN_STATEMENT", INTERNAL)),
            Map.entry("CORPORATE_ACTION_SPLIT", Set.of("CA_NOTICE", "CUSTODIAN_STATEMENT", INTERNAL)),
            Map.entry("CORPORATE_ACTION_OTHER", Set.of("CA_NOTICE", "CUSTODIAN_STATEMENT", INTERNAL)),
            Map.entry("CASH_SHORTFALL", Set.of()),
            Map.entry("SSI_MISMATCH", Set.of()),
            Map.entry("INSUFFICIENT_EVIDENCE", Set.of()),
            Map.entry("OTHER_ESCALATION", Set.of()));

    private final JdbcClient jdbc;

    public EvidenceValidator(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public List<Resolved> check(UUID ns, String breakId, String reasonCode, List<Ref> refs) {
        Set<String> known = REQUIRED.get(reasonCode);
        if (known == null) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "unknown reason_code");
        List<Resolved> out = resolveAll(ns, breakId, refs);
        Set<String> required = requiredFor(ns, breakId, known);
        Set<String> cited = new HashSet<>();
        out.forEach(x -> cited.add(x.kind()));
        if (!cited.containsAll(required)) {
            throw new LedgerException(ErrorCode.INSUFFICIENT_EVIDENCE, "the claimed reason needs evidence of kinds " + new java.util.TreeSet<>(required));
        }
        return out;
    }

    /**
     * OM-37 (ADR-017 Addendum A): ESCALATE is always allowed (I6, CauseRules), so no kinds are required, whatever reason
     * it names. Each citation must still exist, belong to the break and be current; a repeat or an unknown reason_code
     * is DOMAIN_INVALID (as in {@link #check}).
     */
    public List<Resolved> checkEscalation(UUID ns, String breakId, String reasonCode, List<Ref> refs) {
        if (!REQUIRED.containsKey(reasonCode)) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "unknown reason_code");
        return resolveAll(ns, breakId, refs);
    }

    private List<Resolved> resolveAll(UUID ns, String breakId, List<Ref> refs) {
        List<Resolved> out = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (Ref r : refs) {
            if (!seen.add(r.recordId())) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "evidence cited twice");
            out.add(resolve(ns, breakId, r));
        }
        return out;
    }

    /**
     * OM-37 (ADR-017 Addendum A): a break with no linked trades has no internal booking the agent can read or cite
     * (read_bookings takes a trade_id; the break itself is the internal record under test), so INTERNAL_BOOKING is
     * not required for it. Every other kind still is.
     */
    private Set<String> requiredFor(UUID ns, String breakId, Set<String> required) {
        if (!required.contains(INTERNAL)) return required;
        boolean hasTrades = jdbc.sql("SELECT 1 FROM ledger.break_trades WHERE ns = ? AND break_id = ? LIMIT 1")
                .params(ns, breakId).query(Integer.class).optional().isPresent();
        if (hasTrades) return required;
        Set<String> without = new HashSet<>(required);
        without.remove(INTERNAL);
        return without;
    }

    private Resolved resolve(UUID ns, String breakId, Ref r) {
        // 1. a world-bundle evidence record linked to the break
        Optional<Integer> current = jdbc.sql("""
                        SELECT max(e.version) FROM ledger.evidence_records e
                        JOIN ledger.break_evidence l ON l.ns = e.ns AND l.record_id = e.id AND l.break_id = ?
                        WHERE e.ns = ? AND e.id = ?""")
                .params(breakId, ns, r.recordId()).query(Integer.class).optional();
        if (current.isPresent()) {
            if (current.get() != r.version()) throw stale();
            return jdbc.sql("SELECT kind, fields::text FROM ledger.evidence_records WHERE ns = ? AND id = ? AND version = ?")
                    .params(ns, r.recordId(), r.version())
                    .query((rs, i) -> new Resolved(r.recordId(), r.version(), rs.getString(1), rs.getString(2))).single();
        }
        // 2. a trade of the break (INTERNAL_BOOKING), versioned by record_version
        Optional<Integer> trade = jdbc.sql("""
                        SELECT t.record_version FROM ledger.trades t
                        JOIN ledger.break_trades b ON b.ns = t.ns AND b.trade_id = t.id AND b.break_id = ?
                        WHERE t.ns = ? AND t.id = ?""")
                .params(breakId, ns, r.recordId()).query(Integer.class).optional();
        if (trade.isPresent()) {
            if (trade.get() != r.version()) throw stale();
            return new Resolved(r.recordId(), r.version(), INTERNAL, null);
        }
        // 3. a journal or securities entry booking one of the break's trades: immutable, so version 1
        boolean entry = jdbc.sql("""
                        SELECT 1 FROM (SELECT ns, ref, trade_id FROM ledger.journal_headers
                                       UNION ALL SELECT ns, ref, trade_id FROM ledger.securities_entries) x
                        JOIN ledger.break_trades b ON b.ns = x.ns AND b.trade_id = x.trade_id AND b.break_id = ?
                        WHERE x.ns = ? AND x.ref = ? LIMIT 1""")
                .params(breakId, ns, r.recordId()).query(Integer.class).optional().isPresent();
        if (entry) {
            if (r.version() != 1) throw stale();
            return new Resolved(r.recordId(), 1, INTERNAL, null);
        }
        throw new LedgerException(ErrorCode.INSUFFICIENT_EVIDENCE, "cited evidence is not linked to this break");
    }

    private static LedgerException stale() {
        return new LedgerException(ErrorCode.EVIDENCE_STALE, "cited evidence version is not the current one");
    }
}
