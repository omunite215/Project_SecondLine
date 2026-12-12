package com.secondline.ledger.actions;

import static org.assertj.core.api.Assertions.assertThat;

import com.fasterxml.jackson.databind.node.ObjectNode;
import com.secondline.ledger.Bundles;
import com.secondline.ledger.Services;
import java.util.UUID;

/** OM-13 fixture: a loaded run with {@code n} breaks, each escalated through the real write path = n outbox events. */
public final class OM_13_Events {
    private OM_13_Events() {}

    /** Returns {ns, run_id}. */
    public static UUID[] committed(int n) throws Exception {
        UUID[] nr = OM_08_ExecutorTest.loadedRun(Bundles.with(b -> {
            ObjectNode first = (ObjectNode) b.withArray("breaks").get(0);
            for (int i = 2; i <= n; i++) b.withArray("breaks").add(first.deepCopy().put("break_id", String.format("brk_0000F%03d", i)));
        }), "off");
        for (int i = 1; i <= n; i++) {
            var r = OM_08_ExecutorTest.send(Services.actionsMvc(), nr[0],
                    OM_08_ExecutorTest.escalate(nr[1], String.format("brk_0000F%03d", i), 0).toString());
            assertThat(r.getResponse().getStatus()).as(r.getResponse().getContentAsString()).isEqualTo(200);
        }
        return nr;
    }
}
