package com.secondline.gateway.guard;

import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * OM-36 (ADR-014 Addendum F, KG-15 O3): Redis's restart identity, {@code INFO server} {@code run_id}, read on every
 * call and never cached. Redis down, or an answer without exactly one well-formed run_id, throws
 * {@link StoreUnavailable}: the caller answers 503 and never a stale or made-up id.
 */
public class RedisEpoch {
    private static final Pattern RUN_ID = Pattern.compile("(?m)^run_id:([^\\r\\n]*)\\r?$");
    private static final Pattern HEX40 = Pattern.compile("^[0-9a-f]{40}$");

    private final RedisRunStore store;

    public RedisEpoch(RedisRunStore store) {
        this.store = store;
    }

    public String read() {
        return parseRunId(store.serverInfo())
                .orElseThrow(() -> new StoreUnavailable("redis: INFO server has no well-formed run_id"));
    }

    /** The single {@code run_id:} line's value if it is 40 lowercase hex characters; otherwise empty. */
    public static Optional<String> parseRunId(String info) {
        if (info == null) return Optional.empty();
        Matcher m = RUN_ID.matcher(info);
        if (!m.find()) return Optional.empty();
        String v = m.group(1);
        if (m.find() || !HEX40.matcher(v).matches()) return Optional.empty(); // ambiguous or malformed
        return Optional.of(v);
    }
}
