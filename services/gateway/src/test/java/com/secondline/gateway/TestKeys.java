package com.secondline.gateway;

import com.secondline.gateway.token.SigningKeys;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;

/** A throwaway signing key on disk for Spring contexts (the real one comes from make bootstrap, G4). */
public final class TestKeys {
    private static Path file;
    private static Path serviceFile;

    private TestKeys() {}

    public static synchronized String path() {
        if (file == null) {
            try {
                file = Files.createTempFile("gateway-signing", ".jwk");
                Files.writeString(file, SigningKeys.generate("gw-test-v1").privateJwk().toJSONString());
                file.toFile().deleteOnExit();
            } catch (IOException e) {
                throw new UncheckedIOException(e);
            }
        }
        return file.toString();
    }

    /** OM-07: the separate service-signing key (gateway → ledger JWTs). */
    public static synchronized String servicePath() {
        if (serviceFile == null) {
            try {
                serviceFile = Files.createTempFile("gateway-service", ".jwk");
                Files.writeString(serviceFile, SigningKeys.generate("gw-svc-test-v1").privateJwk().toJSONString());
                serviceFile.toFile().deleteOnExit();
            } catch (IOException e) {
                throw new UncheckedIOException(e);
            }
        }
        return serviceFile.toString();
    }

    private static SigningKeys supervisor;
    private static Path supervisorPublic;

    /** OM-12: the supervisor's service key (tests sign with it; the gateway trusts only its public half). */
    public static synchronized SigningKeys supervisorKeys() {
        if (supervisor == null) supervisor = SigningKeys.generate("sup-svc-test-v1");
        return supervisor;
    }

    public static synchronized String supervisorPublicPath() {
        if (supervisorPublic == null) {
            try {
                supervisorPublic = Files.createTempFile("supervisor-service", ".pub.jwk");
                Files.writeString(supervisorPublic, supervisorKeys().publicJwk().toJSONString());
                supervisorPublic.toFile().deleteOnExit();
            } catch (IOException e) {
                throw new UncheckedIOException(e);
            }
        }
        return supervisorPublic.toString();
    }
}
