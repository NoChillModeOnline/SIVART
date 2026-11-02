"""The worker loop: claim one queued run at a time and execute it. Nothing else runs skills."""

import asyncio
import contextlib
from collections.abc import Callable
from datetime import datetime

import structlog

from packages.runs.models import RunStore
from packages.runs.service import RunService

log = structlog.get_logger(__name__)


async def run_worker(
    *,
    store: RunStore,
    service: RunService,
    clock: Callable[[], datetime],
    stop: asyncio.Event,
    poll_seconds: float = 1.0,
) -> None:
    """Serial by design: one run at a time keeps cost and side effects easy to reason about.

    A store failure (database restarting) is logged by type and retried; it never ends the loop.
    """
    try:
        recovered = await service.recover_orphans()
        if recovered:
            log.warning("worker.recovered_orphans", count=recovered)
    except Exception as exc:  # retried on the next start; the loop must still serve
        log.error("worker.recovery_failed", error_type=type(exc).__name__)
    while not stop.is_set():
        try:
            run = await store.claim_next(clock())
            if run is not None:
                await service.execute(run)
                continue
        except Exception as exc:  # boundary: log the type only, then back off
            log.error("worker.iteration_failed", error_type=type(exc).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
