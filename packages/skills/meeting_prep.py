"""Meeting-prep brief: deterministic, local store only, no model (ADR 0006).

Reads the calendar tables and nothing else. It never reproduces provider text: no subject, location,
organizer, attendee name, calendar name, provider event id or link appears in the report or logs.
A line is identified by the account and calendar IDs, a digest of the provider event ID, and the
event time. The owner can find the source by account and time on the Calendar page.
"""

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.integrations.outlook.models import AccountStatus, CalendarEvent
from packages.integrations.outlook.store import CalendarStore
from packages.skills.manifest import SkillManifest
from packages.skills.registry import SkillContext, SkillRegistry
from packages.tools.registry import RiskTier

MAX_RANGE = timedelta(days=31)
MAX_FILTER_IDS = 50
MAX_EVENTS = 200
NO_AGENDA = "no agenda text is available at this permission level"
NO_SOURCE = "no source: this needs event text, which is not read"

_Id = Annotated[str, Field(max_length=36)]


def _utc_text(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_aware(value: str) -> datetime:
    moment = datetime.fromisoformat(value)  # raises ValueError, which pydantic reports
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("a date range needs a time zone")
    return moment.astimezone(UTC)


class MeetingPrepInput(BaseModel):
    """Everything is text so a stored run input stays JSON-safe; validators normalise it."""

    model_config = ConfigDict(extra="forbid")

    start: str = Field(max_length=40)  # ISO 8601 with an offset; stored as UTC
    end: str = Field(max_length=40)
    account_ids: list[_Id] = Field(default_factory=list, max_length=MAX_FILTER_IDS)
    calendar_ids: list[_Id] = Field(default_factory=list, max_length=MAX_FILTER_IDS)

    @field_validator("start", "end")
    @classmethod
    def _aware(cls, value: str) -> str:
        return _utc_text(_parse_aware(value))

    @field_validator("account_ids", "calendar_ids")
    @classmethod
    def _uuids(cls, values: list[str]) -> list[str]:
        return [str(UUID(v)) for v in values]

    @model_validator(mode="after")
    def _ordered_and_bounded(self) -> "MeetingPrepInput":
        span = _parse_aware(self.end) - _parse_aware(self.start)
        if span <= timedelta(0) or span > MAX_RANGE:
            raise ValueError("the range must be positive and at most 31 days")
        return self


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PrepAccount(_Frozen):
    id: str
    label: str  # typed by the owner
    demo: bool
    status: str
    last_synced: str | None  # UTC time of the newest sync that ended ok; None means never


class PrepEvent(_Frozen):
    account_id: str
    calendar_id: str
    event_ref: str  # first 16 hex digits of sha256(account id, calendar id, provider event id)
    all_day: bool
    starts: str  # UTC instant, or the first date of an all-day event
    ends: str
    attendee_count: int | None


class PrepSection(_Frozen):
    title: str
    sources: list[str]  # event_refs the section draws on; empty means it has no source
    note: str


class MeetingPrepReport(_Frozen):
    start: str
    end: str
    accounts: list[PrepAccount]
    skipped_accounts: int  # asked for or stored, but disconnected
    events: list[PrepEvent]
    truncated: bool
    sections: list[PrepSection]


manifest = SkillManifest(
    id="meeting-prep",
    version="1.0.0",
    description=(
        "Deterministic brief of stored calendar events in a date range. Reads only local tables; "
        "no model, no event text."
    ),
    input_model=MeetingPrepInput,
    output_model=MeetingPrepReport,
    risk_tier=RiskTier.READ,
    approval_required=False,
    timeout_seconds=60,
    uses_model=False,
)


def event_ref(event: CalendarEvent) -> str:
    """Stable per event key (account, calendar, provider id); never the provider's own id."""
    key = f"{event.account_id}:{event.calendar_id}:{event.provider_event_id}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def _prep_event(event: CalendarEvent, *, demo: bool) -> PrepEvent:
    if event.all_day and event.start_date is not None and event.end_date is not None:
        starts, ends = event.start_date.isoformat(), event.end_date.isoformat()
    elif event.starts_at is not None and event.ends_at is not None:
        starts, ends = _utc_text(event.starts_at), _utc_text(event.ends_at)
    else:  # the model rules this out
        raise ValueError("an event has no start")
    return PrepEvent(
        account_id=str(event.account_id),
        calendar_id=str(event.calendar_id),
        event_ref=event_ref(event),
        all_day=event.all_day,
        starts=starts,
        ends=ends,
        attendee_count=len(event.attendees) if demo else None,
    )


def _sections(events: list[PrepEvent]) -> list[PrepSection]:
    refs = [e.event_ref for e in events]
    count = len(events)
    participants = [e for e in events if e.attendee_count is not None]
    people = sum(e.attendee_count or 0 for e in participants)
    return [
        PrepSection(
            title="Purpose",
            sources=refs,
            note=f"{count} event(s) in range; subjects are not read."
            if count
            else "no events in range.",
        ),
        PrepSection(
            title="Participants",
            sources=[event.event_ref for event in participants],
            note=f"{people} attendee(s) counted across demo events."
            if participants
            else "no source: attendee counts are unavailable.",
        ),
        PrepSection(title="Agenda", sources=[], note=NO_AGENDA),
        PrepSection(title="Commitments", sources=[], note=NO_SOURCE),
        PrepSection(title="Open questions", sources=[], note=NO_SOURCE),
        PrepSection(title="Follow-up", sources=[], note=NO_SOURCE),
    ]


async def run_meeting_prep(args: MeetingPrepInput, store: CalendarStore) -> MeetingPrepReport:
    start, end = _parse_aware(args.start), _parse_aware(args.end)
    stored = await store.list_accounts()
    wanted = set(args.account_ids)
    chosen = [a for a in stored if not wanted or str(a.id) in wanted]
    live = [a for a in chosen if a.status is not AccountStatus.DISCONNECTED]
    accounts: list[PrepAccount] = []
    enabled: set[UUID] = set()
    for account in live:
        last_ok = await store.last_ok_sync(account.id)
        accounts.append(
            PrepAccount(
                id=str(account.id),
                label=account.label,
                demo=account.provider == "fake",
                status=account.status.value,
                last_synced=None if last_ok is None else _utc_text(last_ok.finished_at),
            )
        )
        enabled |= {c.id for c in await store.list_calendars(account.id) if c.enabled}
    only = {UUID(c) for c in args.calendar_ids}
    allowed = enabled & only if only else enabled
    found = await store.list_events(
        account_ids=[a.id for a in live], start=start, end=end, include_removed=False
    )
    demo_ids = {account.id for account in live if account.provider == "fake"}
    events = [
        _prep_event(e, demo=e.account_id in demo_ids)
        for e in found
        if e.calendar_id in allowed and not e.removed
    ]
    truncated = len(events) > MAX_EVENTS
    events = events[:MAX_EVENTS]
    return MeetingPrepReport(
        start=_utc_text(start),
        end=_utc_text(end),
        accounts=accounts,
        skipped_accounts=len(chosen) - len(live),
        events=events,
        truncated=truncated,
        sections=_sections(events),
    )


def _code(text: str) -> str:
    """Owner-typed labels go in a code span so they cannot add markup."""
    return "`" + text.replace("`", "'").replace("\r", " ").replace("\n", " ") + "`"


def render_markdown(report: MeetingPrepReport) -> str:
    labels = {a.id: a for a in report.accounts}
    lines = [
        "# Meeting prep",
        "",
        f"Range: {report.start} to {report.end} (UTC). "
        "Built from the local store. No model was used.",
        "",
        "## Accounts",
    ]
    for account in report.accounts:
        synced = f"synced {account.last_synced}" if account.last_synced else "never synced"
        demo = ", demo data" if account.demo else ""
        lines.append(f"- {_code(account.label)} ({account.status}{demo}; {synced})")
    if not report.accounts:
        lines.append("- none connected")
    if report.skipped_accounts:
        lines.append(f"- {report.skipped_accounts} disconnected account(s) left out")
    lines += ["", "## Events"]
    for event in report.events:
        account = labels.get(event.account_id)
        who = _code(account.label) if account else "unknown account"
        lines.append(
            f"- {event.starts} to {event.ends} | account {who} | calendar `{event.calendar_id}` "
            f"| ref `{event.event_ref}`"
        )
    if not report.events:
        lines.append("- no events in this range")
    if report.truncated:
        lines.append(f"- only the first {MAX_EVENTS} events are listed")
    for section in report.sections:
        lines += ["", f"## {section.title}"]
        if section.sources:
            lines.append(f"Sources: {', '.join(f'`{s}`' for s in section.sources)}")
        lines.append(section.note)
    return "\n".join(lines) + "\n"


def register(registry: SkillRegistry, store: CalendarStore) -> None:
    async def handle(args: BaseModel, ctx: SkillContext) -> BaseModel:
        if not isinstance(args, MeetingPrepInput):
            raise TypeError("meeting-prep received the wrong input model")
        return await run_meeting_prep(args, store)

    def render(output: BaseModel) -> str:
        if not isinstance(output, MeetingPrepReport):
            raise TypeError("meeting-prep rendered the wrong output model")
        return render_markdown(output)

    registry.register(manifest, handle, render)
