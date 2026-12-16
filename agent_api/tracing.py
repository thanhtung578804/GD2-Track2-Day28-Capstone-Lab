"""Export explicitly instrumented agent spans to the lab's Langfuse project."""

import base64
import os
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import NoOpTracer, Span, StatusCode, Tracer


@contextmanager
def langfuse_tracer() -> Iterator[Tracer]:
    host = os.environ.get("LANGFUSE_HOST", "").rstrip("/")
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    if not (host and public_key and secret_key):
        yield NoOpTracer()
        return

    credentials = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode("ascii")
    exporter = OTLPSpanExporter(
        endpoint=f"{host}/api/public/otel/v1/traces",
        headers={"Authorization": f"Basic {credentials}"},
        timeout=5,
    )
    provider = TracerProvider(resource=Resource.create({"service.name": "agent-api"}))
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    try:
        yield provider.get_tracer("vin-day28.agent")
    finally:
        provider.shutdown()


def trace_attributes(user: str, session: str, role: str) -> dict[str, str]:
    # Keep just correlation fields. Prompts, tool inputs/outputs, headers, and secrets are omitted.
    return {
        "langfuse.trace.name": "agent-chat",
        "langfuse.user.id": user,
        "langfuse.session.id": session,
        "langfuse.trace.metadata.role": role,
    }


def observation(tracer: Tracer, name: str, kind: str, attributes: dict[str, str]):
    return tracer.start_as_current_span(
        name,
        attributes={**attributes, "langfuse.observation.type": kind},
        record_exception=False,
        set_status_on_exception=False,
    )


def record_outcome(span: Span, outcome: str) -> None:
    span.set_attribute("langfuse.observation.metadata.outcome", outcome)
    if outcome == "error":
        span.set_status(StatusCode.ERROR)
