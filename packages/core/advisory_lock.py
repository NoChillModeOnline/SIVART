"""A Postgres session-level advisory lock held for as long as its connection stays open."""

from collections.abc import Awaitable, Callable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

Release = Callable[[], Awaitable[None]]

_TRY = text("SELECT pg_try_advisory_lock(hashtext(:name))")
_UNLOCK = text("SELECT pg_advisory_unlock(hashtext(:name))")


async def acquire_advisory_lock(engine: AsyncEngine, name: str) -> Release | None:
    """Take the lock called `name` without waiting. None means another session already holds it.

    The lock lives as long as the connection, so one is kept open until `release` runs. Locks are
    per database, so a throwaway test database never collides with the development one.
    """
    connection = await engine.connect()
    try:
        taken = (await connection.execute(_TRY, {"name": name})).scalar_one()
        await connection.commit()  # end the transaction; the session-level lock stays
    except BaseException:
        await connection.close()
        raise
    if not taken:
        await connection.close()
        return None

    async def release() -> None:
        try:
            await connection.execute(_UNLOCK, {"name": name})
            await connection.commit()
        finally:
            await connection.close()

    return release
