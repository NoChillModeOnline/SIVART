"""The background sweep that persists expiry so unused approvals drop their ciphertext."""

import asyncio
from datetime import datetime

from apps.api.main import (
    _sweep_expired,  # pyright: ignore[reportPrivateUsage]
    _sweep_work_orders,  # pyright: ignore[reportPrivateUsage]
)
from packages.policy.memory import InMemoryApprovalStore


class FlakyStore(InMemoryApprovalStore):
    def __init__(self) -> None:
        super().__init__()
        self.sweeps = 0

    async def expire_due(self, now: datetime) -> int:
        self.sweeps += 1
        if self.sweeps == 1:
            raise ConnectionError("database restarting")
        return await super().expire_due(now)


async def test_a_failed_sweep_does_not_end_the_loop() -> None:
    store = FlakyStore()
    task = asyncio.create_task(_sweep_expired(store, 0.01))

    await asyncio.sleep(0.1)
    task.cancel()

    assert store.sweeps >= 2  # kept going after the first one raised
    assert not task.done() or task.cancelled()


class FlakyOrders:
    def __init__(self) -> None:
        self.sweeps = 0

    async def sweep_stuck(self, limit: int) -> int:
        self.sweeps += 1
        if self.sweeps == 1:
            raise ConnectionError("database restarting")
        return 0


async def test_a_failed_work_order_sweep_does_not_end_the_loop() -> None:
    orders = FlakyOrders()
    task = asyncio.create_task(_sweep_work_orders(orders, 0.01))

    await asyncio.sleep(0.1)
    task.cancel()

    assert orders.sweeps >= 2
    assert not task.done() or task.cancelled()
