package com.secondline.gateway.observe;

import io.opentelemetry.sdk.trace.export.SpanExporter;
import org.springframework.beans.factory.config.BeanPostProcessor;

/** OM-15: wraps every SpanExporter bean (OTLP, test exporters) in a {@link FilteringSpanExporter}. */
public class SpanExporterAllowlist implements BeanPostProcessor {
    @Override
    public Object postProcessAfterInitialization(Object bean, String name) {
        return bean instanceof SpanExporter e && !(bean instanceof FilteringSpanExporter) ? new FilteringSpanExporter(e) : bean;
    }
}
