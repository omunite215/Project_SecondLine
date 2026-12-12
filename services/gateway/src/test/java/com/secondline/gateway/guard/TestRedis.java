package com.secondline.gateway.guard;

import org.testcontainers.containers.GenericContainer;
import org.testcontainers.utility.DockerImageName;

/** One Redis per test JVM (16 GB laptop), the same pin as infra/compose (redis:7.4.12-alpine), no persistence. */
public final class TestRedis {
    private TestRedis() {}

    private static GenericContainer<?> redis;

    public static synchronized String uri() {
        if (redis == null) {
            redis = new GenericContainer<>(DockerImageName.parse("redis:7.4.12-alpine"))
                    .withCommand("redis-server", "--save", "", "--appendonly", "no").withExposedPorts(6379);
            redis.start();
        }
        return "redis://" + redis.getHost() + ":" + redis.getMappedPort(6379);
    }
}
