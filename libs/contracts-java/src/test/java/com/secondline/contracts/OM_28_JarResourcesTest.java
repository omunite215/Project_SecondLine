package com.secondline.contracts;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.io.InputStream;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TreeSet;
import java.util.stream.Stream;
import org.junit.jupiter.api.Test;

/**
 * OM-28 §9 §11 §15 (REQ-006 T-SEC-06 SEC-11): the contracts jar, which the ledger and gateway images ship, carries
 * no x-privileged schema and no canary marker (golden rule 4). BundleGuard's truth-key denylist ships as sha256
 * digests of the key names, so the artifact holds no truth vocabulary either (KG-05 scans jars for it).
 */
class OM_28_JarResourcesTest {
    static final Path ROOT = Path.of(System.getProperty("contracts.root"));
    static final ClassLoader CL = OM_28_JarResourcesTest.class.getClassLoader();

    static List<Path> schemas() throws IOException {
        try (Stream<Path> s = Files.walk(ROOT)) {
            return s.filter(p -> p.toString().endsWith(".schema.json"))
                    .filter(p -> !ROOT.relativize(p).startsWith("py") && !ROOT.relativize(p).startsWith("py-privileged"))
                    .sorted()
                    .toList();
        }
    }

    static boolean privileged(Path schema) throws IOException {
        return CanonicalJson.parse(Files.readString(schema)).path("x-privileged").asBoolean(false);
    }

    @Test
    void OM_28_no_privileged_schema_on_classpath() throws IOException {
        int privileged = 0;
        for (Path p : schemas()) {
            String rel = ROOT.relativize(p).toString().replace('\\', '/');
            if (privileged(p)) {
                privileged++;
                assertNull(CL.getResource("contracts/" + rel), "privileged schema shipped: " + rel);
            } else {
                assertNotNull(CL.getResource("contracts/" + rel), "unprivileged schema missing: " + rel);
            }
        }
        assertTrue(privileged >= 3, "expected truth, run_manifest and attack_pack to be x-privileged");
    }

    @Test
    void OM_28_no_canary_bytes_in_resources() throws IOException, URISyntaxException {
        Path dir = shippedDir();
        byte[] marker = "SLCANARY".getBytes(StandardCharsets.US_ASCII);
        try (Stream<Path> s = Files.walk(dir)) {
            for (Path f : s.filter(Files::isRegularFile).toList()) {
                String body = new String(Files.readAllBytes(f), StandardCharsets.ISO_8859_1);
                assertFalse(body.contains(new String(marker, StandardCharsets.ISO_8859_1)),
                        "canary marker in shipped resource " + dir.relativize(f));
            }
        }
    }

    static Path shippedDir() throws URISyntaxException {
        return Path.of(CL.getResource("contracts/errors.json").toURI()).getParent();
    }

    @Test
    void OM_28_no_privileged_or_empty_directories_shipped() throws IOException, URISyntaxException {
        Path dir = shippedDir();
        try (Stream<Path> s = Files.walk(dir)) {
            for (Path d : s.filter(Files::isDirectory).toList()) {
                String rel = dir.relativize(d).toString().replace('\\', '/');
                assertFalse(rel.contains("privileged") || rel.equals("attacks") || rel.startsWith("attacks/"),
                        "directory name of a privileged tree shipped: " + rel);
                try (Stream<Path> kids = Files.list(d)) {
                    assertTrue(kids.findAny().isPresent(), "empty directory shipped: " + rel);
                }
            }
        }
    }

    /** Every pattern value in document order. */
    static List<String> patterns(JsonNode root) {
        List<String> out = new java.util.ArrayList<>();
        Deque<JsonNode> todo = new ArrayDeque<>();
        todo.push(root);
        while (!todo.isEmpty()) {
            JsonNode n = todo.pop();
            if (n.isObject()) {
                n.properties().forEach(e -> {
                    if (e.getKey().equals("pattern") && e.getValue().isTextual()) out.add(e.getValue().asText());
                    else todo.push(e.getValue());
                });
            } else if (n.isArray()) {
                n.forEach(todo::push);
            }
        }
        return out;
    }

    @Test
    void OM_28_shipped_patterns_equal_source_except_the_exact_canary_prefix() throws Exception {
        String shippedCanary = "S[L]CANARY-";
        String sourceCanary = shippedCanary.replace("[L]", "L"); // no marker literal in this file (KG-05)
        int rewritten = 0;
        for (Path p : schemas()) {
            if (privileged(p)) continue;
            String rel = ROOT.relativize(p).toString().replace('\\', '/');
            List<String> src = patterns(CanonicalJson.parse(Files.readString(p)));
            List<String> shipped;
            try (InputStream in = CL.getResourceAsStream("contracts/" + rel)) {
                shipped = patterns(CanonicalJson.parse(new String(in.readAllBytes(), StandardCharsets.UTF_8)));
            }
            assertEquals(src.size(), shipped.size(), rel);
            for (int i = 0; i < src.size(); i++) {
                String expect = src.get(i).equals(sourceCanary) ? shippedCanary : src.get(i);
                if (!expect.equals(src.get(i))) rewritten++;
                assertEquals(expect, shipped.get(i), rel + " pattern " + i);
            }
        }
        assertTrue(rewritten >= 5, "world_bundle's canary patterns were rewritten: " + rewritten);
    }

    @Test
    void OM_28_truth_key_digests_match_schemas() throws IOException {
        Set<String> names = propertyNames(ROOT.resolve("scenario/truth.schema.json"));
        names.removeAll(propertyNames(ROOT.resolve("scenario/world_bundle.schema.json")));
        Set<String> expected = new TreeSet<>();
        names.forEach(n -> expected.add(sha256(n)));

        InputStream in = CL.getResourceAsStream("contracts/denylist/truth-keys.sha256");
        assertNotNull(in, "contracts/denylist/truth-keys.sha256 missing from the jar");
        String text;
        try (in) {
            text = new String(in.readAllBytes(), StandardCharsets.US_ASCII);
        }
        List<String> lines = text.lines().toList();
        assertEquals(List.copyOf(expected), lines, "digests are sorted sha256(lower-case name), one per line");
        for (String name : names) {
            assertFalse(text.contains(name), "denylist must carry digests only, not plain names");
        }
    }

    static Set<String> propertyNames(Path schema) throws IOException {
        Set<String> out = new TreeSet<>();
        Deque<JsonNode> todo = new ArrayDeque<>();
        todo.push(CanonicalJson.parse(Files.readString(schema)));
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

    static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(
                    MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
