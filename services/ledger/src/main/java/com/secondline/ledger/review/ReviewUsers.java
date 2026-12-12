package com.secondline.ledger.review;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

/**
 * OM-20 / ADR-022: the synthetic reviewers (infra/review/users.json). Unset path = no users = every login refused.
 * A malformed file stops the start (fail closed, never a partial list).
 */
public final class ReviewUsers {
    public enum Role { checker, maker, validator, engineer }

    public record User(String userId, Role role, String displayName) {}

    private static final Pattern OPAQUE = Pattern.compile("^[a-z]{2,6}_[0-9A-Za-z]{8,32}$");
    private final Map<String, User> users;

    private ReviewUsers(Map<String, User> users) {
        this.users = users;
    }

    public static ReviewUsers none() {
        return new ReviewUsers(Map.of());
    }

    public static ReviewUsers load(String path) {
        if (path == null || path.isBlank()) return none();
        try {
            JsonNode root = CanonicalJson.parse(Files.readString(Path.of(path)));
            Map<String, User> m = new java.util.LinkedHashMap<>();
            for (JsonNode u : root.path("users")) {
                String id = u.path("user_id").asText("");
                if (!OPAQUE.matcher(id).matches() || m.containsKey(id)) throw new IllegalStateException("review users: bad or duplicate user_id");
                m.put(id, new User(id, Role.valueOf(u.path("role").asText("")), u.path("display_name").asText(id)));
            }
            return new ReviewUsers(Map.copyOf(m));
        } catch (IOException | RuntimeException e) {
            throw new IllegalStateException("review users file unreadable or malformed (ledger.review.users-path)", e);
        }
    }

    public Optional<User> find(String userId) {
        return Optional.ofNullable(userId == null ? null : users.get(userId));
    }

    public Set<String> ids() {
        return users.keySet().stream().collect(Collectors.toUnmodifiableSet());
    }
}
