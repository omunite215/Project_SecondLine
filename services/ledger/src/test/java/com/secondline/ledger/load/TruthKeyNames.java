package com.secondline.ledger.load;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Path;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.Locale;
import java.util.Set;
import java.util.TreeSet;

/**
 * Test-only: the plain truth-key names, read from the repo's contracts (system property contracts.root), never from
 * the classpath. The shipped jar has only their digests (OM-28), so tests that need to place a real truth key in a
 * bundle get the names here: truth.schema property names minus world_bundle's, plus TruthKeys.EXTRA.
 */
final class TruthKeyNames {
    private TruthKeyNames() {}

    static final Path ROOT = Path.of(System.getProperty("contracts.root"));

    static Set<String> fromSchemas() {
        Set<String> keys = propertyNames(ROOT.resolve("scenario/truth.schema.json"));
        keys.removeAll(propertyNames(ROOT.resolve("scenario/world_bundle.schema.json")));
        keys.addAll(TruthKeys.EXTRA);
        return Set.copyOf(keys);
    }

    private static Set<String> propertyNames(Path schema) {
        JsonNode root;
        try {
            root = Contracts.MAPPER.readTree(schema.toFile());
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
        Set<String> out = new TreeSet<>();
        Deque<JsonNode> todo = new ArrayDeque<>();
        todo.push(root);
        while (!todo.isEmpty()) {
            JsonNode n = todo.pop();
            if (n.isObject()) {
                n.properties().forEach(e -> {
                    if (e.getKey().equals("properties") && e.getValue().isObject()) {
                        e.getValue().fieldNames().forEachRemaining(k -> out.add(k.toLowerCase(Locale.ROOT)));
                    }
                    todo.push(e.getValue());
                });
            } else if (n.isArray()) {
                n.forEach(todo::push);
            }
        }
        return out;
    }
}
