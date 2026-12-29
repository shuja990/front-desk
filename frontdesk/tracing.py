"""Langfuse: a recording of every step the AI took, with time and cost.

Langfuse accepts OpenTelemetry, a common standard for this kind of recording, and Pydantic AI
already speaks it. So we only need to say where to send it.
"""

import base64
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pydantic_ai.capabilities import Instrumentation
from pydantic_ai.models.instrumented import InstrumentationSettings

from . import config

_provider: TracerProvider | None = None


def enabled() -> bool:
    return bool(config.LANGFUSE_PUBLIC_KEY and config.LANGFUSE_SECRET_KEY)


def start() -> None:
    global _provider
    if _provider or not enabled():
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    login = base64.b64encode(f"{config.LANGFUSE_PUBLIC_KEY}:{config.LANGFUSE_SECRET_KEY}".encode()).decode()
    use(TracerProvider(resource=Resource({"service.name": "front-desk"})))
    assert _provider
    _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
        endpoint=f"{config.LANGFUSE_HOST}/api/public/otel/v1/traces",
        headers={"Authorization": f"Basic {login}"})))


def use(provider: TracerProvider | None) -> None:
    global _provider
    _provider = provider


def stop() -> None:
    if _provider:
        _provider.shutdown()


def run_options() -> dict[str, Any]:
    """Extra settings for each AI call. Customer text is left out unless you turn it on."""
    if not _provider:
        return {}
    return {"capabilities": [Instrumentation(settings=InstrumentationSettings(
        tracer_provider=_provider, include_content=config.LANGFUSE_SEND_TEXT))]}


@contextmanager
def reply_trace(business_id: int, conversation_id: str, channel: str) -> Iterator[Any]:
    """Groups the classifier and the agent under one trace, and one chat under one session."""
    if not _provider:
        yield lambda **_: None
        return
    with _provider.get_tracer("frontdesk").start_as_current_span("reply") as span:
        # The chat id is also the customer's key to the chat, so only send the start of it.
        span.set_attribute("langfuse.trace.name", "reply")
        span.set_attribute("langfuse.session.id", conversation_id[:10])
        span.set_attribute("langfuse.user.id", f"business-{business_id}")

        def note(label: str = "", outcome: str = "") -> None:
            span.set_attribute("langfuse.trace.tags", [t for t in (channel, label, outcome) if t])
            span.set_attribute("langfuse.trace.metadata.outcome", outcome)
        yield note
