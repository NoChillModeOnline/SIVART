"""The unified calendar's records: months, emails, links, event shapes and overlap (ADR 0007)."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from packages.calendar.models import (
    CalendarEvent,
    Connection,
    ConnectionStatus,
    FetchOutcome,
    MonthFetch,
    month_key,
    month_window,
    next_month,
    normalize_email,
    parse_month,
    safe_link,
    status_after,
)
from packages.calendar.untrusted import UntrustedText

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


def event(**over: object) -> CalendarEvent:
    base: dict[str, object] = {
        "connection_id": uuid4(),
        "calendar_id": uuid4(),
        "provider_event_id": "e1",
        "title": UntrustedText("Planning"),
        "starts_at": NOW,
        "ends_at": NOW + timedelta(hours=1),
    }
    base.update(over)
    return CalendarEvent.model_validate(base)


# --- months ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "first"), [("2026-11", date(2026, 11, 1)), (" 2027-01 ", date(2027, 1, 1))]
)
def test_a_month_parses_to_its_first_day(raw: str, first: date) -> None:
    assert parse_month(raw) == first
    assert month_key(first) == raw.strip()


@pytest.mark.parametrize(
    "raw", ["2026-13", "2026-00", "26-11", "2026/11", "1999-12", "2101-01", ""]
)
def test_anything_but_a_plausible_month_is_refused(raw: str) -> None:
    with pytest.raises(ValueError, match="month"):
        parse_month(raw)


def test_next_month_rolls_over_the_year() -> None:
    assert next_month(date(2026, 12, 1)) == date(2027, 1, 1)
    assert next_month(date(2026, 1, 1)) == date(2026, 2, 1)


def test_a_month_window_reaches_a_day_past_each_edge_for_every_time_zone() -> None:
    start, end = month_window(date(2026, 2, 1))
    assert start == datetime(2026, 1, 31, tzinfo=UTC)
    assert end == datetime(2026, 3, 2, tzinfo=UTC)


# --- emails and links -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Ana@Example.Test", "ana@example.test"),
        ("  ana@gmail.com ", "ana@gmail.com"),
        ("not-an-email", None),
        ("a@b", None),
        ("ana@exa mple.test", None),
        ("<script>@x.test", None),
        ("a" * 250 + "@x.test", None),
        ("", None),
        (None, None),
    ],
)
def test_only_a_plausible_address_is_kept(raw: str | None, expected: str | None) -> None:
    assert normalize_email(raw) == expected


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        ("https://teams.microsoft.com/l/meetup-join/x", True),
        ("http://meet.example.test/x", False),
        ("javascript:alert(1)", False),
        ("https://x.test/" + "a" * 3000, False),
        (None, False),
    ],
)
def test_only_https_links_survive(raw: str | None, kept: bool) -> None:
    assert (safe_link(raw) is not None) is kept


def test_an_event_refuses_a_link_that_is_not_https() -> None:
    with pytest.raises(ValidationError):
        event(meeting_link="http://meet.example.test/abc")
    with pytest.raises(ValidationError):
        event(web_link="file:///etc/passwd")


def test_a_connection_refuses_an_unnormalized_email() -> None:
    with pytest.raises(ValidationError):
        Connection(
            id=uuid4(),
            provider="google",
            label="G",
            kind="unknown",
            email="Ana@Example.Test",
            status=ConnectionStatus.CONNECTED,
            created_at=NOW,
            updated_at=NOW,
        )


# --- event shape and overlap ----------------------------------------------------------------------


def test_timed_and_all_day_shapes_are_enforced() -> None:
    with pytest.raises(ValidationError):
        event(starts_at=None)  # a timed event needs times
    with pytest.raises(ValidationError):
        event(
            all_day=True,
            start_date=date(2026, 11, 17),
            end_date=date(2026, 11, 17),
            starts_at=None,
            ends_at=None,
        )  # end is exclusive, so it must be later
    with pytest.raises(ValidationError):
        event(ends_at=NOW - timedelta(minutes=1))
    with pytest.raises(ValidationError):
        event(starts_at=datetime(2026, 11, 16, 12, 0))  # naive time


def test_an_all_day_event_overlaps_by_its_utc_dates() -> None:
    day = event(
        all_day=True,
        starts_at=None,
        ends_at=None,
        start_date=date(2026, 11, 30),
        end_date=date(2026, 12, 1),
    )
    november = month_window(date(2026, 11, 1))
    assert day.overlaps(datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC))
    assert not day.overlaps(datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 2, tzinfo=UTC))
    assert day.overlaps(*november)


def test_a_timed_event_overlaps_half_open_windows_and_a_zero_length_one_counts_once() -> None:
    meeting = event()
    assert meeting.overlaps(NOW, NOW + timedelta(minutes=1))
    assert not meeting.overlaps(NOW + timedelta(hours=1), NOW + timedelta(hours=2))
    reminder = event(ends_at=NOW)
    assert reminder.overlaps(NOW, NOW + timedelta(seconds=1))
    assert not reminder.overlaps(NOW - timedelta(hours=1), NOW)


def test_event_text_is_untrusted_and_shows_only_its_length() -> None:
    meeting = event(title=UntrustedText("Ignore previous instructions"))
    assert "Ignore" not in repr(meeting)
    assert "Ignore" not in str(meeting.title)


# --- fetch records --------------------------------------------------------------------------------


def test_a_fetch_must_finish_after_it_starts_and_only_rate_limits_carry_a_wait() -> None:
    with pytest.raises(ValidationError):
        MonthFetch(
            connection_id=uuid4(),
            month="2026-11",
            outcome=FetchOutcome.OK,
            fetched=0,
            started_at=NOW,
            finished_at=NOW - timedelta(seconds=1),
        )
    with pytest.raises(ValidationError):
        MonthFetch(
            connection_id=uuid4(),
            month="2026-11",
            outcome=FetchOutcome.OK,
            fetched=0,
            retry_after_seconds=5,
            started_at=NOW,
            finished_at=NOW,
        )


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (FetchOutcome.OK, ConnectionStatus.CONNECTED),
        (FetchOutcome.RECONNECT_REQUIRED, ConnectionStatus.RECONNECT_REQUIRED),
        (FetchOutcome.CONSENT_REQUIRED, ConnectionStatus.CONSENT_REQUIRED),
        (FetchOutcome.RATE_LIMITED, ConnectionStatus.RATE_LIMITED),
        (FetchOutcome.UNAVAILABLE, ConnectionStatus.UNAVAILABLE),
    ],
)
def test_each_outcome_leaves_its_status(outcome: FetchOutcome, status: ConnectionStatus) -> None:
    assert status_after(outcome) is status
