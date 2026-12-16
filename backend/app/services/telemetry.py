"""OpenTelemetry traces. Export is on when OTEL_EXPORTER_OTLP_ENDPOINT is set; otherwise spans are no-ops.

One request gives one trace: HTTP request > task > plan / tool / LLM call. LLM spans carry the model, token counts and
the estimated cost. Prompts, answers, tool arguments and credentials are never put into spans.
"""
from __future__ import annotations

import os
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

tracer = trace.get_tracer("jarvis")


def setup() -> bool:
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or os.environ.get("OTEL_SDK_DISABLED", "").lower() == "true":
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    if isinstance(trace.get_tracer_provider(), TracerProvider):
        return True
    provider = TracerProvider(resource=Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", "jarvis-backend")}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return True


def flush() -> None:
    f = getattr(trace.get_tracer_provider(), "force_flush", None)
    if f:
        f(3000)


@contextmanager
def span(name: str, **attributes):
    """Failures are recorded by exception type only: messages may contain user data."""
    with tracer.start_as_current_span(name, attributes=attributes, record_exception=False, set_status_on_exception=False) as s:
        try:
            yield s
        except Exception as e:
            s.set_status(Status(StatusCode.ERROR, type(e).__name__))
            raise
