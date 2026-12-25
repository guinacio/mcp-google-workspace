"""What a tool writes in the account timezone uses the current setting, not a remembered one."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from fastmcp import Client, FastMCP
import pytest

from mcp_google_workspace.calendar import calendar_mcp, tools as calendar_tools
from mcp_google_workspace.common import timezone as timezone_module
from mcp_google_workspace.common.timezone import resolve_user_timezone
from mcp_google_workspace.drive import drive_mcp
from mcp_google_workspace.drive.tools import files as drive_files
from mcp_google_workspace.tasks import tasks_mcp, tools as tasks_tools

TIMES = {"start_datetime": "2026-07-12T10:00:00", "end_datetime": "2026-07-12T11:00:00"}


@pytest.fixture
def setting(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The Calendar setting: Sao Paulo when it was last read, Lisbon now."""
    current = SimpleNamespace(value="America/Sao_Paulo", reads=0)

    async def read(_request: object) -> dict[str, str]:
        current.reads += 1
        return {"value": current.value}

    monkeypatch.setattr(timezone_module, "execute_google_request", read)
    monkeypatch.setattr(timezone_module, "current_grant_key", lambda: "grant")
    assert asyncio.run(resolve_user_timezone()) == "America/Sao_Paulo"
    current.value = "Europe/Lisbon"
    current.reads = 0
    return current


def call(server: FastMCP, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    async def scenario() -> dict[str, Any]:
        async with Client(server) as client:
            return (await client.call_tool(tool, arguments)).structured_content or {}

    return asyncio.run(scenario())


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    service = MagicMock()
    service.freebusy().query().execute.return_value = {"calendars": {"primary": {"busy": []}}}
    service.events().list().execute.return_value = {"items": []}

    async def execute(_request: object) -> dict[str, str]:
        return {"id": "event-1"}

    monkeypatch.setattr(calendar_tools, "build_calendar_service", lambda: service)
    monkeypatch.setattr(calendar_tools, "execute_google_request", execute)
    return service.events()


@pytest.mark.parametrize(
    ("tool", "method", "arguments"),
    [("create_event", "insert", {"summary": "Planning"}), ("update_event", "patch", {"event_id": "event-1"})],
)
def test_an_event_is_written_in_the_current_timezone(setting, events, tool, method, arguments) -> None:
    call(calendar_mcp, tool, {**arguments, **TIMES})
    body = getattr(events, method).call_args.kwargs["body"]
    assert body["start"] == {"dateTime": "2026-07-12T10:00:00+01:00", "timeZone": "Europe/Lisbon"}
    assert body["end"] == {"dateTime": "2026-07-12T11:00:00+01:00", "timeZone": "Europe/Lisbon"}


def test_the_calendar_context_reports_the_current_timezone(setting, events) -> None:
    """Assistants copy this timezone into the events they create."""
    result = call(calendar_mcp, "get_calendar_context", {})
    assert result["timezone"] == result["timezone_name"] == "Europe/Lisbon"


def recorded_zones(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[str]:
    zones: list[str] = []
    real: Callable[[str], Any] = module.user_now
    monkeypatch.setattr(module, "user_now", lambda zone: zones.append(zone) or real(zone))
    return zones


def test_a_completion_time_is_written_in_the_current_timezone(setting, monkeypatch) -> None:
    zones = recorded_zones(monkeypatch, tasks_tools)
    monkeypatch.setattr(tasks_tools, "patch_task_payload", lambda *_args: {"id": "task-1", "title": "x"})
    call(tasks_mcp, "update_task", {"task_id": "task-1", "status": "completed"})
    assert zones[0] == "Europe/Lisbon"


def test_the_name_of_a_renamed_upload_uses_the_current_timezone(setting, monkeypatch, tmp_path) -> None:
    source = tmp_path / "report.txt"
    source.write_text("x")
    zones = recorded_zones(monkeypatch, drive_files)

    async def execute(_request: object) -> dict[str, str]:
        return {"id": "file-1", "name": "x"}

    monkeypatch.setattr(drive_files, "drive_service", MagicMock)
    monkeypatch.setattr(drive_files, "_find_existing_file_by_name", lambda *_args, **_kwargs: {"id": "old"})
    monkeypatch.setattr(drive_files, "execute_google_request", execute)
    call(drive_mcp, "upload_file", {"local_path": str(source), "resumable": False})
    assert zones == ["Europe/Lisbon"]


def test_a_write_refreshes_what_reads_remember(setting) -> None:
    assert asyncio.run(resolve_user_timezone()) == "America/Sao_Paulo"
    assert setting.reads == 0
    assert asyncio.run(resolve_user_timezone(fresh=True)) == "Europe/Lisbon"
    assert asyncio.run(resolve_user_timezone()) == "Europe/Lisbon"
    assert setting.reads == 1
