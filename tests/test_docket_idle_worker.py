"""HTTP replicas run with FASTMCP_DOCKET_CONCURRENCY=0 (docs/DEPLOYMENT_FLEET.md)."""

from __future__ import annotations

import asyncio
import logging
from uuid import uuid4

from docket import Docket, Worker
from fastmcp import Client, FastMCP
import pytest

from mcp_google_workspace.common.task_backend import (
    TaskBackendConfig,
    idle_workers_without_slots,
    install_tasks_extension,
)


@pytest.mark.anyio
async def test_a_worker_with_no_task_slots_idles_instead_of_crashing() -> None:
    idle_workers_without_slots()
    async with Docket(name=f"idle-{uuid4().hex}", url="memory://") as docket:
        async with Worker(docket, concurrency=0) as worker:
            running = asyncio.create_task(worker.run_forever())
            done, _ = await asyncio.wait({running}, timeout=1)
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
    assert not done, running.exception()


@pytest.mark.anyio
async def test_a_worker_with_task_slots_still_runs_tasks() -> None:
    idle_workers_without_slots()
    ran = asyncio.Event()

    async def job() -> None:
        ran.set()

    async with Docket(name=f"busy-{uuid4().hex}", url="memory://") as docket:
        await docket.add(job)()
        async with Worker(docket, concurrency=1) as worker:
            running = asyncio.create_task(worker.run_forever())
            try:
                await asyncio.wait_for(ran.wait(), timeout=10)
            finally:
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)


@pytest.mark.anyio
async def test_a_server_without_task_slots_starts_and_stops_cleanly(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("FASTMCP_DOCKET_CONCURRENCY", "0")
    server = FastMCP("no-slots")

    @server.tool(task=True)
    async def slow() -> str:
        return "done"

    @server.tool
    async def ping() -> str:
        return "pong"

    install_tasks_extension(
        server,
        TaskBackendConfig(
            url="memory://", name=f"none-{uuid4().hex}", url_source="test", snapshot_encryption=False
        ),
    )
    fastmcp_logger = logging.getLogger("fastmcp")
    fastmcp_logger.addHandler(caplog.handler)
    try:
        async with asyncio.timeout(10):
            async with Client(server) as client:
                await asyncio.sleep(1)
                assert (await client.call_tool("ping")).data == "pong"
    finally:
        fastmcp_logger.removeHandler(caplog.handler)
    assert "Task worker" not in caplog.text
