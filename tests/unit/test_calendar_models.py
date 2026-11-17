"""Calendar contracts and the fake provider: untrusted text stays inert, accounts stay apart."""

from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from packages.integrations.outlook.fake import (
    HOSTILE_SUBJECT,
    FakeCalendarProvider,
)
from packages.integrations.outlook.models import (
    AccountStatus,
    CalendarAccount,
    CalendarEvent,
    SyncOutcome,
    SyncResult,
)
from packages.integrations.outlook.provider import (
    CalendarProvider,
    ConsentRequiredError,
    RateLimitedError,
    SignInExpiredError,
)
from packages.integrations.outlook.untrusted import MAX_UNTRUSTED_LENGTH, UntrustedText
from packages.policy.engine import PolicyEngine
from packages.policy.gate import ActionGate, GateKind
from packages.policy.memory import InMemoryApprovalStore, InMemoryAuditLog
from packages.tools.calls import InvalidCallError, ToolCall, validate_call
from packages.tools.registry import ToolRegistry

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
START = datetime(2026, 11, 16, 0, 0, tzinfo=UTC)
END = START + timedelta(days=5)
PRIVATE_TEXT = "CONFIDENTIAL-PLAN-9f3a"


def _event(**changes: Any) -> CalendarEvent:
    base: dict[str, Any] = {
        "account_id": uuid4(),
        "calendar_id": uuid4(),
        "provider_event_id": "AAMk-1",
        "subject": UntrustedText("Review"),
        "starts_at": NOW,
        "ends_at": NOW + timedelta(hours=1),
        "time_zone": "Eastern Standard Time",
        "fetched_at": NOW,
    }
    return CalendarEvent.model_validate({**base, **changes})


# ---- untrusted text ---------------------------------------------------------------------------


def test_untrusted_text_never_shows_its_content_by_accident() -> None:
    text = UntrustedText(PRIVATE_TEXT)

    assert PRIVATE_TEXT not in repr(text)
    assert PRIVATE_TEXT not in str(text)
    assert PRIVATE_TEXT not in f"{text}"
    assert PRIVATE_TEXT not in repr([text])
    assert text.reveal() == PRIVATE_TEXT  # the one explicit way to read it


def test_untrusted_text_is_immutable_and_compares_by_content() -> None:
    text = UntrustedText("a")

    with pytest.raises(AttributeError):
        text.value = "b"  # type: ignore[attr-defined]
    assert text == UntrustedText("a")
    assert hash(text) == hash(UntrustedText("a"))
    assert text != UntrustedText("b")
    plain: object = "a"
    assert text != plain  # never equal to a plain string, so it cannot pass a str comparison


def test_untrusted_text_has_a_length_limit() -> None:
    UntrustedText("x" * MAX_UNTRUSTED_LENGTH)
    with pytest.raises(ValueError, match="too long"):
        UntrustedText("x" * (MAX_UNTRUSTED_LENGTH + 1))


def test_untrusted_text_is_refused_as_a_tool_argument(registry: ToolRegistry) -> None:
    call = ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": UntrustedText(HOSTILE_SUBJECT)},
        idempotency_key="k1",
    )

    with pytest.raises(InvalidCallError) as refused:
        validate_call(registry, call)

    assert refused.value.code == "invalid_arguments"


async def test_a_hostile_event_cannot_reach_an_approval_card(registry: ToolRegistry) -> None:
    event = FakeCalendarProvider(clock=lambda: NOW).hostile_event(uuid4(), uuid4())
    approvals, audit = InMemoryApprovalStore(), InMemoryAuditLog()
    gate = ActionGate(
        engine=PolicyEngine(registry), approvals=approvals, audit=audit, owner_id="travis"
    )
    call = ToolCall(
        tool="email.send",
        arguments={"to": "a@b.c", "subject": event.subject},
        idempotency_key="k1",
    )

    outcome = await gate.submit(call, requested_by="travis")

    assert (outcome.kind, outcome.reason) == (GateKind.DENIED, "invalid_arguments")
    assert approvals.requests == {}  # no approval card was built from event text
    assert HOSTILE_SUBJECT not in repr(audit.events)


# ---- models -----------------------------------------------------------------------------------


def test_an_event_does_not_show_its_text_in_its_repr() -> None:
    event = _event(subject=UntrustedText(PRIVATE_TEXT), location=UntrustedText(PRIVATE_TEXT))

    assert PRIVATE_TEXT not in repr(event)
    assert PRIVATE_TEXT not in str(event)


def test_json_output_carries_the_text_for_the_owner_view() -> None:
    event = _event(subject=UntrustedText("Review"))

    assert event.model_dump(mode="json")["subject"] == "Review"
    assert isinstance(event.model_dump()["subject"], UntrustedText)


@pytest.mark.parametrize(
    "changes",
    [
        {"starts_at": datetime(2026, 11, 16, 12, 0), "ends_at": datetime(2026, 11, 16, 13, 0)},
        {"starts_at": NOW.astimezone(timezone(timedelta(hours=-5)))},
        {"ends_at": NOW - timedelta(minutes=1)},
        {"starts_at": None, "ends_at": None},
        {"all_day": True},
        {"all_day": True, "start_date": date(2026, 11, 20), "end_date": date(2026, 11, 21)},
        {"start_date": date(2026, 11, 20), "end_date": date(2026, 11, 21)},
        {
            "all_day": True,
            "starts_at": None,
            "ends_at": None,
            "start_date": date(2026, 11, 21),
            "end_date": date(2026, 11, 21),
        },
        {"fetched_at": datetime(2026, 11, 16, 12, 0)},
        {"source_link": "http://example.test/event"},
        {"provider_event_id": ""},
        {"unexpected": 1},
    ],
    ids=[
        "naive-time",
        "not-utc",
        "ends-before-start",
        "timed-without-times",
        "all-day-without-dates",
        "all-day-with-dates-and-times",
        "timed-with-dates",
        "all-day-ending-before-it-starts",
        "naive-fetch-time",
        "insecure-link",
        "empty-id",
        "extra-field",
    ],
)
def test_invalid_events_are_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _event(**changes)


def test_an_all_day_event_is_dates_not_times() -> None:
    event = _event(
        all_day=True,
        starts_at=None,
        ends_at=None,
        start_date=date(2026, 11, 20),
        end_date=date(2026, 11, 21),
        time_zone=None,
    )

    assert event.all_day
    assert event.start_date == date(2026, 11, 20)


def test_events_are_frozen() -> None:
    event = _event()

    with pytest.raises(ValidationError):
        event.removed = True  # type: ignore[misc]


def test_the_same_provider_id_in_two_accounts_is_two_events() -> None:
    calendar = uuid4()  # even in one calendar id, the account keeps the records apart
    first = _event(account_id=uuid4(), calendar_id=calendar, provider_event_id="AAMk-same")
    second = _event(account_id=uuid4(), calendar_id=calendar, provider_event_id="AAMk-same")

    assert first.key != second.key
    assert first != second


def test_account_labels_are_bounded_and_statuses_cover_every_state() -> None:
    with pytest.raises(ValidationError):
        CalendarAccount(
            id=uuid4(),
            provider="outlook",
            label="",
            tenant_kind="work",
            status=AccountStatus.CONNECTED,
        )
    assert {s.value for s in AccountStatus} == {
        "disconnected",
        "connected",
        "syncing",
        "stale",
        "rate_limited",
        "expired",
        "consent_required",
        "error",
    }
    assert {o.value for o in SyncOutcome} == {
        "ok",
        "rate_limited",
        "expired",
        "consent_required",
        "error",
    }


def test_a_sync_result_is_timed_in_utc_and_only_rate_limits_carry_a_wait() -> None:
    account = uuid4()
    later = NOW + timedelta(seconds=2)
    ok = SyncResult(
        account_id=account, outcome=SyncOutcome.OK, fetched=3, started_at=NOW, finished_at=later
    )
    limited = SyncResult(
        account_id=account,
        outcome=SyncOutcome.RATE_LIMITED,
        fetched=0,
        retry_after_seconds=30,
        started_at=NOW,
        finished_at=later,
    )

    assert (ok.fetched, limited.retry_after_seconds) == (3, 30)
    with pytest.raises(ValidationError):
        SyncResult(
            account_id=account,
            outcome=SyncOutcome.OK,
            fetched=0,
            retry_after_seconds=5,
            started_at=NOW,
            finished_at=later,
        )
    with pytest.raises(ValidationError):
        SyncResult(
            account_id=account,
            outcome=SyncOutcome.OK,
            fetched=0,
            started_at=later,
            finished_at=NOW,
        )
    with pytest.raises(ValidationError):
        SyncResult(
            account_id=account,
            outcome=SyncOutcome.OK,
            fetched=-1,
            started_at=NOW,
            finished_at=later,
        )


# ---- the fake provider ------------------------------------------------------------------------


def _provider() -> FakeCalendarProvider:
    return FakeCalendarProvider(clock=lambda: NOW)


async def test_the_fake_provider_is_labelled_as_demo_data() -> None:
    provider: CalendarProvider = _provider()

    assert provider.is_demo is True


async def test_the_fake_provider_lists_calendars_for_an_account() -> None:
    account = uuid4()

    calendars = await _provider().calendars(account)

    assert len(calendars) >= 2
    assert {c.account_id for c in calendars} == {account}
    assert any(not c.enabled for c in calendars)  # a calendar the owner has not turned on


async def test_recurring_events_arrive_as_separate_occurrences_in_utc() -> None:
    account = uuid4()
    calendar = (await _provider().calendars(account))[0]

    events = await _provider().events(account, calendar.id, START, END)

    standups = [e for e in events if e.series_id == "standup"]
    assert len(standups) >= 3
    assert len({e.provider_event_id for e in standups}) == len(standups)
    assert all(
        e.starts_at is not None and e.starts_at.utcoffset() == timedelta(0) for e in standups
    )
    assert all(START <= e.starts_at < END for e in standups if e.starts_at)


async def test_the_fake_data_has_an_all_day_event_and_a_hostile_one() -> None:
    account = uuid4()
    calendar = (await _provider().calendars(account))[0]

    events = await _provider().events(account, calendar.id, START, END)

    assert any(e.all_day and e.start_date is not None for e in events)
    assert any(e.subject.reveal() == HOSTILE_SUBJECT for e in events)


async def test_two_fake_accounts_produce_distinct_events_with_the_same_provider_ids() -> None:
    provider = _provider()
    first, second = uuid4(), uuid4()
    one = await provider.events(first, (await provider.calendars(first))[0].id, START, END)
    two = await provider.events(second, (await provider.calendars(second))[0].id, START, END)

    assert {c.id for c in await provider.calendars(first)}.isdisjoint(
        {c.id for c in await provider.calendars(second)}
    )
    assert {e.provider_event_id for e in one} == {e.provider_event_id for e in two}
    assert {e.key for e in one}.isdisjoint({e.key for e in two})


async def test_the_fake_provider_can_fail_the_way_a_real_one_does() -> None:
    account: UUID = uuid4()
    calendar = (await _provider().calendars(account))[0]

    limited = FakeCalendarProvider(clock=lambda: NOW, failure=RateLimitedError(30))
    expired = FakeCalendarProvider(clock=lambda: NOW, failure=SignInExpiredError())
    blocked = FakeCalendarProvider(clock=lambda: NOW, failure=ConsentRequiredError())

    with pytest.raises(RateLimitedError) as rate:
        await limited.events(account, calendar.id, START, END)
    with pytest.raises(SignInExpiredError):
        await expired.events(account, calendar.id, START, END)
    with pytest.raises(ConsentRequiredError):
        await blocked.calendars(account)
    assert rate.value.retry_after_seconds == 30
    assert rate.value.code == "rate_limited"


async def test_fake_events_respect_the_window() -> None:
    provider = _provider()
    account = uuid4()
    calendar = (await provider.calendars(account))[0]

    def ids(events: list[Any]) -> set[str]:
        return {e.provider_event_id for e in events}

    first_day = await provider.events(account, calendar.id, START, START + timedelta(days=1))
    later = await provider.events(
        account, calendar.id, START + timedelta(days=1), START + timedelta(days=4)
    )
    nothing = await provider.events(
        account, calendar.id, START + timedelta(days=40), START + timedelta(days=50)
    )

    assert ids(first_day) == {"AAMk-standup-2026-11-16"}  # no offsite, no hostile outside it
    assert "AAMk-offsite" in ids(later)
    assert "AAMk-hostile" in ids(later)
    assert "AAMk-standup-2026-11-16" not in ids(later)
    assert ids(nothing).isdisjoint(
        {"AAMk-offsite", "AAMk-hostile"}
    )  # one-offs are not in that window
    for event in first_day + later:  # every event really starts inside the window it came from
        if event.starts_at is not None:
            instant = event.starts_at
        else:
            assert event.start_date is not None
            instant = datetime.combine(event.start_date, time(0), tzinfo=UTC)
        assert START <= instant < START + timedelta(days=4)


async def test_fake_events_do_not_move_when_the_window_does() -> None:
    # A stable id and start for the same clock, so repeated syncs do not make events appear to flap.
    provider = _provider()
    account = uuid4()
    calendar = (await provider.calendars(account))[0]

    wide = await provider.events(
        account, calendar.id, START - timedelta(days=7), START + timedelta(days=30)
    )
    narrow = await provider.events(account, calendar.id, START, START + timedelta(days=5))

    pick = {e.provider_event_id: e for e in wide}
    for event in narrow:
        assert pick[event.provider_event_id].starts_at == event.starts_at
        assert pick[event.provider_event_id].start_date == event.start_date


async def test_fake_fails_only_the_named_calendar() -> None:
    account = uuid4()
    provider = FakeCalendarProvider(
        clock=lambda: NOW, event_failures={"birthdays": RateLimitedError(30)}
    )
    primary, birthdays = await provider.calendars(account)  # listing still works

    assert len(await provider.events(account, primary.id, START, END)) > 0
    with pytest.raises(RateLimitedError):
        await provider.events(account, birthdays.id, START, END)
    broken = FakeCalendarProvider(
        clock=lambda: NOW, event_failures={"primary": SignInExpiredError()}
    )
    with pytest.raises(SignInExpiredError):
        await broken.events(account, primary.id, START, END)
    assert await broken.events(account, birthdays.id, START, END) == []
