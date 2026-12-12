package com.secondline.ledger.review;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.regex.Pattern;

/** OM-20 keyset pages: `{items, next_cursor}`; the cursor is base64url of the last row's sort key (opaque to clients). */
final class Pages {
    static final int DEFAULT_LIMIT = 50;
    static final int MAX_LIMIT = 100;
    private static final Pattern CURSOR = Pattern.compile("^[A-Za-z0-9_-]{1,200}$");

    private Pages() {}

    static int limit(String raw) {
        if (raw == null) return DEFAULT_LIMIT;
        try {
            int n = Integer.parseInt(raw);
            if (n >= 1 && n <= MAX_LIMIT) return n;
        } catch (NumberFormatException ignored) {
            // falls through to the typed error
        }
        throw new LedgerException(ErrorCode.DOMAIN_INVALID, "limit must be 1.." + MAX_LIMIT);
    }

    /** The decoded sort key, or null for the first page. */
    static String cursor(String raw) {
        if (raw == null) return null;
        if (!CURSOR.matcher(raw).matches()) throw new LedgerException(ErrorCode.DOMAIN_INVALID, "cursor is not one this API issued");
        try {
            return new String(Base64.getUrlDecoder().decode(raw), StandardCharsets.UTF_8);
        } catch (IllegalArgumentException e) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "cursor is not one this API issued");
        }
    }

    static String encode(String key) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(key.getBytes(StandardCharsets.UTF_8));
    }

    /** rows were fetched with limit + 1: one extra row means another page, keyed by the last returned row. */
    static <R> ObjectNode page(List<R> rows, int limit, java.util.function.Function<R, JsonNode> item, java.util.function.Function<R, String> key) {
        ObjectNode out = Contracts.MAPPER.createObjectNode();
        ArrayNode items = out.putArray("items");
        rows.stream().limit(limit).forEach(r -> items.add(item.apply(r)));
        if (rows.size() > limit) out.put("next_cursor", encode(key.apply(rows.get(limit - 1))));
        else out.putNull("next_cursor");
        return out;
    }
}
