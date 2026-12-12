package com.secondline.gateway.guard;

import java.time.Duration;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/** Test-only RunStore: the Redis semantics in memory, with a switch that makes every call fail like an outage. */
public final class MemoryRunStore implements RunStore {
    private final Map<String, Long> nums = new ConcurrentHashMap<>();
    private final Map<String, String> strs = new ConcurrentHashMap<>();
    public volatile boolean down;

    private void check() {
        if (down) throw new StoreUnavailable("store down (test)");
    }

    /** Forget everything, like a Redis restart without persistence. */
    public void wipe() {
        nums.clear();
        strs.clear();
    }

    @Override
    public synchronized Counts count(UUID run, int cost, long nowMillis, Duration ttl) {
        check();
        long calls = nums.merge(run + ":calls", 1L, Long::sum);
        long total = nums.merge(run + ":cost", (long) cost, Long::sum);
        long start = nums.computeIfAbsent(run + ":start", k -> nowMillis);
        return new Counts(calls, total, start, strs.containsKey(run + ":mirrored"), strs.get(run + ":halt"));
    }

    @Override
    public synchronized void markMirrored(UUID run, long createdMillis, String haltReason, Duration ttl) {
        check();
        nums.merge(run + ":start", createdMillis, Math::min);
        if (haltReason != null) strs.putIfAbsent(run + ":halt", haltReason);
        strs.put(run + ":mirrored", "1");
    }

    @Override
    public synchronized HaltState haltState(UUID run) {
        check();
        return new HaltState(strs.containsKey(run + ":mirrored"), strs.get(run + ":halt"));
    }

    /** Drop only the mirror marker (as if it expired or was evicted on its own). */
    public void dropMarker(UUID run) {
        strs.remove(run + ":mirrored");
    }

    @Override
    public String haltReason(UUID run) {
        check();
        return strs.get(run + ":halt");
    }

    @Override
    public void setHalt(UUID run, String reason, Duration ttl) {
        check();
        strs.putIfAbsent(run + ":halt", reason);
    }

    @Override
    public synchronized long messageCap(UUID run, long capIfAbsent, Duration ttl) {
        check();
        return nums.computeIfAbsent(run + ":msgcap", k -> capIfAbsent);
    }

    @Override
    public Long messageCap(UUID run) {
        check();
        return nums.get(run + ":msgcap");
    }

    @Override
    public long incrMessages(UUID run, Duration ttl) {
        check();
        return nums.merge(run + ":msgs", 1L, Long::sum);
    }

    @Override
    public synchronized String tryLock(UUID run, Duration lease) {
        check();
        String token = UUID.randomUUID().toString();
        return strs.putIfAbsent(run + ":lock", token) == null ? token : null;
    }

    @Override
    public synchronized void unlock(UUID run, String token) {
        check();
        strs.remove(run + ":lock", token);
    }
}
