"""Typed records for the unified calendar (ADR 0007). All frozen; unknown fields are rejected.

A *connection* is one signed-in provider account (an Outlook mailbox, a Google account, the local
iCloud store or a demo). It is identified by its provider and the provider's stable account id
(`subject`), never by an email address, and connections are never merged. A *source* is one of a
connection's calendars. Events are fetched per calendar *month* and always carry their connection
and source ids, so the same provider event id under two connections is two events.

Text that came from a provider is `UntrustedText`; links are https only.
"""

import re
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.calendar.untrusted import UntrustedText

MAX_LABEL_LENGTH = 80
MAX_PROVIDER_ID_LENGTH = 512
MAX_LINK_LENGTH = 2048
MAX_EMAIL_LENGTH = 254
MIN_MONTH = date(2000, 1, 1)
MAX_MONTH = date(2100, 12, 1)
_EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")
_MONTH = re.compile(r"(\d{4})-(\d{2})")

Provider = Literal["outlook", "google", "icloud", "demo"]
AccountKind = Literal["work", "school", "personal", "unknown"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ConnectionStatus(StrEnum):
    CONNECTED = "connected"
    RECONNECT_REQUIRED = "reconnect_required"  # the sign-in expired or was revoked
    CONSENT_REQUIRED = "consent_required"  # the tenant or user has not granted the permission
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"  # the provider failed; it may come back on its own
    DISCONNECTED = "disconnected"


NEEDS_SIGN_IN = frozenset({ConnectionStatus.RECONNECT_REQUIRED, ConnectionStatus.CONSENT_REQUIRED})


class FetchOutcome(StrEnum):
    OK = "ok"
    RATE_LIMITED = "rate_limited"
    RECONNECT_REQUIRED = "reconnect_required"
    CONSENT_REQUIRED = "consent_required"
    UNAVAILABLE = "unavailable"


# --- small value checks ---------------------------------------------------------------------------


def normalize_email(value: str | None) -> str | None:
    """A lowercased address, or None if the value is not plausibly one. Display and hints only."""
    if not value:
        return None
    email = value.strip().lower()
    if len(email) > MAX_EMAIL_LENGTH or _EMAIL.fullmatch(email) is None:
        return None
    return email


def safe_link(link: str | None) -> str | None:
    """A provider link kept only when it is https and not oversized; anything else is dropped."""
    if link and link.startswith("https://") and len(link) <= MAX_LINK_LENGTH:
        return link
    return None


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.utcoffset() != timedelta(0):
        raise ValueError("timestamps must be timezone-aware and in UTC")
    return moment


# --- months ---------------------------------------------------------------------------------------


def parse_month(value: str) -> date:
    """`YYYY-MM` as the first day of that month; ValueError for anything else or out of range."""
    match = _MONTH.fullmatch(value.strip())
    if match is None:
        raise ValueError("a month is YYYY-MM")
    first = date(int(match[1]), int(match[2]), 1)
    if not MIN_MONTH <= first <= MAX_MONTH:
        raise ValueError("month out of range")
    return first


def month_key(first: date) -> str:
    return f"{first.year:04d}-{first.month:02d}"


def next_month(first: date) -> date:
    return date(first.year + (first.month == 12), first.month % 12 + 1, 1)


def month_window(first: date) -> tuple[datetime, datetime]:
    """The UTC instants a month fetch asks a provider for.

    A day wider on each side than the calendar month, so an event the owner sees in that month in
    any time zone (UTC-12 to UTC+14) is in the snapshot; the GUI places it by local time.
    """
    start = datetime.combine(first, time(0), tzinfo=UTC) - timedelta(days=1)
    end = datetime.combine(next_month(first), time(0), tzinfo=UTC) + timedelta(days=1)
    return start, end


# --- records --------------------------------------------------------------------------------------


class Connection(_Frozen):
    """One connected account. Tokens are never stored here."""

    id: UUID
    provider: Provider
    label: str = Field(min_length=1, max_length=MAX_LABEL_LENGTH)
    kind: AccountKind
    email: str | None = None  # confirmed by the provider at sign-in, if it said so
    status: ConnectionStatus
    created_at: datetime
    updated_at: datetime

    @field_validator("email")
    @classmethod
    def _normalized(cls, value: str | None) -> str | None:
        if value is not None and normalize_email(value) != value:
            raise ValueError("email must be a normalized address")
        return value

    @field_validator("created_at", "updated_at")
    @classmethod
    def _in_utc(cls, moment: datetime) -> datetime:
        return _utc(moment)

    @property
    def is_demo(self) -> bool:
        return self.provider == "demo"


class CalendarSource(_Frozen):
    """One of a connection's calendars, as the provider listed it."""

    id: UUID
    connection_id: UUID
    provider_calendar_id: str = Field(min_length=1, max_length=MAX_PROVIDER_ID_LENGTH)
    name: UntrustedText
    is_default: bool
    enabled: bool


class CalendarEvent(_Frozen):
    connection_id: UUID
    calendar_id: UUID
    provider_event_id: str = Field(min_length=1, max_length=MAX_PROVIDER_ID_LENGTH)
    series_id: str | None = Field(default=None, max_length=MAX_PROVIDER_ID_LENGTH)
    title: UntrustedText
    location: UntrustedText | None = None
    organizer: UntrustedText | None = None
    attendees: tuple[UntrustedText, ...] = ()
    all_day: bool = False
    starts_at: datetime | None = None  # UTC instant; None for an all-day event
    ends_at: datetime | None = None
    start_date: date | None = None  # all-day events only
    end_date: date | None = None  # exclusive
    time_zone: str | None = Field(default=None, max_length=MAX_PROVIDER_ID_LENGTH)
    web_link: str | None = None
    meeting_link: str | None = None  # an online meeting's join URL (Teams, Meet, Zoom)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _in_utc(cls, moment: datetime | None) -> datetime | None:
        return None if moment is None else _utc(moment)

    @field_validator("web_link", "meeting_link")
    @classmethod
    def _https(cls, link: str | None) -> str | None:
        if link is not None and safe_link(link) != link:
            raise ValueError("a link must be an https URL")
        return link

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.all_day:
            if self.start_date is None or self.end_date is None:
                raise ValueError("an all-day event needs start and end dates")
            if self.starts_at is not None or self.ends_at is not None:
                raise ValueError("an all-day event has dates, not times")
            if self.end_date <= self.start_date:
                raise ValueError("an all-day event must end after it starts")
        else:
            if self.starts_at is None or self.ends_at is None:
                raise ValueError("a timed event needs start and end times")
            if self.start_date is not None or self.end_date is not None:
                raise ValueError("a timed event has times, not dates")
            if self.ends_at < self.starts_at:
                raise ValueError("an event cannot end before it starts")
        return self

    @property
    def key(self) -> tuple[UUID, UUID, str]:
        """Identity of an event: never the provider id alone."""
        return (self.connection_id, self.calendar_id, self.provider_event_id)

    def overlaps(self, start: datetime, end: datetime) -> bool:
        """Whether the event touches [start, end). All-day events span their UTC dates."""
        if self.start_date is not None and self.end_date is not None:  # all-day
            first = datetime.combine(self.start_date, time(0), tzinfo=UTC)
            last = datetime.combine(self.end_date, time(0), tzinfo=UTC)
            return first < end and last > start
        if self.starts_at is None or self.ends_at is None:  # the shape check rules this out
            return False
        if self.starts_at == self.ends_at:
            return start <= self.starts_at < end
        return self.starts_at < end and self.ends_at > start


class MonthFetch(_Frozen):
    """How one month fetch for one connection ended. Codes and counts only, never text."""

    connection_id: UUID
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    outcome: FetchOutcome
    fetched: int = Field(ge=0)
    retry_after_seconds: int | None = Field(default=None, ge=0)
    started_at: datetime
    finished_at: datetime

    @field_validator("started_at", "finished_at")
    @classmethod
    def _in_utc(cls, moment: datetime) -> datetime:
        return _utc(moment)

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.finished_at < self.started_at:
            raise ValueError("a fetch cannot finish before it starts")
        if self.retry_after_seconds is not None and self.outcome is not FetchOutcome.RATE_LIMITED:
            raise ValueError("only a rate-limited fetch carries a wait time")
        return self


def status_after(outcome: FetchOutcome) -> ConnectionStatus:
    """The connection status a fetch outcome leaves behind."""
    return {
        FetchOutcome.OK: ConnectionStatus.CONNECTED,
        FetchOutcome.RATE_LIMITED: ConnectionStatus.RATE_LIMITED,
        FetchOutcome.RECONNECT_REQUIRED: ConnectionStatus.RECONNECT_REQUIRED,
        FetchOutcome.CONSENT_REQUIRED: ConnectionStatus.CONSENT_REQUIRED,
        FetchOutcome.UNAVAILABLE: ConnectionStatus.UNAVAILABLE,
    }[outcome]
