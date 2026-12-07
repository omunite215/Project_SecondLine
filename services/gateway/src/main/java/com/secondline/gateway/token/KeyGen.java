package com.secondline.gateway.token;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.GeneralSecurityException;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Base64;
import java.util.HexFormat;

/**
 * Writes the gateway's Ed25519 signing key as a private JWK (OM-05 G4). JDK only, so `make bootstrap` runs it as a
 * single-file source program on both laptops: {@code java KeyGen.java secrets/gateway-signing.jwk}.
 * Never overwrites an existing key and never prints key material. File 0644 (the container's non-root user reads
 * the bind mount), directory 0700 (other host users can't reach it); secrets/ is git- and docker-ignored.
 * OM-07: also writes {@code <name>.pub.jwk}, the public half only (no "d"), which is all the ledger may mount; for a key
 * made before OM-07 it is derived from the existing file.
 */
public final class KeyGen {
    private KeyGen() {}

    public static void main(String[] args) throws IOException, GeneralSecurityException {
        if (args.length < 1 || args.length > 2) {
            System.err.println("usage: java KeyGen.java <path to private JWK> [kid]");
            System.exit(2);
        }
        Path out = Path.of(args[0]);
        String kid = args.length == 2 ? args[1] : null; // OM-14: receipt keys are named sl-receipt-<env>-v<N> (ADR-018)
        clearDockerDirectory(out);
        clearDockerDirectory(publicPath(out));
        if (Files.exists(out)) {
            System.out.println(out + ": exists, left unchanged");
            writePublic(out, Files.readString(out, StandardCharsets.UTF_8));
            return;
        }
        Path dir = out.toAbsolutePath().getParent();
        Files.createDirectories(dir);
        Files.setPosixFilePermissions(dir, PosixFilePermissions.fromString("rwx------"));
        Files.writeString(out, jwk(KeyPairGenerator.getInstance("Ed25519").generateKeyPair(), kid), StandardCharsets.UTF_8,
                StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE);
        Files.setPosixFilePermissions(out, PosixFilePermissions.fromString("rw-r--r--"));
        System.out.println(out + ": created (Ed25519 signing key)");
        // A new key (first run or a rotation: delete the private file) replaces any public file left from the old one.
        Files.deleteIfExists(publicPath(out));
        writePublic(out, Files.readString(out, StandardCharsets.UTF_8));
    }

    /**
     * OM-19: Docker Desktop creates a missing bind source as an empty directory. An empty directory at a key path holds
     * nothing, so it is removed and the key written; anything else at that path is never touched.
     */
    static void clearDockerDirectory(Path p) throws IOException {
        if (!Files.isDirectory(p)) return;
        try (var entries = Files.list(p)) {
            if (entries.findAny().isPresent()) {
                throw new IllegalStateException(p + " is a directory and not empty: move it aside, then run make bootstrap");
            }
        }
        Files.delete(p);
        System.out.println(p + ": was an empty directory (left by Docker), replaced by the key");
    }

    /** The public JWK next to the private one; left alone if present. */
    static void writePublic(Path privateFile, String privateJwk) throws IOException {
        Path pub = publicPath(privateFile);
        if (Files.exists(pub)) return;
        Files.writeString(pub, publicOnly(privateJwk), StandardCharsets.UTF_8, StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE);
        Files.setPosixFilePermissions(pub, PosixFilePermissions.fromString("rw-r--r--"));
        System.out.println(pub + ": created (public half)");
    }

    static Path publicPath(Path privateFile) {
        String name = privateFile.getFileName().toString();
        return privateFile.resolveSibling((name.endsWith(".jwk") ? name.substring(0, name.length() - 4) : name) + ".pub.jwk");
    }

    /** Drops the private "d" member (a regex: KeyGen is JDK-only so make bootstrap needs no build); refuses anything that still looks private afterwards. */
    static String publicOnly(String privateJwk) {
        String pub = privateJwk.replaceAll(",\\s*\"d\"\\s*:\\s*\"[A-Za-z0-9_-]*\"", "")
                .replaceAll("\"d\"\\s*:\\s*\"[A-Za-z0-9_-]*\"\\s*,", "");
        if (pub.contains("\"d\"") || !pub.contains("\"x\"")) throw new IllegalStateException("cannot derive a public JWK");
        return pub;
    }

    /** RFC 8037 OKP JWK. Raw keys are the last 32 bytes of the PKCS#8 / X.509 encodings (fixed RFC 8410 prefixes). */
    static String jwk(KeyPair kp) throws GeneralSecurityException {
        return jwk(kp, null);
    }

    /** {@code kid} null = "gw-" + 16 hex of sha256(x); otherwise it must be a plain [a-z0-9-] name. */
    static String jwk(KeyPair kp, String requestedKid) throws GeneralSecurityException {
        if (requestedKid != null && !requestedKid.matches("^[a-z0-9][a-z0-9-]{0,63}$")) throw new IllegalArgumentException("kid must be [a-z0-9-]");
        byte[] d = last32(kp.getPrivate().getEncoded());
        byte[] x = last32(kp.getPublic().getEncoded());
        String kid = requestedKid != null ? requestedKid
                : "gw-" + HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(x)).substring(0, 16);
        Base64.Encoder b64 = Base64.getUrlEncoder().withoutPadding();
        String json = "{\"kty\":\"OKP\",\"crv\":\"Ed25519\",\"kid\":\"" + kid + "\",\"x\":\"" + b64.encodeToString(x)
                + "\",\"d\":\"" + b64.encodeToString(d) + "\"}\n";
        Arrays.fill(d, (byte) 0);
        return json;
    }

    private static byte[] last32(byte[] encoded) {
        return Arrays.copyOfRange(encoded, encoded.length - 32, encoded.length);
    }
}
