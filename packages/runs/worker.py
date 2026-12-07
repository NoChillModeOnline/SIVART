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
) -> bool:
    """Serve runs until `stop` is set. Returns False, doing nothing, if another worker is alive.

    Serial by design: one run at a time keeps cost and side effects easy to reason about. The
    one-worker lock is taken first because startup recovery fails every run still marked started,
    which would destroy a live worker's run if two workers ever overlapped.

    A store failure (database restarting) is logged by type and retried; it never ends the loop.
    """
    release = await store.acquire_worker_lock()
    if release is None:
        log.error("worker.another_worker_is_running")
        return False
    try:
        await _serve(store, service, clock, stop, poll_seconds)
    finally:
        await release()
    return True


async def _serve(
    store: RunStore,
    service: RunService,
    clock: Callable[[], datetime],
    stop: asyncio.Event,
    poll_seconds: float,
) -> None:
    needs_recovery = False
    try:
        recovered = await service.recover_orphans()
        if recovered:
            log.warning("worker.recovered_orphans", count=recovered)
    except Exception as exc:  # retried on the next pass; the loop must still serve
        log.error("worker.recovery_failed", error_type=type(exc).__name__)
        needs_recovery = True
    while not stop.is_set():
        try:
            if needs_recovery:
                # Idle and holding the lock, so anything still started lost its executor to the
                # failure that set the flag (a run whose own failure could not be recorded).
                recovered = await service.recover_orphans()
                needs_recovery = False
                if recovered:
                    log.warning("worker.recovered_orphans", count=recovered)
            run = await store.claim_next(clock())
            if run is not None:
                await service.execute(run)
                continue
            if not await store.worker_lock_held():
                # A database restart drops the lock silently; a second worker could now start and
                # fail our runs as orphans, so stop and let the owner start one clean worker.
                log.error("worker.lock_lost")
                return
        except Exception as exc:  # boundary: log the type only, then back off
            log.error("worker.iteration_failed", error_type=type(exc).__name__)
            needs_recovery = True
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
