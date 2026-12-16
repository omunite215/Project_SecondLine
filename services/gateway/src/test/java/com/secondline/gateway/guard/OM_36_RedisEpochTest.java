package com.secondline.gateway.guard;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Duration;
import org.junit.jupiter.api.Test;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.utility.DockerImageName;

/** OM-36 (ADR-014 Addendum F, KG-15 O3): the gateway's reading of Redis's restart identity. SIMULATED restarts. */
class OM_36_RedisEpochTest {
    static final String ID = "3f7a9c1e5b2d4086a1c9e7f3b5d2a8c4e6f10293";

    @Test
    void OM_36_epoch_parses_only_a_40_hex_run_id_S12_REQ_007() {
        String info = "# Server\r\nredis_version:7.4.12\r\nrun_id:" + ID + "\r\ntcp_port:6379\r\n";
        assertThat(RedisEpoch.parseRunId(info)).contains(ID);
        assertThat(RedisEpoch.parseRunId("# Server\r\nredis_version:7.4.12\r\n")).isEmpty(); // no run_id line
        assertThat(RedisEpoch.parseRunId("run_id:" + ID.substring(0, 39) + "\r\n")).isEmpty(); // short
        assertThat(RedisEpoch.parseRunId("run_id:" + ID.toUpperCase() + "\r\n")).isEmpty(); // not lowercase hex
        assertThat(RedisEpoch.parseRunId("run_id:" + ID + "x\r\n")).isEmpty(); // trailing junk
        assertThat(RedisEpoch.parseRunId("master_run_id:" + ID + "\r\n")).isEmpty(); // another field's run_id
        assertThat(RedisEpoch.parseRunId("run_id:" + ID + "\r\nrun_id:" + ID.replace('3', '4') + "\r\n")).isEmpty(); // ambiguous
        assertThat(RedisEpoch.parseRunId(null)).isEmpty();
    }

    @Test
    void OM_36_redis_restart_changes_the_epoch_S12_REQ_007() throws Exception {
        // A dedicated container: DEBUG RESTART re-executes redis-server in place (same port, new run_id), which the
        // shared TestRedis container must not do under other tests. Re-exec needs a config file and an absolute
        // binary path, otherwise Redis answers "ERR failed to restart" and nothing restarts.
        try (GenericContainer<?> redis = new GenericContainer<>(DockerImageName.parse("redis:7.4.12-alpine"))
                .withCommand("sh", "-c", "printf 'save \"\"\\nappendonly no\\nenable-debug-command yes\\n' > /tmp/r.conf"
                        + " && exec /usr/local/bin/redis-server /tmp/r.conf")
                .withExposedPorts(6379)) {
            redis.start();
            try (RedisRunStore store = new RedisRunStore("redis://" + redis.getHost() + ":" + redis.getMappedPort(6379),
                    Duration.ofSeconds(2))) {
                RedisEpoch epoch = new RedisEpoch(store);
                String before = epoch.read();
                assertThat(before).matches("^[0-9a-f]{40}$");
                assertThat(epoch.read()).isEqualTo(before); // stable while Redis runs
                redis.execInContainer("redis-cli", "DEBUG", "RESTART");
                // DEBUG RESTART answers before it re-executes, so poll (≤ 5 s) until the new process answers. If the
                // id never changes, `after` stays equal to `before` and the assertion fails.
                String after = before;
                long deadline = System.nanoTime() + 5_000_000_000L;
                while (after.equals(before) && System.nanoTime() < deadline) {
                    Thread.sleep(100);
                    try {
                        after = epoch.read();
                    } catch (StoreUnavailable e) {
                        // reconnecting while the server re-executes
                    }
                }
                assertThat(after).matches("^[0-9a-f]{40}$").isNotEqualTo(before);
            }
        }
    }

    @Test
    void OM_36_redis_down_is_unavailable_never_stale_S8_REQ_007() {
        try (RedisRunStore store = new RedisRunStore("redis://127.0.0.1:1", Duration.ofMillis(200))) {
            assertThatThrownBy(() -> new RedisEpoch(store).read()).isInstanceOf(StoreUnavailable.class);
        }
    }
}
