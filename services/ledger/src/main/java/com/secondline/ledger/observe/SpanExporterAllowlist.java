package com.secondline.ledger.observe;

import io.opentelemetry.sdk.trace.export.SpanExporter;
import org.springframework.beans.factory.config.BeanPostProcessor;

/** OM-17 (OM-15 rule): wraps every SpanExporter bean (OTLP, test exporters) in a {@link FilteringSpanExporter}. */
public class SpanExporterAllowlist implements BeanPostProcessor {
    @Override
    public Object postProcessAfterInitialization(Object bean, String name) {
        return bean instanceof SpanExporter e && !(bean instanceof FilteringSpanExporter) ? new FilteringSpanExporter(e) : bean;
    }
}
