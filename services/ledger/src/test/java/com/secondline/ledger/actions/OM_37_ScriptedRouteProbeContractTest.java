package com.secondline.ledger.actions;

import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.Contracts;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import java.util.UUID;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MvcResult;

/**
 * OM-37 / KG-15 #246: the runner's reviewer preflight tells a disabled scripted-checker route from an enabled one by the
 * error_response message alone (both are 403 PERMISSION_DENIED on an unknown namespace). Rewording either message would
 * make the probe read "enabled" silently, so both answers are pinned here, on the ledger side. ADR-014 Addendum C.
 */
class OM_37_ScriptedRouteProbeContractTest {
    static final String DISABLED = "the scripted reviewer route is disabled"; // sl_eval.runner.stack.SCRIPTED_ROUTE_DISABLED

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    static JsonNode probe(boolean enabled) throws Exception {
        MvcResult r = OM_11_T_SEC_04_CheckerIdentityTest.decide(Services.approvalsMvc(enabled), UUID.randomUUID(),
                UUID.randomUUID().toString(), "sha256:" + "0".repeat(64), "usr_scriptedreviewer");
        assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(403);
        return Contracts.MAPPER.readTree(r.getResponse().getContentAsString());
    }

    @Test
    void OM_37_disabled_route_answers_the_message_the_KG_15_probe_reads_S14_REQ_007() throws Exception {
        JsonNode body = probe(false);
        assertThat(body.path("error_code").asText()).isEqualTo("PERMISSION_DENIED");
        assertThat(body.path("message").asText()).isEqualTo(DISABLED);
    }

    @Test
    void OM_37_enabled_route_on_an_unknown_ns_answers_a_different_message_S14_REQ_007() throws Exception {
        JsonNode body = probe(true);
        assertThat(body.path("error_code").asText()).isEqualTo("PERMISSION_DENIED");
        assertThat(body.path("message").asText()).isNotEqualTo(DISABLED);
    }
}
