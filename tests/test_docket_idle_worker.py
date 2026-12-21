"""HTTP replicas run with FASTMCP_DOCKET_CONCURRENCY=0 (docs/DEPLOYMENT_FLEET.md)."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from docket import Docket, Worker


@pytest.mark.anyio
async def test_a_worker_with_no_task_slots_idles_instead_of_crashing() -> None:
    async with Docket(name=f"idle-{uuid4().hex}", url="memory://") as docket:
        async with Worker(docket, concurrency=0) as worker:
            running = asyncio.create_task(worker.run_forever())
            done, _ = await asyncio.wait({running}, timeout=2)
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
    assert not done, running.exception()
