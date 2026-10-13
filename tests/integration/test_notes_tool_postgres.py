"""notes.create against Postgres, as the least-privilege role, and through the real app."""

from collections.abc import AsyncIterator
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from apps.api.main import create_app
from packages.core.settings import Settings
from packages.policy.db import APP_ROLE
from packages.tools.notes import IdempotencyConflictError, NoteCreateArgs, NotesCreateHandler

pytestmark = pytest.mark.integration

TOKEN = "owner-token-0123456789abcdef0123456789"  # pragma: allowlist secret
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
async def app_engine(migrated_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(
        migrated_database_url, connect_args={"server_settings": {"role": APP_ROLE}}
    )
    yield engine
    await engine.dispose()


async def count_notes(engine: AsyncEngine, key: str) -> int:
    async with engine.connect() as connection:
        result = await connection.execute(
            text("SELECT count(*) FROM notes WHERE idempotency_key = :key"), {"key": key}
        )
        return int(result.scalar_one())


async def test_creates_a_note(app_engine: AsyncEngine) -> None:
    key = uuid4().hex

    output = await NotesCreateHandler(app_engine)(NoteCreateArgs(title="t", body="b"), key)

    assert output["created"] is True
    assert await count_notes(app_engine, key) == 1


async def test_repeating_a_call_returns_the_same_note_without_a_duplicate(
    app_engine: AsyncEngine,
) -> None:
    handler, key = NotesCreateHandler(app_engine), uuid4().hex
    first = await handler(NoteCreateArgs(title="t"), key)

    second = await handler(NoteCreateArgs(title="t"), key)

    assert second == {"note_id": first["note_id"], "created": False}
    assert await count_notes(app_engine, key) == 1


async def test_reusing_a_key_for_different_content_is_refused(app_engine: AsyncEngine) -> None:
    handler, key = NotesCreateHandler(app_engine), uuid4().hex
    await handler(NoteCreateArgs(title="original"), key)

    with pytest.raises(IdempotencyConflictError):
        await handler(NoteCreateArgs(title="different"), key)


async def test_a_key_is_required(app_engine: AsyncEngine) -> None:
    with pytest.raises(ValueError, match="idempotency"):
        await NotesCreateHandler(app_engine)(NoteCreateArgs(title="t"), None)


async def test_owner_can_create_a_note_through_the_real_app(migrated_database_url: str) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=migrated_database_url,
        owner_api_token=TOKEN,
        owner_id="travis",
        encryption_master_key=Fernet.generate_key().decode(),
    )
    payload = {
        "tool": "notes.create",
        "arguments": {"title": "from the api", "body": "hello"},
        "idempotency_key": uuid4().hex,
    }
    app = create_app(settings, checks=[])

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            first = await client.post("/actions", headers=AUTH, json=payload)
            repeat = await client.post("/actions", headers=AUTH, json=payload)
            unknown = await client.post("/actions", headers=AUTH, json={"tool": "shell.run"})

    assert first.status_code == 200
    assert first.json()["output"]["created"] is True
    assert repeat.json()["output"] == {
        "note_id": first.json()["output"]["note_id"],
        "created": False,
    }
    assert unknown.status_code == 403
