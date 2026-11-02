import asyncio
import contextlib
import signal
import sys

import structlog
from sqlalchemy.ext.asyncio import create_async_engine

from packages.core.clock import utc_now
from packages.core.settings import Settings, get_settings
from packages.observability.logging import configure_logging
from packages.runs.wiring import build_run_runtime
from packages.runs.worker import run_worker

log = structlog.get_logger(__name__)


def startup_report(settings: Settings) -> dict[str, str | bool]:
    """Non-secret summary of what is configured. Flags only, never values."""
    return {
        "app": settings.app_name,
        "env": settings.app_env,
        "database_configured": settings.database_url is not None,
        "redis_configured": settings.redis_url is not None,
        "telemetry_enabled": settings.otel_enabled,
        "repo_roots_configured": bool(settings.repo_root_paths),
    }


def main(settings: Settings | None = None) -> int:
    """Harmless startup check: validates settings, logs the report, exits."""
    settings = settings or get_settings()
    configure_logging()
    log.info("worker.startup_check_ok", **startup_report(settings))
    return 0


async def serve(settings: Settings) -> int:
    """Run queued skill runs until stopped. Needs DATABASE_URL (the least-privilege app role)."""
    if settings.database_url is None:
        log.error("worker.no_database")
        return 2
    engine = create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    runtime = build_run_runtime(settings, engine)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for name in ("SIGINT", "SIGTERM"):
        # Windows event loops cannot add signal handlers; Ctrl+C still raises KeyboardInterrupt.
        with contextlib.suppress(NotImplementedError, ValueError):
            loop.add_signal_handler(getattr(signal, name), stop.set)
    log.info("worker.serving", **startup_report(settings))
    try:
        ran = await run_worker(
            store=runtime.store, service=runtime.service, clock=utc_now, stop=stop
        )
    finally:
        await runtime.aclose()
        await engine.dispose()
    return 0 if ran else 3  # 3: another worker already holds the lock


if __name__ == "__main__":
    if "--serve" in sys.argv[1:]:
        configure_logging()
        raise SystemExit(asyncio.run(serve(get_settings())))
    raise SystemExit(main())
