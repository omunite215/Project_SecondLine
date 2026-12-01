package com.secondline.gateway.guard;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Duration;
import java.util.UUID;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;

/** OM-12: the Redis RunStore's semantics (atomic counts, first halt wins, owned locks) and fail-closed outage mapping. */
class OM_12_RedisRunStoreTest {
    static final RedisRunStore STORE = new RedisRunStore(TestRedis.uri(), Duration.ofSeconds(2));
    static final Duration TTL = Duration.ofMinutes(5);

    @AfterAll
    static void close() {
        STORE.close();
    }

    @Test
    void OM_12_countIsAtomicAndRemembersTheFirstCall() {
        UUID run = UUID.randomUUID();
        RunStore.Counts a = STORE.count(run, 5, 1_000, TTL);
        RunStore.Counts b = STORE.count(run, 1, 9_000, TTL);
        assertThat(a).isEqualTo(new RunStore.Counts(1, 5, 1_000, false, null));
        assertThat(b).isEqualTo(new RunStore.Counts(2, 6, 1_000, false, null));
        STORE.markMirrored(run, 500, "OPERATOR", TTL); // the ledger's earlier creation time wins; halt + marker together
        assertThat(STORE.count(run, 1, 9_000, TTL)).isEqualTo(new RunStore.Counts(3, 7, 500, true, "OPERATOR"));
        assertThat(STORE.haltState(run)).isEqualTo(new RunStore.HaltState(true, "OPERATOR"));
        STORE.markMirrored(run, 800, "BUDGET_EXCEEDED", TTL); // never moves the start later; first halt reason kept
        assertThat(STORE.haltReason(run)).isEqualTo("OPERATOR");
        assertThat(STORE.count(run, 1, 9_000, TTL).startMillis()).isEqualTo(500);
    }

    @Test
    void OM_12_firstHaltReasonWins() {
        UUID run = UUID.randomUUID();
        assertThat(STORE.haltReason(run)).isNull();
        STORE.setHalt(run, "INVARIANT_VIOLATION", TTL);
        STORE.setHalt(run, "OPERATOR", TTL);
        assertThat(STORE.haltReason(run)).isEqualTo("INVARIANT_VIOLATION");
    }

    @Test
    void OM_12_messageCapIsStoredOnce() {
        UUID run = UUID.randomUUID();
        assertThat(STORE.messageCap(run)).isNull();
        assertThat(STORE.messageCap(run, 2, TTL)).isEqualTo(2);
        assertThat(STORE.messageCap(run, 9, TTL)).isEqualTo(2);
        assertThat(STORE.incrMessages(run, TTL)).isEqualTo(1);
        assertThat(STORE.incrMessages(run, TTL)).isEqualTo(2);
    }

    @Test
    void OM_12_lockIsOwnedAndOnlyTheOwnerReleasesIt() {
        UUID run = UUID.randomUUID();
        String t = STORE.tryLock(run, Duration.ofSeconds(30));
        assertThat(t).isNotNull();
        assertThat(STORE.tryLock(run, Duration.ofSeconds(30))).isNull();
        STORE.unlock(run, "not-the-owner");
        assertThat(STORE.tryLock(run, Duration.ofSeconds(30))).isNull();
        STORE.unlock(run, t);
        assertThat(STORE.tryLock(run, Duration.ofSeconds(30))).isNotNull();
    }

    @Test
    void OM_12_unreachableRedisIsStoreUnavailable() {
        RedisRunStore dead = new RedisRunStore("redis://127.0.0.1:1", Duration.ofMillis(200)); // starts anyway (lazy)
        assertThatThrownBy(() -> dead.haltReason(UUID.randomUUID())).isInstanceOf(StoreUnavailable.class);
        dead.close();
    }
}
