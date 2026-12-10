"""Alembic environment (async). URL: `sqlalchemy.url` if set (tests), else DATABASE_URL."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from packages.calendar.db import (
    calendar_connections_table,
    calendar_month_events_table,
    calendar_month_fetches_table,
    calendar_sources_table,
)
from packages.core.db import metadata
from packages.core.settings import get_settings
from packages.orchestrator.db import (
    receipts_table,
    signals_table,
    work_order_events_table,
    work_order_steps_table,
    work_orders_table,
)
from packages.policy.db import approvals_table, audit_log_table
from packages.runs.db import artifacts_table, run_events_table, run_proposals_table, runs_table
from packages.tools.fake_tasks import fake_tasks_table
from packages.tools.notes import notes_table
from packages.verification.db import verification_results_table

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Importing the table modules is what registers them on the shared metadata.
REGISTERED_TABLES = (
    approvals_table,
    audit_log_table,
    notes_table,
    runs_table,
    run_events_table,
    artifacts_table,
    run_proposals_table,
    signals_table,
    work_orders_table,
    work_order_steps_table,
    work_order_events_table,
    receipts_table,
    verification_results_table,
    fake_tasks_table,
    calendar_connections_table,
    calendar_sources_table,
    calendar_month_events_table,
    calendar_month_fetches_table,
)
target_metadata = metadata


def database_url() -> str:
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    secret = get_settings().migration_url  # owner role; the app role cannot run DDL
    if secret is None:
        raise RuntimeError("no database URL is set; run `make setup` first")
    return secret.get_secret_value()


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    section = {
        **config.get_section(config.config_ini_section, {}),
        "sqlalchemy.url": database_url(),
    }
    connectable = async_engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
