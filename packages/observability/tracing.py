from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from packages.core.settings import Settings


def build_tracer_provider(settings: Settings) -> TracerProvider | None:
    """Return a configured provider, or None when OTEL_EXPORTER_OTLP_ENDPOINT is unset."""
    if not settings.otel_enabled:
        return None
    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": settings.app_name, "deployment.environment": settings.app_env}
        )
    )
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint))
    )
    return provider
