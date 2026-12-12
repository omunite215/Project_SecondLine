package com.secondline.ledger.admin;

import static com.secondline.ledger.admin.OM_04_AdminApiTest.assertError;
import static com.secondline.ledger.admin.OM_04_AdminApiTest.create;
import static com.secondline.ledger.admin.OM_04_AdminApiTest.perform;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.Digests;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MvcResult;

/** OM-15 §6 SEC-14: a fixture is loaded only if it is the one the manifest names (bundle_sha256 = sha256 of its JCS). */
class OM_15_BundleHashTest {
    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static MvcResult load(UUID ns, String json, String sha) throws Exception {
        return perform(post("/admin/v1/ns/" + ns + ":load" + (sha == null ? "" : "?bundle_sha256=" + sha))
                .contentType(MediaType.APPLICATION_JSON).content(json));
    }

    @Test
    void OM_15_matchingHashLoads() throws Exception {
        ObjectNode b = Bundles.minimal();
        assertThat(load(create(), b.toString(), Digests.sha256Canonical(b)).getResponse().getStatus()).isEqualTo(201);
    }

    @Test
    void OM_15_tamperedFixtureIsRejectedAndNothingIsWritten() throws Exception {
        ObjectNode good = Bundles.minimal();
        String sha = Digests.sha256Canonical(good);
        ObjectNode tampered = good.deepCopy();
        ((ObjectNode) tampered.withArray("trades").get(0)).put("quantity", "999999");
        UUID ns = create();
        assertError(load(ns, tampered.toString(), sha), 422, "DOMAIN_INVALID");
        // The ns is still EMPTY: the genuine bundle loads into it as a first load (201), not a conflict.
        assertThat(load(ns, good.toString(), sha).getResponse().getStatus()).isEqualTo(201);
    }

    @Test
    void OM_15_malformedHashRejected() throws Exception {
        ObjectNode b = Bundles.minimal();
        for (String bad : new String[] {"abc", "sha256:XYZ", "sha256:" + "0".repeat(63)}) {
            assertError(load(create(), b.toString(), bad), 422, "DOMAIN_INVALID");
        }
    }

    @Test
    void OM_15_withoutTheParameterLoadsAsBefore() throws Exception {
        assertThat(load(create(), Bundles.minimal().toString(), null).getResponse().getStatus()).isEqualTo(201);
    }
}
