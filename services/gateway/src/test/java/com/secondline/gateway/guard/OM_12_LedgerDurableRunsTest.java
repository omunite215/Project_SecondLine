package com.secondline.gateway.guard;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.secondline.contracts.Contracts;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.gateway.GatewayException;
import com.secondline.gateway.client.LedgerClient;
import com.secondline.gateway.client.LedgerResponse;
import java.util.UUID;
import org.junit.jupiter.api.Test;

/** OM-12 (contract review): the ledger's run state is trusted only when it is on-contract and about THIS run. */
class OM_12_LedgerDurableRunsTest {
    static final UUID NS = UUID.fromString("11111111-1111-4111-8111-111111111111");
    final LedgerClient ledger = mock(LedgerClient.class);
    final LedgerDurableRuns runs = new LedgerDurableRuns(ledger);

    static LedgerResponse ok(UUID run, String status, String createdAt) {
        var b = Contracts.MAPPER.createObjectNode().put("run_id", run.toString()).put("status", status).put("created_at", createdAt);
        if ("HALTED".equals(status)) b.put("halt_reason", "OPERATOR").put("halted_at", "2026-12-01T10:00:00Z");
        return new LedgerResponse(200, b.put("history_incomplete", false));
    }

    static void unavailable(Runnable r) {
        assertThatThrownBy(r::run).isInstanceOf(GatewayException.class)
                .satisfies(e -> assertThat(((GatewayException) e).code()).isEqualTo(ErrorCode.RETRYABLE_UNAVAILABLE));
    }

    @Test
    void OM_12_onContractAnswerIsUsed() {
        UUID run = UUID.randomUUID();
        when(ledger.runStatus(NS, run)).thenReturn(ok(run, "HALTED", "2026-12-01T09:00:00Z"));
        DurableRuns.State s = runs.status(NS, run);
        assertThat(s.halted()).isTrue();
        assertThat(s.reason()).isEqualTo("OPERATOR");
    }

    @Test
    void OM_12_anAnswerAboutAnotherRunIsNotTrusted() {
        UUID run = UUID.randomUUID();
        when(ledger.runStatus(NS, run)).thenReturn(ok(UUID.randomUUID(), "ACTIVE", "2026-12-01T09:00:00Z")); // could hide a halt
        unavailable(() -> runs.status(NS, run));
    }

    @Test
    void OM_12_unparseableOrOffContractAnswersFailClosed() {
        UUID run = UUID.randomUUID();
        when(ledger.runStatus(NS, run)).thenReturn(ok(run, "ACTIVE", "0000-02-30T25:61:61Z")); // matches the pattern, not a time
        unavailable(() -> runs.status(NS, run));
        when(ledger.runStatus(NS, run)).thenReturn(new LedgerResponse(200, Contracts.MAPPER.createObjectNode().put("status", "ACTIVE")));
        unavailable(() -> runs.status(NS, run));
        when(ledger.runStatus(NS, run)).thenReturn(new LedgerResponse(500, null));
        unavailable(() -> runs.status(NS, run));
        when(ledger.runStatus(NS, run)).thenReturn(null);
        unavailable(() -> runs.status(NS, run));
    }

    @Test
    void OM_12_unknownRunIsPermissionDenied() {
        UUID run = UUID.randomUUID();
        when(ledger.runStatus(NS, run)).thenReturn(new LedgerResponse(403, Contracts.MAPPER.createObjectNode()));
        assertThatThrownBy(() -> runs.status(NS, run)).isInstanceOf(GatewayException.class)
                .satisfies(e -> assertThat(((GatewayException) e).code()).isEqualTo(ErrorCode.PERMISSION_DENIED));
    }
}
