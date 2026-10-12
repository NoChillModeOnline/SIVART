import structlog

from packages.core.settings import MissingSecretError, Settings, get_settings
from packages.observability.logging import configure_logging

log = structlog.get_logger(__name__)

EXIT_OK = 0
EXIT_MISSING_SECRET = 2


def main(settings: Settings | None = None) -> int:
    """Refuses to start without DISCORD_BOT_TOKEN. Never connects to Discord in this milestone."""
    settings = settings or get_settings()
    configure_logging()
    try:
        settings.require_secret("discord_bot_token")
    except MissingSecretError as exc:
        log.error("discord_bot.refused_to_start", reason=str(exc))
        return EXIT_MISSING_SECRET
    log.info("discord_bot.placeholder", detail="token present; gateway connection not built yet")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
