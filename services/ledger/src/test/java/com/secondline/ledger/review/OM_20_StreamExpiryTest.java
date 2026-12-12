package com.secondline.ledger.review;

import static org.assertj.core.api.Assertions.assertThat;

import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import org.junit.jupiter.api.Test;

/** OM-20 / ADR-022 (security review): an SSE stream never outlives the reviewer token that opened it. */
class OM_20_StreamExpiryTest {
    private static final Instant T0 = Instant.parse("2026-12-06T12:00:00Z");

    @Test
    void OM_20_verifiedTokenCarriesItsExpiry() {
        ReviewUsers users = ReviewUsers.load(Path.of("../../infra/review/users.json").toAbsolutePath().toString());
        ReviewTokens tokens = new ReviewTokens(users, Clock.fixed(T0, ZoneOffset.UTC));
        ReviewTokens.Issued issued = tokens.issue(users.find("usr_00001001").orElseThrow());
        ReviewTokens.Verified v = tokens.verifyExpiring(issued.token()).orElseThrow();
        assertThat(v.user().userId()).isEqualTo("usr_00001001");
        assertThat(v.expiresAt()).isEqualTo(issued.expiresAt());
    }

    @Test
    void OM_20_streamEndsAtTokenExpiryOrTheCapWhicheverIsFirst() {
        assertThat(ReviewEvents.streamTimeout(T0, T0.plus(Duration.ofMinutes(5)))).isEqualTo(Duration.ofMinutes(5));
        assertThat(ReviewEvents.streamTimeout(T0, T0.plus(Duration.ofHours(1)))).isEqualTo(ReviewEvents.MAX_STREAM);
        assertThat(ReviewEvents.streamTimeout(T0, T0.minusSeconds(1))).isEqualTo(Duration.ZERO); // expired: refuse
        assertThat(ReviewEvents.streamTimeout(T0, null)).isEqualTo(Duration.ZERO);               // unknown: fail closed
    }
}
