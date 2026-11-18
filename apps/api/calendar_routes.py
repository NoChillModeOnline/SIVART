"""Owner routes for the read-only calendar: accounts, calendars, events and sync (Phase 2, slice 7).

Every route is owner-only through `OwnerAccess`: reads and the small writes draw from the run
budget, and a sync from the owner budget, the same one `POST /actions` uses for the same effect.
A sync is requested through `ActionGate` and `Executor` (`request_sync`), never run directly.

Event and calendar text reaches a response in exactly two places: the owner-only GETs for events
and calendars, built by `_event_view` and `_calendar_view`, the only callers of `reveal()`.
It never reaches a log, an audit row, an error body, any other response, a sync report, a tool
argument or an approval card. Failures here are reason codes, never messages or exception text.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from apps.api.auth import Budget, OwnerAccess
from apps.api.google_calendar import GoogleRuntime
from apps.api.integrations import OutlookRuntime
from apps.api.responses import respond
from packages.core.clock import utc_now
from packages.integrations.outlook.models import (
    MAX_LABEL_LENGTH,
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    CalendarInfo,
    SyncResult,
)
from packages.integrations.outlook.store import CalendarStore
from packages.integrations.outlook.sync import SyncReport, request_sync
from packages.integrations.outlook.untrusted import UntrustedText
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate

MAX_EVENTS = 500  # events in one response; a longer list says `truncated`
MAX_WINDOW = timedelta(days=45)  # the longest span of events one request may ask for
MAX_TEXT = 500  # characters of a subject, location or calendar name shown to the owner
MAX_KEY_LENGTH = 128
DEMO_NAMESPACE = UUID("3b1f6c0a-8d2e-4f1b-9c57-2a6e0d9b4c11")  # demo account ids come from the key

# What a sync that never ran says, and how it is answered. Anything else that was refused is the
# policy gate's own reason code and is a 403.
_REFUSALS: dict[str, tuple[int, str]] = {
    "AccountNotSyncableError": (409, "account_not_syncable"),
    "ProviderUnavailableError": (503, "provider_unavailable"),
    "SyncKeyConflictError": (409, "idempotency_key_conflict"),
}
NO_STORE = {"Cache-Control": "no-store"}


# --- request and response models ------------------------------------------------------------------


def _key(value: str) -> str:
    key = value.strip()
    if not key or len(key) > MAX_KEY_LENGTH or not key.isprintable():
        raise ValueError("an idempotency key is 1 to 128 printable characters")
    return key


class SyncBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str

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


class SyncSummary(BaseModel):
    """How a sync ended, in numbers and a code. No text, no counts of anything private."""

    outcome: str
    fetched: int
    started_at: datetime
    finished_at: datetime
    retry_after_seconds: int | None


class AccountView(BaseModel):
    id: UUID
    provider: Literal["outlook", "fake", "icloud", "google"]
    label: str
    tenant_kind: str
    status: AccountStatus
    demo: bool
    last_sync: SyncSummary | None
    last_ok_sync: SyncSummary | None


class AccountsResponse(BaseModel):
    accounts: list[AccountView]
    # Whether POST /demo-accounts is switched on, so the GUI shows its demo button from a fact and
    # never from the 403 a refused request would give.
    demo_accounts_enabled: bool


class RemovedResponse(BaseModel):
    account_id: UUID
    status: Literal["removed"]


class CalendarView(BaseModel):
    id: UUID
    name: str
    enabled: bool
    demo: bool


class CalendarsResponse(BaseModel):
    synced: bool
    calendars: list[CalendarView]


class EnabledResponse(BaseModel):
    id: UUID
    enabled: bool


class EventView(BaseModel):
    account_id: UUID
    calendar_id: UUID
    provider_event_id: str
    series_id: str | None
    subject: str
    location: str | None
    all_day: bool
    starts_at: datetime | None
    ends_at: datetime | None
    start_date: str | None
    end_date: str | None
    time_zone: str | None
    source_link: str | None
    demo: bool


class EventsResponse(BaseModel):
    events: list[EventView]
    truncated: bool


# --- the only places event and calendar text is read ----------------------------------------------


def _text(value: UntrustedText) -> str:
    return value.reveal()[:MAX_TEXT]


def _event_view(event: CalendarEvent, *, demo: bool) -> EventView:
    """The owner's view of an event. Organizer, attendees and anything else are left out."""
    return EventView(
        account_id=event.account_id,
        calendar_id=event.calendar_id,
        provider_event_id=event.provider_event_id,
        series_id=event.series_id,
        subject=_text(event.subject),
        location=None if event.location is None else _text(event.location),
        all_day=event.all_day,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        start_date=None if event.start_date is None else event.start_date.isoformat(),
        end_date=None if event.end_date is None else event.end_date.isoformat(),
        time_zone=event.time_zone,
        source_link=event.source_link,
        demo=demo,
    )


def _calendar_view(calendar: CalendarInfo, *, demo: bool) -> CalendarView:
    return CalendarView(
        id=calendar.id, name=_text(calendar.name), enabled=calendar.enabled, demo=demo
    )


# --- helpers --------------------------------------------------------------------------------------


def _summary(result: SyncResult | None) -> SyncSummary | None:
    if result is None:
        return None
    return SyncSummary(
        outcome=result.outcome.value,
        fetched=result.fetched,
        started_at=result.started_at,
        finished_at=result.finished_at,
        retry_after_seconds=result.retry_after_seconds,
    )


def _is_demo(account: CalendarAccount) -> bool:
    return account.provider == "fake"  # the provider decides, never the label


async def _stored[T](call: Awaitable[T]) -> T:
    """Await a store call; a store that cannot answer is a 503 code, never its message."""
    try:
        return await call
    except Exception:
        raise HTTPException(503, "store_unavailable") from None


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.utcoffset() != timedelta(0):
        raise HTTPException(422, "invalid_window")
    return moment.astimezone(UTC)


def _sync_answer(report: SyncReport) -> JSONResponse:
    if report.outcome == "refused":
        status, code = _REFUSALS.get(report.reason or "", (403, report.reason or "refused"))
        raise HTTPException(status, code)
    if report.outcome == "inconclusive":
        raise HTTPException(503, "sync_inconclusive")
    headers: dict[str, str] = {}
    if report.outcome == "rate_limited" and report.retry_after_seconds is not None:
        headers["Retry-After"] = str(report.retry_after_seconds)
    return JSONResponse(report.model_dump(mode="json"), headers=headers)


# --- the router -----------------------------------------------------------------------------------


def build_calendar_router(
    *,
    access: OwnerAccess,
    store: CalendarStore,
    runtime: OutlookRuntime,
    google: GoogleRuntime | None = None,
    gate: ActionGate,
    executor: Executor,
    owner_id: str,
    clock: Callable[[], datetime] = utc_now,
    demo_enabled: bool = False,
) -> APIRouter:
    """Two guarded children under one prefix: reads and small writes (run budget), and sync (owner
    budget). A route carries exactly one guard, which is what the route sweep requires."""
    router = APIRouter(prefix="/integrations/calendar", tags=["calendar"])
    run = APIRouter(dependencies=[Depends(access.guard(Budget.RUN))])
    owner = APIRouter(dependencies=[Depends(access.guard(Budget.OWNER))])
    syncing: set[UUID] = set()  # accounts with a sync in progress (this process)

    async def live_account(account_id: UUID) -> CalendarAccount:
        account = await _stored(store.get_account(account_id))
        if account is None or account.status is AccountStatus.DISCONNECTED:
            raise HTTPException(404, "unknown_account")
        return account

    async def account_view(account: CalendarAccount) -> AccountView:
        last = await _stored(store.last_sync(account.id))
        last_ok = await _stored(store.last_ok_sync(account.id))
        return AccountView(
            id=account.id,
            provider=account.provider,
            label=account.label,
            tenant_kind=account.tenant_kind,
            status=account.status,
            demo=_is_demo(account),
            last_sync=_summary(last),
            last_ok_sync=_summary(last_ok),
        )

    @run.get("/accounts", response_model=AccountsResponse)
    async def list_accounts() -> AccountsResponse:
        accounts = await _stored(store.list_accounts())
        shown = [a for a in accounts if a.status is not AccountStatus.DISCONNECTED]
        return AccountsResponse(
            accounts=[await account_view(a) for a in shown],
            demo_accounts_enabled=demo_enabled,
        )

    @run.delete("/accounts/{account_id}", response_model=RemovedResponse)
    async def remove_account(account_id: UUID) -> RemovedResponse:
        account = await _stored(store.get_account(account_id))
        if account is None:
            raise HTTPException(404, "unknown_account")
        done = RemovedResponse(account_id=account_id, status="removed")
        if account.status is AccountStatus.DISCONNECTED:
            return done  # repeating a removal is safe
        if account.provider in {"fake", "icloud"}:
            await _stored(store.disconnect_account(account_id, at=clock()))
            return done
        if account.provider == "google":
            if google is None or google.sign_in is None:
                raise HTTPException(503, "google_sign_in_unavailable")
            try:
                await google.sign_in.disconnect(account_id)
            except Exception:
                raise HTTPException(503, "sign_out_failed") from None
            return done
        sign_in = runtime.sign_in
        if sign_in is None:  # the tokens could not be reached, so none may be left behind
            raise HTTPException(503, "outlook_not_configured")
        try:
            await sign_in.sign_out(account_id)  # tokens first, then the account
        except RuntimeError:
            raise HTTPException(503, "sign_out_failed") from None
        except Exception:
            raise HTTPException(503, "store_unavailable") from None
        return done

    @run.get("/accounts/{account_id}/calendars", response_model=CalendarsResponse)
    async def list_calendars(account_id: UUID) -> JSONResponse:
        account = await live_account(account_id)
        calendars = await _stored(store.list_calendars(account_id))
        synced = await _stored(store.last_sync(account_id)) is not None
        body = CalendarsResponse(
            synced=synced,
            calendars=[_calendar_view(c, demo=_is_demo(account)) for c in calendars],
        )
        return JSONResponse(body.model_dump(mode="json"), headers=NO_STORE)

    @run.patch("/accounts/{account_id}/calendars/{calendar_id}", response_model=EnabledResponse)
    async def switch_calendar(
        account_id: UUID, calendar_id: UUID, body: EnabledBody
    ) -> EnabledResponse:
        await live_account(account_id)
        calendars = await _stored(store.list_calendars(account_id))
        known = {c.id for c in calendars}
        if calendar_id not in known:  # missing or not theirs: one answer
            raise HTTPException(404, "unknown_calendar")
        await _stored(store.set_calendar_enabled(calendar_id, enabled=body.enabled, at=clock()))
        return EnabledResponse(id=calendar_id, enabled=body.enabled)

    @run.get("/events", response_model=EventsResponse)
    async def list_events(
        start: datetime,
        end: datetime,
        account_id: Annotated[list[UUID] | None, Query()] = None,
    ) -> JSONResponse:
        start, end = _utc(start), _utc(end)
        if end <= start or end - start > MAX_WINDOW:
            raise HTTPException(422, "invalid_window")
        accounts = await _stored(store.list_accounts())
        live = {a.id: a for a in accounts if a.status is not AccountStatus.DISCONNECTED}
        if account_id:
            if any(wanted not in live for wanted in account_id):
                raise HTTPException(404, "unknown_account")
            ids = list(dict.fromkeys(account_id))
        else:
            ids = list(live)
        enabled: set[UUID] = set()
        for wanted in ids:  # a disabled calendar's events are hidden, never deleted
            enabled.update(c.id for c in await _stored(store.list_calendars(wanted)) if c.enabled)
        found = await _stored(store.list_events(account_ids=ids, start=start, end=end))
        shown = [e for e in found if e.calendar_id in enabled and not e.removed]
        body = EventsResponse(
            events=[_event_view(e, demo=_is_demo(live[e.account_id])) for e in shown[:MAX_EVENTS]],
            truncated=len(shown) > MAX_EVENTS,
        )
        return JSONResponse(body.model_dump(mode="json"), headers=NO_STORE)

    @run.post("/demo-accounts", response_model=AccountView)
    async def create_demo_account(body: DemoBody) -> JSONResponse:
        if not demo_enabled:
            raise HTTPException(403, "demo_accounts_disabled")
        account_id = uuid5(DEMO_NAMESPACE, body.idempotency_key)
        existing = await _stored(store.get_account(account_id))
        if existing is not None:
            return respond(200, await account_view(existing))
        account = CalendarAccount(
            id=account_id,
            provider="fake",
            label=body.label,
            tenant_kind="unknown",
            status=AccountStatus.CONNECTED,
        )
        try:
            await store.add_account(account, msal_account_id=None, at=clock())
        except Exception:
            raced = await _stored(store.get_account(account_id))  # another request made it first
            if raced is None:
                raise HTTPException(503, "store_unavailable") from None
            return respond(200, await account_view(raced))
        return respond(201, await account_view(account))

    @owner.post("/accounts/{account_id}/sync", response_model=SyncReport)
    async def sync_account(account_id: UUID, body: SyncBody) -> JSONResponse:
        await live_account(account_id)
        if account_id in syncing:  # a double click, even with a fresh key: nothing runs
            raise HTTPException(409, "sync_in_progress")
        syncing.add(account_id)
        try:
            report = await request_sync(
                gate=gate,
                executor=executor,
                owner_id=owner_id,
                account_id=account_id,
                idempotency_key=body.idempotency_key,
            )
        except Exception:
            raise HTTPException(503, "sync_inconclusive") from None
        finally:
            syncing.discard(account_id)
        return _sync_answer(report)

    router.include_router(run)
    router.include_router(owner)
    return router
