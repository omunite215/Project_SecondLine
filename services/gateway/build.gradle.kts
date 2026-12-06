plugins {
    alias(libs.plugins.spring.boot)
}

dependencies {
    implementation(project(":libs:contracts-java"))
    implementation(libs.spring.boot.starter.web)
    implementation(libs.spring.boot.starter.actuator)
    implementation(libs.nimbus.jose.jwt)
    implementation(libs.tink)
    implementation(libs.lettuce.core) // OM-12 run budgets/halt mirror in Redis
    implementation(libs.micrometer.tracing.bridge.otel)
    implementation(libs.opentelemetry.exporter.otlp) // OM-17: a Spring bean, so SpanExporterAllowlist wraps it
    implementation(libs.micrometer.registry.otlp) // OM-17: metrics pushed to the collector; no actuator exposure
    testImplementation(libs.opentelemetry.sdk.testing)
    testImplementation(libs.testcontainers.junit.jupiter) // OM-12: one Redis container for RedisRunStore
    testImplementation("org.yaml:snakeyaml") // version from the Boot BOM; reads ledger-internal.yaml in a parity test
}

// Gateway tests read the contracts (gateway-tools.yaml, tools/INDEX.json) straight from the repo.
tasks.test {
    systemProperty("contracts.root", rootProject.file("packages/contracts").absolutePath)
    // JDK HttpServer stubs: without TCP_NODELAY each round trip stalls ~40 ms (Nagle + delayed ACK). The JDK reads this
    // once per JVM, so it must be set before the first stub starts, not inside one test class (OM-05 bench).
    systemProperty("sun.net.httpserver.nodelay", "true")
}

tasks.bootJar {
    archiveFileName = "app.jar"
}
