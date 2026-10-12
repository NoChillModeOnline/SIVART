import pytest
from opentelemetry.sdk.trace import TracerProvider

from apps.discord_bot.main import main as discord_main
from apps.worker.main import main as worker_main
from apps.worker.main import startup_report
from packages.core.settings import Settings
from packages.observability.tracing import build_tracer_provider


def make() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_discord_bot_refuses_to_start_without_token() -> None:
    assert discord_main(make()) == 2


def test_discord_bot_starts_placeholder_with_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "tok-123")

    assert discord_main(make()) == 0


def test_worker_startup_check_succeeds_without_infrastructure() -> None:
    assert worker_main(make()) == 0


def test_worker_report_has_flags_not_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:hunter2@localhost/db")

    report = startup_report(make())

    assert report["database_configured"] is True
    assert report["redis_configured"] is False
    assert "hunter2" not in repr(report)


def test_tracing_is_disabled_without_endpoint() -> None:
    assert build_tracer_provider(make()) is None


def test_tracing_builds_provider_when_endpoint_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")

    provider = build_tracer_provider(make())

    assert isinstance(provider, TracerProvider)
    provider.shutdown()
