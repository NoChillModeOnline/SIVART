import structlog

from packages.core.settings import Settings, get_settings
from packages.observability.logging import configure_logging

log = structlog.get_logger(__name__)


def startup_report(settings: Settings) -> dict[str, str | bool]:
    """Non-secret summary of what is configured. Flags only, never values."""
    return {
        "app": settings.app_name,
        "env": settings.app_env,
        "database_configured": settings.database_url is not None,
        "redis_configured": settings.redis_url is not None,
        "telemetry_enabled": settings.otel_enabled,
    }


def main(settings: Settings | None = None) -> int:
    """Harmless startup check: validates settings, logs the report, exits. No job loop yet."""
    settings = settings or get_settings()
    configure_logging()
    log.info("worker.startup_check_ok", **startup_report(settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
