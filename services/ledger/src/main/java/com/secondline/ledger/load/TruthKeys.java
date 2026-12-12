package com.secondline.ledger.load;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.Locale;
import java.util.Set;

/**
 * Key names that exist only in hidden truth (ADR-015, T-DOM-03): every property name in scenario/truth.schema.json
 * that the visible WorldBundle schema doesn't also use, plus {@link #EXTRA}. Shared names (break_id, isin,
 * currency, …) are visible by design, so "any truth-schema name" would reject every bundle.
 *
 * <p>OM-28 (golden rule 4): the truth schema is not on this classpath. contracts-java derives the set at build time
 * and ships only sha256 digests of the lower-cased names ({@value #RESOURCE}), so the image holds no truth vocabulary.
 * A key is a truth key iff the digest of its lower-cased form is in that set. Fails closed: a missing, malformed or
 * truncated resource stops the ledger from starting.
 */
public final class TruthKeys {
    static final String RESOURCE = "contracts/denylist/truth-keys.sha256";
    /** Not truth.schema properties, but truth-only all the same (rules/truth-isolation.md lists them). */
    static final Set<String> EXTRA = Set.of("truth_ref", "canary", "explanation");

    private final Set<String> digests;

    private TruthKeys(Set<String> digests) {
        this.digests = Set.copyOf(digests);
    }

    /**
     * Floor on the shipped list (22 when written). A truncated file would silently shrink the denylist and let truth
     * keys through, so fewer than this stops the ledger instead.
     */
    static final int MIN_DIGESTS = 10;
    private static final java.util.regex.Pattern DIGEST = java.util.regex.Pattern.compile("[0-9a-f]{64}");

    public static TruthKeys load() {
        return load(TruthKeys.class.getClassLoader().getResourceAsStream(RESOURCE));
    }

    /** Parses the digest list; fails closed on a missing stream, a malformed line or a too-short list. */
    static TruthKeys load(InputStream in) {
        if (in == null) throw new IllegalStateException("truth-key denylist missing from classpath: " + RESOURCE);
        Set<String> d = new HashSet<>();
        try (in) {
            for (String line : new String(in.readAllBytes(), StandardCharsets.US_ASCII).lines().toList()) {
                String l = line.strip();
                if (l.isEmpty()) continue;
                if (!DIGEST.matcher(l).matches()) throw new IllegalStateException("malformed line in " + RESOURCE);
                d.add(l);
            }
        } catch (IOException e) {
            throw new IllegalStateException("cannot read " + RESOURCE, e);
        }
        if (d.size() < MIN_DIGESTS) {
            throw new IllegalStateException(RESOURCE + " has " + d.size() + " digests, fewer than " + MIN_DIGESTS);
        }
        EXTRA.forEach(k -> d.add(sha256(k)));
        return new TruthKeys(d);
    }

    /** True iff {@code key} (any case) is a truth-only name. */
    public boolean contains(String key) {
        return digests.contains(sha256(key.toLowerCase(Locale.ROOT)));
    }

    static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(
                    MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
