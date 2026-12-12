package com.secondline.ledger.actions;

import static com.secondline.ledger.LedgerDb.app;
import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.LedgerDb;
import com.secondline.ledger.Services;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.simple.JdbcClient;

/**
 * OM-14 review #100 (T-SEC-05): commits on different breaks and gateway-stage DENYs, all on ONE run and released at
 * once, still give one chain: seq contiguous from 1, each receipt linking the previous hash, no fork, nothing lost.
 */
class OM_14_ReceiptConcurrencyTest {
    static final int COMMITS = 6;
    static final int DENIES = 6;

    @BeforeAll
    static void schema() {
        LedgerDb.migrate();
    }

    @Test
    void T_SEC_05_concurrentWritersOnOneRunKeepOneContiguousChain() throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.with(b -> {
            ObjectNode first = (ObjectNode) b.withArray("breaks").get(0);
            for (int i = 2; i <= COMMITS; i++) b.withArray("breaks").add(first.deepCopy().put("break_id", String.format("brk_0000F%03d", i)));
        }), "off");
        // Services.DS, the DataSource Services.TX binds: LedgerDb.app() is a NEW DataSource per call, whose statements would
        // autocommit outside the transaction and drop the per-run advisory lock at once
        ReceiptWriter gatewaySide = new ReceiptWriter(JdbcClient.create(Services.DS));
        CountDownLatch go = new CountDownLatch(1);
        List<Callable<Integer>> work = new ArrayList<>();
        for (int i = 1; i <= COMMITS; i++) {
            String body = OM_08_ExecutorTest.escalate(nr[1], String.format("brk_0000F%03d", i), 0).toString();
            work.add(() -> {
                go.await();
                return OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0], body).getResponse().getStatus();
            });
        }
        for (int i = 0; i < DENIES; i++) {
            work.add(() -> {
                go.await();
                Services.TX.executeWithoutResult(s -> gatewaySide.issueDenied(nr[0], nr[1], UUID.randomUUID().toString(),
                        "sha256:" + "e".repeat(64), ErrorCode.POLICY_DENIED, UUID.randomUUID(), null, Instant.now()));
                return 200;
            });
        }
        ExecutorService pool = Executors.newFixedThreadPool(work.size());
        try {
            List<Future<Integer>> done = new ArrayList<>();
            for (Callable<Integer> c : work) done.add(pool.submit(c));
            go.countDown();
            for (Future<Integer> f : done) assertThat(f.get(60, TimeUnit.SECONDS)).isEqualTo(200);
        } finally {
            pool.shutdownNow();
        }

        List<Integer> seqs = JdbcClient.create(app()).sql("SELECT seq FROM ledger.receipts WHERE run_id = ? ORDER BY seq").param(nr[1])
                .query(Integer.class).list();
        List<Integer> expected = new ArrayList<>();
        for (int i = 1; i <= COMMITS + DENIES; i++) expected.add(i);
        assertThat(seqs).isEqualTo(expected);

        String previous = "GENESIS";
        List<String> chain = JdbcClient.create(app()).sql("SELECT receipt FROM ledger.receipts WHERE run_id = ? ORDER BY seq").param(nr[1])
                .query(String.class).list();
        for (String text : chain) {
            JsonNode r = CanonicalJson.parse(text);
            assertThat(r.get("previous_receipt_hash").asText()).isEqualTo(previous);
            assertThat(OM_08_ExecutorTest.receiptHash(r)).isEqualTo(r.get("receipt_hash").asText());
            previous = r.get("receipt_hash").asText();
        }
        assertThat(chain.stream().filter(t -> t.contains("\"decision\":\"DENY\"")).count()).isEqualTo(DENIES);
    }
}
