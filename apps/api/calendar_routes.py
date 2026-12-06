"""Owner routes for the unified calendar (ADR 0007): providers, connections, calendars and months.

Every route is owner-only through `OwnerAccess`. Viewing a month (`GET /calendar/months/{month}`)
draws from the run budget and may fetch stale months through `ActionGate` and `Executor`; an
explicit refresh draws from the owner budget, like `POST /actions`. Fetches never run directly.

Event and calendar text reaches a response only through `_event_view` and `_source_view`, the only
callers of `reveal()`, and only in the owner-only GETs for a month and a connection's calendars.
Organizer and attendees are never returned. Failures are reason codes, never messages.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from apps.api.auth import Budget, OwnerAccess
from apps.api.calendar_runtime import CalendarRuntime, CredentialError, ProviderState
from apps.api.responses import respond
from packages.calendar.auth.signins import SignInAttempt, SignInRequest, SignInStart
from packages.calendar.models import (
    MAX_LABEL_LENGTH,
    NEEDS_SIGN_IN,
    AccountKind,
    CalendarEvent,
    CalendarSource,
    Connection,
    ConnectionStatus,
    MonthFetch,
    Provider,
    month_key,
    parse_month,
)
from packages.calendar.service import ConnectionMonth, LoadState, MonthService
from packages.calendar.store import CalendarStore, DuplicateConnectionError
from packages.core.clock import utc_now

MAX_EVENTS = 2000  # events per connection in one month response; more says `truncated`
MAX_TEXT = 500  # characters of a title, location or calendar name shown
MAX_KEY_LENGTH = 64
DEMO_NAMESPACE = UUID("3b1f6c0a-8d2e-4f1b-9c57-2a6e0d9b4c11")
NO_STORE = {"Cache-Control": "no-store"}
MAX_CREDENTIAL_BODY = 2048  # bytes; a client id and secret are far smaller


def _key(value: str) -> str:
    key = value.strip()
    if not key or len(key) > MAX_KEY_LENGTH or not key.isprintable() or ":" in key:
        raise ValueError("an idempotency key is 1 to 64 printable characters without ':'")
    return key


# --- request and response models ------------------------------------------------------------------


class RefreshBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str
    connection_ids: list[UUID] = Field(default_factory=lambda: list[UUID](), max_length=50)

    @field_validator("idempotency_key")
    @classmethod
    def _usable(cls, value: str) -> str:
        return _key(value)


class DemoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=MAX_LABEL_LENGTH)
    idempotency_key: str

    @field_validator("label")
    @classmethod
    def _printable(cls, value: str) -> str:
        label = value.strip()
        if not label or not label.isprintable():
            raise ValueError("a label is printable text")
        return label

    @field_validator("idempotency_key")
    @classmethod
    def _usable(cls, value: str) -> str:
        return _key(value)


class EnabledBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class ProviderView(BaseModel):
    configured: bool
    sign_in_available: bool
    listener: str
    tokens: Literal["encrypted", "encryption_unavailable", "memory_only"] | None
    steps: list[str]
    source: Literal["env", "saved"] | None  # where the sign-in app's id comes from; never its value
    credentials: Literal["encrypted", "encryption_unavailable", "memory_only"] | None
    redirect_uri: str | None


class AttemptView(BaseModel):
    attempt_id: UUID
    provider: Provider
    label: str
    status: str
    connection_id: UUID | None
    started_at: datetime


class ProvidersResponse(BaseModel):
    outlook: ProviderView
    google: ProviderView
    icloud_configured: bool
    demo_enabled: bool
    attempts: list[AttemptView]


class FetchView(BaseModel):
    month: str
    outcome: str
    finished_at: datetime
    retry_after_seconds: int | None


class ConnectionView(BaseModel):
    id: UUID
    provider: Provider
    label: str
    kind: AccountKind
    email: str | None
    status: ConnectionStatus
    needs_sign_in: bool
    demo: bool
    last_fetch: FetchView | None
    last_ok_fetch: FetchView | None


class ConnectionsResponse(BaseModel):
    connections: list[ConnectionView]


class SignInResponse(BaseModel):
    authorization_url: str
    attempt_id: UUID
    expires_in_seconds: int


class RemovedResponse(BaseModel):
    connection_id: UUID
    status: Literal["removed"]


class SourceView(BaseModel):
    id: UUID
    name: str
    is_default: bool
    enabled: bool


class SourcesResponse(BaseModel):
    loaded: bool  # false until a month was fetched once: calendars are listed by a fetch
    calendars: list[SourceView]


class EnabledResponse(BaseModel):
    id: UUID
    enabled: bool


class EventView(BaseModel):
    connection_id: UUID
    calendar_id: UUID
    provider_event_id: str
    series_id: str | None
    title: str
    location: str | None
    all_day: bool
    starts_at: datetime | None
    ends_at: datetime | None
    start_date: str | None
    end_date: str | None
    time_zone: str | None
    web_link: str | None
    meeting_link: str | None


class ConnectionMonthView(BaseModel):
    connection_id: UUID
    state: LoadState
    outcome: str | None  # the fetch's outcome code when one ran
    retry_after_seconds: int | None
    loaded_at: datetime | None  # when this month last loaded fully
    truncated: bool = False  # this connection had more than MAX_EVENTS events


class RefreshResponse(BaseModel):
    """Outcome codes only: the view reads the month back with GET, the one place for its text."""

    month: str
    connections: list[ConnectionMonthView]


class MonthResponse(RefreshResponse):
    events: list[EventView]
    truncated: bool


# --- the only places event and calendar text is read ----------------------------------------------


def _event_view(event: CalendarEvent) -> EventView:
    return EventView(
        connection_id=event.connection_id,
        calendar_id=event.calendar_id,
        provider_event_id=event.provider_event_id,
        series_id=event.series_id,
        title=event.title.reveal()[:MAX_TEXT],
        location=None if event.location is None else event.location.reveal()[:MAX_TEXT],
        all_day=event.all_day,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        start_date=None if event.start_date is None else event.start_date.isoformat(),
        end_date=None if event.end_date is None else event.end_date.isoformat(),
        time_zone=event.time_zone,
        web_link=event.web_link,
        meeting_link=event.meeting_link,
    )


def _source_view(source: CalendarSource) -> SourceView:
    return SourceView(
        id=source.id,
        name=source.name.reveal()[:MAX_TEXT],
        is_default=source.is_default,
        enabled=source.enabled,
    )


# --- helpers --------------------------------------------------------------------------------------


def _provider_view(state: ProviderState) -> ProviderView:
    return ProviderView(
        configured=state.configured,
        sign_in_available=state.available,
        listener=state.listener.reason,
        tokens=None if state.tokens is None else state.tokens.reason,
        steps=list(state.steps),
        source=state.source,
        credentials=None if state.credentials is None else state.credentials.reason,
        redirect_uri=state.redirect_uri,
    )


def _attempt_view(attempt: SignInAttempt) -> AttemptView:
    return AttemptView(
        attempt_id=attempt.attempt_id,
        provider=attempt.provider,
        label=attempt.label,
        status=attempt.status,
        connection_id=attempt.connection_id,
        started_at=attempt.started_at,
    )


def _fetch_view(fetch: MonthFetch | None) -> FetchView | None:
    if fetch is None:
        return None
    return FetchView(
        month=fetch.month,
        outcome=fetch.outcome.value,
        finished_at=fetch.finished_at,
        retry_after_seconds=fetch.retry_after_seconds,
    )


def _month_view(loaded: ConnectionMonth, *, truncated: bool = False) -> ConnectionMonthView:
    report = loaded.report
    return ConnectionMonthView(
        connection_id=loaded.connection_id,
        state=loaded.state,
        outcome=None if report is None else report.outcome,
        retry_after_seconds=None if report is None else report.retry_after_seconds,
        loaded_at=None if loaded.last_ok is None else loaded.last_ok.finished_at,
        truncated=truncated,
    )


def _starts(event: EventView) -> tuple[datetime, str]:
    """The store's order (start instant, then id), kept when connections are merged."""
    if event.starts_at is not None:
        return event.starts_at, event.provider_event_id
    return datetime.fromisoformat(f"{event.start_date}T00:00:00+00:00"), event.provider_event_id


async def _stored[T](call: Awaitable[T]) -> T:
    """Await a store call; a store that cannot answer is a 503 code, never its message."""
    try:
        return await call
    except Exception:
        raise HTTPException(503, "store_unavailable") from None


def _month(value: str) -> str:
    try:
        return month_key(parse_month(value))
    except ValueError:
        raise HTTPException(422, "invalid_month") from None


def _sign_in_response(started: SignInStart) -> SignInResponse:
    return SignInResponse(
        authorization_url=started.authorization_url,
        attempt_id=started.attempt_id,
        expires_in_seconds=started.expires_in_seconds,
    )


# --- the router -----------------------------------------------------------------------------------


def build_calendar_router(
    *,
    access: OwnerAccess,
    store: CalendarStore,
    runtime: CalendarRuntime,
    months: MonthService,
    clock: Callable[[], datetime] = utc_now,
    demo_enabled: bool = False,
) -> APIRouter:
    """Two guarded children under one prefix: reads and small writes (run budget), and explicit
    refresh (owner budget). Each route carries exactly one guard, as the route sweep requires."""
    router = APIRouter(prefix="/calendar", tags=["calendar"])
    run = APIRouter(dependencies=[Depends(access.guard(Budget.RUN))])
    owner = APIRouter(dependencies=[Depends(access.guard(Budget.OWNER))])

    async def live(connection_id: UUID) -> Connection:
        connection = await _stored(store.get_connection(connection_id))
        if connection is None or connection.status is ConnectionStatus.DISCONNECTED:
            raise HTTPException(404, "unknown_connection")
        return connection

    async def connection_view(connection: Connection) -> ConnectionView:
        last = await _stored(store.last_fetch(connection.id))
        last_ok = await _stored(store.last_fetch(connection.id, ok_only=True))
        return ConnectionView(
            id=connection.id,
            provider=connection.provider,
            label=connection.label,
            kind=connection.kind,
            email=connection.email,
            status=connection.status,
            needs_sign_in=connection.status in NEEDS_SIGN_IN,
            demo=connection.is_demo,
            last_fetch=_fetch_view(last),
            last_ok_fetch=_fetch_view(last_ok),
        )

    async def start_sign_in(provider: Provider, request: SignInRequest) -> SignInResponse:
        sign_in = runtime.microsoft if provider == "outlook" else runtime.google
        state = runtime.state("outlook" if provider == "outlook" else "google")
        if sign_in is None or not state.configured:
            raise HTTPException(503, f"{provider}_not_configured")
        if not state.available:
            raise HTTPException(503, "sign_in_unavailable")
        try:
            return _sign_in_response(await sign_in.start(request))
        except Exception:
            raise HTTPException(503, "sign_in_start_failed") from None

    async def chosen(ids: list[UUID] | None) -> list[Connection]:
        connections = await _stored(store.list_connections())
        alive = {c.id: c for c in connections if c.status is not ConnectionStatus.DISCONNECTED}
        if not ids:
            return list(alive.values())
        if any(i not in alive for i in ids):
            raise HTTPException(404, "unknown_connection")
        return [alive[i] for i in dict.fromkeys(ids)]

    async def load(
        month: str, connections: list[Connection], refresh_key: str | None
    ) -> list[ConnectionMonth]:
        try:
            return (await months.load(connections, month, refresh_key=refresh_key)).connections
        except Exception:
            raise HTTPException(503, "store_unavailable") from None

    async def shown(loaded: ConnectionMonth) -> tuple[ConnectionMonthView, list[EventView]]:
        """One connection's part of the month, read in its own error boundary and capped on its
        own, so another connection's failure or volume never touches it."""
        try:
            sources = await store.list_sources(loaded.connection_id)
        except Exception:
            return _month_view(replace(loaded, state="failed")), []
        enabled = {s.id for s in sources if s.enabled}  # a calendar turned off stays hidden
        events = [e for e in loaded.events if e.calendar_id in enabled]
        view = _month_view(loaded, truncated=len(events) > MAX_EVENTS)
        return view, [_event_view(e) for e in events[:MAX_EVENTS]]

    async def month_response(month: str, connections: list[Connection]) -> JSONResponse:
        parts = [await shown(c) for c in await load(month, connections, None)]
        events = sorted((e for _, part in parts for e in part), key=_starts)
        body = MonthResponse(
            month=month,
            connections=[view for view, _ in parts],
            events=events,
            truncated=any(view.truncated for view, _ in parts),
        )
        return JSONResponse(body.model_dump(mode="json"), headers=NO_STORE)

    # --- providers and connections ---------------------------------------------------------

    @run.get("/providers", response_model=ProvidersResponse)
    async def providers() -> ProvidersResponse:
        return ProvidersResponse(
            outlook=_provider_view(runtime.state("outlook")),
            google=_provider_view(runtime.state("google")),
            icloud_configured=runtime.icloud is not None,
            demo_enabled=demo_enabled,
            attempts=[_attempt_view(a) for a in runtime.attempts.recent()],
        )

    async def credentials_body(request: Request) -> dict[str, object]:
        """The pasted ids as a small JSON object. Parsed by hand: FastAPI's own 422 would echo the
        submitted values back, and a secret must never leave in a response."""
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_CREDENTIAL_BODY:
            raise HTTPException(422, "invalid_credentials")
        raw = await request.body()
        if not raw or len(raw) > MAX_CREDENTIAL_BODY:
            raise HTTPException(422, "invalid_credentials")
        try:
            parsed: object = json.loads(raw)
        except ValueError:
            raise HTTPException(422, "invalid_credentials") from None
        if not isinstance(parsed, dict):
            raise HTTPException(422, "invalid_credentials")
        return {str(k): v for k, v in parsed.items()}  # type: ignore[misc]

    @run.put("/providers/{provider}/credentials", response_model=ProviderView)
    async def save_credentials(
        provider: Literal["outlook", "google"], request: Request
    ) -> ProviderView:
        """Save a sign-in app's id (and, for Google, secret) and turn the provider on now. The
        values are checked, kept encrypted where the platform allows, and never returned."""
        values = await credentials_body(request)
        try:
            await runtime.save_credentials(provider, values)
        except CredentialError as exc:
            raise HTTPException(exc.status, exc.code) from None
        return _provider_view(runtime.state(provider))

    @run.delete("/providers/{provider}/credentials", response_model=ProviderView)
    async def remove_credentials(provider: Literal["outlook", "google"]) -> ProviderView:
        try:
            await runtime.remove_credentials(provider)
        except CredentialError as exc:
            raise HTTPException(exc.status, exc.code) from None
        return _provider_view(runtime.state(provider))

    @run.get("/connections", response_model=ConnectionsResponse)
    async def list_connections() -> ConnectionsResponse:
        connections = await _stored(store.list_connections())
        shown = [c for c in connections if c.status is not ConnectionStatus.DISCONNECTED]
        return ConnectionsResponse(connections=[await connection_view(c) for c in shown])

    @run.post("/connections/outlook", response_model=SignInResponse)
    async def connect_outlook(body: SignInRequest) -> SignInResponse:
        return await start_sign_in("outlook", body)

    @run.post("/connections/google", response_model=SignInResponse)
    async def connect_google(body: SignInRequest) -> SignInResponse:
        return await start_sign_in("google", body)

    @run.post("/connections/{connection_id}/reconnect", response_model=SignInResponse)
    async def reconnect(connection_id: UUID) -> SignInResponse:
        """Sign in again with this connection's confirmed email as the hint. Picking the same
        account revives the connection; picking another adds a new one."""
        connection = await live(connection_id)
        if connection.provider not in {"outlook", "google"}:
            raise HTTPException(409, "reconnect_not_supported")
        kind = "school" if connection.kind == "school" else "work"
        request = SignInRequest(label=connection.label, kind=kind, login_hint=connection.email)
        return await start_sign_in(connection.provider, request)

    @run.delete("/connections/{connection_id}", response_model=RemovedResponse)
    async def disconnect(connection_id: UUID) -> RemovedResponse:
        connection = await _stored(store.get_connection(connection_id))
        if connection is None:
            raise HTTPException(404, "unknown_connection")
        done = RemovedResponse(connection_id=connection_id, status="removed")
        if connection.status is ConnectionStatus.DISCONNECTED:
            return done  # repeating a removal is safe
        if connection.provider in {"outlook", "google"}:
            sign_in = runtime.microsoft if connection.provider == "outlook" else runtime.google
            if sign_in is None:  # the tokens cannot be reached, so none may be left behind
                raise HTTPException(503, f"{connection.provider}_not_configured")
            try:
                await sign_in.disconnect(connection_id)  # tokens first, then the connection
            except Exception:
                raise HTTPException(503, "sign_out_failed") from None
            return done
        await _stored(store.disconnect(connection_id, at=clock()))
        return done

    @run.post("/demo-connections", response_model=ConnectionView)
    async def create_demo(body: DemoBody) -> JSONResponse:
        if not demo_enabled:
            raise HTTPException(403, "demo_disabled")
        connection_id = uuid5(DEMO_NAMESPACE, body.idempotency_key)
        existing = await _stored(store.get_connection(connection_id))
        if existing is not None:
            return respond(200, await connection_view(existing))
        now = clock()
        connection = Connection(
            id=connection_id,
            provider="demo",
            label=body.label,
            kind="unknown",
            status=ConnectionStatus.CONNECTED,
            created_at=now,
            updated_at=now,
        )
        try:
            await store.add_connection(connection, subject=str(connection_id))
        except DuplicateConnectionError:
            raced = await _stored(store.get_connection(connection_id))
            if raced is None:
                raise HTTPException(503, "store_unavailable") from None
            return respond(200, await connection_view(raced))
        except Exception:
            raise HTTPException(503, "store_unavailable") from None
        return respond(201, await connection_view(connection))

    # --- calendars -----------------------------------------------------------------------

    @run.get("/connections/{connection_id}/calendars", response_model=SourcesResponse)
    async def list_calendars(connection_id: UUID) -> JSONResponse:
        await live(connection_id)
        sources = await _stored(store.list_sources(connection_id))
        loaded = await _stored(store.last_fetch(connection_id)) is not None
        body = SourcesResponse(loaded=loaded, calendars=[_source_view(s) for s in sources])
        return JSONResponse(body.model_dump(mode="json"), headers=NO_STORE)

    @run.patch(
        "/connections/{connection_id}/calendars/{calendar_id}", response_model=EnabledResponse
    )
    async def switch_calendar(
        connection_id: UUID, calendar_id: UUID, body: EnabledBody
    ) -> EnabledResponse:
        await live(connection_id)
        sources = await _stored(store.list_sources(connection_id))
        if calendar_id not in {s.id for s in sources}:  # missing or not theirs: one answer
            raise HTTPException(404, "unknown_calendar")
        await _stored(store.set_source_enabled(calendar_id, enabled=body.enabled, at=clock()))
        return EnabledResponse(id=calendar_id, enabled=body.enabled)

    # --- months --------------------------------------------------------------------------

    @run.get("/months/{month}", response_model=MonthResponse)
    async def view_month(
        month: str,
        connection_id: Annotated[list[UUID] | None, Query()] = None,
    ) -> JSONResponse:
        """One month across connections. Stale months are fetched (through the gate) first;
        a connection that cannot be fetched keeps its last good month and says why."""
        wanted = _month(month)
        return await month_response(wanted, await chosen(connection_id))

    @owner.post("/months/{month}/refresh", response_model=RefreshResponse)
    async def refresh_month(month: str, body: RefreshBody) -> JSONResponse:
        """Fetch now, even a fresh month. Answers with outcome codes; the view then GETs."""
        wanted = _month(month)
        loaded = await load(wanted, await chosen(body.connection_ids), body.idempotency_key)
        reply = RefreshResponse(month=wanted, connections=[_month_view(c) for c in loaded])
        return JSONResponse(reply.model_dump(mode="json"), headers=NO_STORE)

    router.include_router(run)
    router.include_router(owner)
    return router
