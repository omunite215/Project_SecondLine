package com.secondline.ledger.supervisor;

import static org.assertj.core.api.Assertions.assertThat;

import java.lang.reflect.Field;
import java.lang.reflect.Modifier;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

/**
 * OM-35 (ADR-024 Addendum A, §8 REQ-008, §14 REQ-007, I9): the ledger's cached reading of the supervisor's own I9 report.
 * Live only while the last heartbeat says live and is at most stale-after old; never received, stale or not_evaluated
 * all read not live. Pure memory: the commit path reads it without any network hop (H2's span unchanged).
 */
class OM_35_SupervisorI9ReadingTest {
    static final Duration STALE = Duration.ofMillis(15_000);

    /** A clock that moves only when told: the 15 s ± 1 ms boundary must not depend on test speed. */
    static final class StepClock extends Clock {
        Instant now = Instant.parse("2026-12-15T12:00:00Z");

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }

        @Override
        public Instant instant() {
            return now;
        }
    }

    @Test
    void OM_35_stale_or_missing_heartbeat_reads_not_live_S8_REQ_008() {
        StepClock clock = new StepClock();
        SupervisorI9Reading r = new SupervisorI9Reading(clock, STALE);
        assertThat(r.live()).as("never received").isFalse();

        r.accept(SupervisorI9Reading.LIVE);
        assertThat(r.live()).isTrue();
        clock.now = clock.now.plus(STALE);
        assertThat(r.live()).as("exactly 15 s old: still live (at most stale-after)").isTrue();
        clock.now = clock.now.plusMillis(1);
        assertThat(r.live()).as("15 s + 1 ms: stale").isFalse();

        r.accept(SupervisorI9Reading.LIVE);
        assertThat(r.live()).as("a fresh live heartbeat restores the reading").isTrue();
        r.accept("not_evaluated");
        assertThat(r.live()).as("the supervisor itself reports not_evaluated").isFalse();
        clock.now = clock.now.minusMillis(1);
        assertThat(r.live()).as("a clock step back never makes a not_evaluated report live").isFalse();
    }

    @Test
    void OM_35_commit_path_reads_only_the_cache_S8_REQ_008() {
        // Nothing but a clock, the stale bound and the last heartbeat: no client, socket, datasource or template to call.
        Set<Class<?>> allowed = Set.of(Clock.class, Duration.class, AtomicReference.class, String.class);
        Field[] fields = Arrays.stream(SupervisorI9Reading.class.getDeclaredFields())
                .filter(f -> !f.isSynthetic()).toArray(Field[]::new);
        assertThat(fields).isNotEmpty();
        for (Field f : fields) {
            assertThat(allowed).as(f.getName()).contains(f.getType());
            if (!Modifier.isStatic(f.getModifiers())) assertThat(Modifier.isFinal(f.getModifiers())).as(f.getName()).isTrue();
        }
    }
}
