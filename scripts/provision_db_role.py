"""Give the application's database role its login password from .env. Idempotent.

The role and its grants come from Alembic revision 0002; only the secret is handled here,
so no password ever lives in a migration. Run through `make migrate`, or:

    .venv/bin/python -m scripts.provision_db_role
"""

import asyncio
import re
import sys

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from packages.core.settings import Settings, get_settings
from packages.policy.db import APP_ROLE

_SAFE_PASSWORD = re.compile(r"[A-Za-z0-9_-]{16,128}")


class NotConfiguredError(RuntimeError):
    """The environment is not set up for a separate application role (yet)."""


def login_statement(password: str) -> str:
    """ALTER ROLE takes no bind parameters, so only a safe alphabet is ever embedded."""
    if not _SAFE_PASSWORD.fullmatch(password):
        raise ValueError(
            "app role password must be 16-128 characters of letters, digits, '-' or '_'"
        )
    return f"ALTER ROLE {APP_ROLE} LOGIN PASSWORD '{password}'"


def resolve(settings: Settings) -> tuple[str, str]:
    """Return (owner URL, app role password), or raise NotConfiguredError with the next step."""
    if settings.migration_database_url is None or settings.database_url is None:
        raise NotConfiguredError(
            "MIGRATION_DATABASE_URL is not set, so the app still connects as the owner role. "
            "Run: .venv/bin/python scripts/gen_dev_secrets.py --upgrade"
        )
    app_url = make_url(settings.database_url.get_secret_value())
    if app_url.username != APP_ROLE or not app_url.password:
        raise NotConfiguredError(f"DATABASE_URL must connect as the {APP_ROLE} role")
    return settings.migration_database_url.get_secret_value(), app_url.password


async def provision(owner_url: str, password: str) -> None:
    statement = text(login_statement(password))
    engine = create_async_engine(owner_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(statement)
    finally:
        await engine.dispose()


def main(settings: Settings | None = None, *, strict: bool = False) -> int:
    """Provision the role. Not being configured is a no-op, or an error with `--strict` (CI)."""
    try:
        owner_url, password = resolve(settings or get_settings())
    except NotConfiguredError as exc:
        print(f"App role provisioning skipped: {exc}")
        return 1 if strict else 0
    asyncio.run(provision(owner_url, password))
    print(f"Role {APP_ROLE} can log in with the password from DATABASE_URL.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(strict="--strict" in sys.argv[1:]))
