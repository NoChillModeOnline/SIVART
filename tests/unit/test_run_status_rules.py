from packages.runs.models import ACTIVE, CANCEL_TO, STARTED, RunStatus


def test_started_is_active_and_excludes_awaiting_approval() -> None:
    assert STARTED <= ACTIVE
    assert RunStatus.AWAITING_APPROVAL not in STARTED


def test_cancel_to_maps_active_statuses_to_valid_statuses() -> None:
    assert set(CANCEL_TO) <= ACTIVE
    assert all(isinstance(target, RunStatus) for target in CANCEL_TO.values())
    assert CANCEL_TO == {
        RunStatus.QUEUED: RunStatus.CANCELLED,
        RunStatus.RUNNING: RunStatus.CANCELLING,
    }
