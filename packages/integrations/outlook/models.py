"""Typed records for the calendar integration. All frozen; unknown fields are rejected.

An event always carries its account and calendar ids: the same provider event id in two accounts is
two events, and nothing here merges them. Text that came from the provider is an `UntrustedText`.
"""

from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from packages.integrations.outlook.untrusted import UntrustedText

MAX_LABEL_LENGTH = 80
MAX_PROVIDER_ID_LENGTH = 512
MAX_LINK_LENGTH = 2048


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AccountStatus(StrEnum):
    DISCONNECTED = "disconnected"
    CONNECTED = "connected"
    SYNCING = "syncing"
    STALE = "stale"
    RATE_LIMITED = "rate_limited"
    EXPIRED = "expired"
    CONSENT_REQUIRED = "consent_required"
    ERROR = "error"


class SyncOutcome(StrEnum):
    OK = "ok"
    RATE_LIMITED = "rate_limited"
    EXPIRED = "expired"
    CONSENT_REQUIRED = "consent_required"
    ERROR = "error"


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None or moment.utcoffset() != timedelta(0):
        raise ValueError("timestamps must be timezone-aware and in UTC")
    return moment


class CalendarAccount(_Frozen):
    """One connected account. The label is typed by the owner; tokens are never stored here."""

    id: UUID
    provider: Literal["outlook", "fake", "icloud", "google"]
    label: str = Field(min_length=1, max_length=MAX_LABEL_LENGTH)
    tenant_kind: Literal["work", "school", "personal", "unknown"]
    status: AccountStatus


class CalendarInfo(_Frozen):
    id: UUID
    account_id: UUID
    provider_calendar_id: str = Field(min_length=1, max_length=MAX_PROVIDER_ID_LENGTH)
    name: UntrustedText
    enabled: bool


class CalendarEvent(_Frozen):
    account_id: UUID
    calendar_id: UUID
    provider_event_id: str = Field(min_length=1, max_length=MAX_PROVIDER_ID_LENGTH)
    series_id: str | None = Field(default=None, max_length=MAX_PROVIDER_ID_LENGTH)
    subject: UntrustedText
    location: UntrustedText | None = None
    organizer: UntrustedText | None = None
    attendees: tuple[UntrustedText, ...] = ()
    all_day: bool = False
    starts_at: datetime | None = None  # UTC instant; None for an all-day event
    ends_at: datetime | None = None
    start_date: date | None = None  # all-day events only
    end_date: date | None = None  # exclusive
    time_zone: str | None = Field(default=None, max_length=MAX_PROVIDER_ID_LENGTH)
    source_link: str | None = None
    fetched_at: datetime
    removed: bool = False

    @field_validator("starts_at", "ends_at", "fetched_at")
    @classmethod
    def _in_utc(cls, moment: datetime | None) -> datetime | None:
        return None if moment is None else _utc(moment)

    @field_validator("source_link")
    @classmethod
    def _secure_link(cls, link: str | None) -> str | None:
        if link is not None and (not link.startswith("https://") or len(link) > MAX_LINK_LENGTH):
            raise ValueError("a source link must be an https URL")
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
        """Identity of the stored record: never the provider id alone."""
        return (self.account_id, self.calendar_id, self.provider_event_id)


class SyncResult(_Frozen):
    account_id: UUID
    outcome: SyncOutcome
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
            raise ValueError("a sync cannot finish before it starts")
        if self.retry_after_seconds is not None and self.outcome is not SyncOutcome.RATE_LIMITED:
            raise ValueError("only a rate-limited sync carries a wait time")
        return self
