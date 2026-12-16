package com.secondline.ledger.supervisor;

import com.fasterxml.jackson.databind.JsonNode;
import com.secondline.contracts.CanonicalJson;
import com.secondline.contracts.ContractException;
import com.secondline.contracts.SchemaRegistry;
import com.secondline.contracts.generated.ErrorCode;
import com.secondline.ledger.LedgerException;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * OM-35 (ADR-024 Addendum A): POST /supervisor/v1/heartbeat, supervisor realm (the OM-34 key). The supervisor reports
 * its own I9 mode every 5 s; the ledger keeps only the latest, in memory. 204, or a typed 422 for a body that is not
 * strict JSON, not a runs/supervisor_heartbeat, or over 4 KiB (read bounded, contract-guardian on #220). The realm filter answers every other caller with a typed 403.
 */
@RestController
@ConditionalOnWebApplication
public class SupervisorHeartbeatController {
    private static final SchemaRegistry SCHEMAS = SchemaRegistry.load();
    /** A heartbeat is ~150 bytes; the cap bounds what an authenticated but faulty supervisor can make the ledger buffer. */
    static final int MAX_BODY_BYTES = 4096;
    private final SupervisorI9Reading reading;

    public SupervisorHeartbeatController(SupervisorI9Reading reading) {
        this.reading = reading;
    }

    @PostMapping("/supervisor/v1/heartbeat")
    public ResponseEntity<Void> heartbeat(HttpServletRequest request) throws IOException {
        byte[] raw = request.getInputStream().readNBytes(MAX_BODY_BYTES + 1);
        if (raw.length > MAX_BODY_BYTES) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "heartbeat body over " + MAX_BODY_BYTES + " bytes");
        }
        JsonNode hb;
        try {
            hb = CanonicalJson.parse(new String(raw, StandardCharsets.UTF_8));
        } catch (ContractException x) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body is not strict JSON");
        }
        if (!SCHEMAS.validate("runs/supervisor_heartbeat.schema.json", hb).isEmpty()) {
            throw new LedgerException(ErrorCode.DOMAIN_INVALID, "body does not match supervisor_heartbeat");
        }
        reading.accept(hb.get("i9_mode").asText());
        return ResponseEntity.noContent().build();
    }
}
