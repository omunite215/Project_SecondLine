package com.secondline.gateway.observe;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.UUID;

/** Where OnPathFilter hands a finished call's sample (runs/onpath_sample.schema.json). Must return quickly. */
@FunctionalInterface
public interface OnPathSampleSink {
    void submit(UUID ns, ObjectNode sample);
}
