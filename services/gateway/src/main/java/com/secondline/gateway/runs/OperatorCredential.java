package com.secondline.gateway.runs;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * The harness operator secret (GATEWAY_OPERATOR_TOKEN): POST /v1/runs and, since OM-36, GET /v1/redis-epoch. An unset
 * secret matches no caller (G5); a set one shorter than 32 characters stops startup (insecure-defaults). Constant-time.
 */
public final class OperatorCredential {
    private final byte[] token;

    public OperatorCredential(String token) {
        this.token = token == null ? new byte[0] : token.getBytes(StandardCharsets.UTF_8);
    }

    /** The configured secret, refused at startup when set but too short to resist guessing. */
    public static OperatorCredential configured(String token) {
        if (token != null && !token.isEmpty() && token.length() < 32) {
            throw new IllegalStateException("gateway.operator-token (GATEWAY_OPERATOR_TOKEN) must be at least 32 characters");
        }
        return new OperatorCredential(token);
    }

    public boolean matches(String bearer) {
        if (token.length == 0 || bearer == null) return false;
        return MessageDigest.isEqual(token, bearer.getBytes(StandardCharsets.UTF_8));
    }
}
