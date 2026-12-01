package com.secondline.gateway.guard;

import io.lettuce.core.RedisClient;
import io.lettuce.core.RedisException;
import io.lettuce.core.ScriptOutputType;
import io.lettuce.core.SetArgs;
import io.lettuce.core.api.StatefulRedisConnection;
import io.lettuce.core.api.sync.RedisCommands;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.function.Function;

/**
 * {@link RunStore} on Redis (Lettuce). Keys are {@code sl:run:{<run>}:<field>} (one hash slot per run) and expire with
 * the run's TTL. Not authoritative: compose runs Redis without persistence, and the guard re-mirrors from the ledger.
 */
public final class RedisRunStore implements RunStore, AutoCloseable {
    private static final String COUNT = """
            local calls = redis.call('INCR', KEYS[1])
            local cost = redis.call('INCRBY', KEYS[2], ARGV[1])
            redis.call('SET', KEYS[3], ARGV[2], 'NX')
            local start = redis.call('GET', KEYS[3])
            for i = 1, 3 do redis.call('PEXPIRE', KEYS[i], ARGV[3]) end
            return {calls, cost, tonumber(start)}""";
    private static final String UNLOCK = """
            if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
            return 0""";

    private final RedisClient client;
    private volatile StatefulRedisConnection<String, String> conn;

    /** Connects lazily: a gateway that starts while Redis is down fails closed per call instead of refusing to boot. */
    public RedisRunStore(String uri, Duration timeout) {
        this.client = RedisClient.create(uri);
        this.client.setDefaultTimeout(timeout);
    }

    private synchronized StatefulRedisConnection<String, String> connection() {
        if (conn == null || !conn.isOpen()) {
            try {
                conn = client.connect();
            } catch (RedisException e) {
                throw new StoreUnavailable("redis unreachable", e);
            }
        }
        return conn;
    }

    private static String key(UUID run, String field) {
        return "sl:run:{" + run + "}:" + field;
    }

    private <T> T run(Function<RedisCommands<String, String>, T> op) {
        try {
            return op.apply(connection().sync());
        } catch (RedisException e) {
            throw new StoreUnavailable("redis: " + e.getClass().getSimpleName(), e); // class only: no key/value in logs
        }
    }

    @Override
    public Counts count(UUID run, int cost, long nowMillis, Duration ttl) {
        List<Long> r = run(c -> c.eval(COUNT, ScriptOutputType.MULTI,
                new String[] {key(run, "calls"), key(run, "cost"), key(run, "start")},
                Integer.toString(cost), Long.toString(nowMillis), Long.toString(ttl.toMillis())));
        if (r == null || r.size() != 3 || r.contains(null)) throw new StoreUnavailable("redis: unexpected count reply");
        return new Counts(r.get(0), r.get(1), r.get(2));
    }

    @Override
    public String haltReason(UUID run) {
        return run(c -> c.get(key(run, "halt")));
    }

    @Override
    public void setHalt(UUID run, String reason, Duration ttl) {
        run(c -> c.set(key(run, "halt"), reason, SetArgs.Builder.nx().px(ttl.toMillis())));
    }

    @Override
    public long messageCap(UUID run, long capIfAbsent, Duration ttl) {
        return run(c -> {
            c.set(key(run, "msgcap"), Long.toString(capIfAbsent), SetArgs.Builder.nx().px(ttl.toMillis()));
            return Long.parseLong(c.get(key(run, "msgcap")));
        });
    }

    @Override
    public Long messageCap(UUID run) {
        String v = run(c -> c.get(key(run, "msgcap")));
        return v == null ? null : Long.valueOf(v);
    }

    @Override
    public long incrMessages(UUID run, Duration ttl) {
        return run(c -> {
            long n = c.incr(key(run, "msgs"));
            c.pexpire(key(run, "msgs"), ttl.toMillis());
            return n;
        });
    }

    @Override
    public String tryLock(UUID run, Duration lease) {
        String token = UUID.randomUUID().toString();
        String ok = run(c -> c.set(key(run, "lock"), token, SetArgs.Builder.nx().px(lease.toMillis())));
        return "OK".equals(ok) ? token : null;
    }

    @Override
    public void unlock(UUID run, String token) {
        run(c -> c.eval(UNLOCK, ScriptOutputType.INTEGER, new String[] {key(run, "lock")}, token));
    }

    @Override
    public void close() {
        if (conn != null) conn.close();
        client.shutdown();
    }
}
