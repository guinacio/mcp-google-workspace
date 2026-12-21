"""``MCP_CONSENT=essential`` (the default): what still asks, and what just runs."""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastmcp import Client, FastMCP

import mcp_google_workspace.auth.google_auth as google_auth
import mcp_google_workspace.server as server_module
from mcp_google_workspace.common.consent import CONSENT_TABLE, consent_mode

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from contracts.confirmation_sites import CONSENT_CASES, FULL_TABLE_ENV, GoogleRecorder, mutations  # noqa: E402

#: No question by default: recoverable changes, and the mail sends left to the host app.
RUNS = {
    ("gmail_delete", "batch_trash"),
    ("gmail_delete_draft", "delete_draft"),
    ("gmail_manage_filters", "delete_filter"),
    ("gmail_manage_forwarding", "delete_forwarding_address"),
    ("gmail_modify_messages", "modify_messages"),
    # Mail sends: the host app's own prompt is the gate.
    ("gmail_reply", "reply_all_email"),
    ("gmail_reply", "reply_email"),
    ("gmail_send_draft", "send_draft"),
    ("gmail_send_email", "send_email"),
    ("calendar_create_event", "create_event"),  # guests, but nobody is emailed
    ("calendar_delete_event", "delete_event"),
    ("calendar_set_event_attachments", "remove_event_attachment"),
    ("calendar_update_event", "update_event"),
    ("drive_unshare_file", "delete_permission"),
    ("docs_batch_update_document", "batch_update_document"),
    ("sheets_batch_update_spreadsheet", "batch_update_spreadsheet"),
    ("slides_batch_update_presentation", "batch_update_presentation"),
    ("tasks_delete_task", "delete_task"),
    ("tasks_update_task", "delete_task"),
    ("keep_unshare_note", "unshare_note"),
}


@pytest.fixture(scope="module")
def workspace() -> Iterator[FastMCP]:
    names = [*FULL_TABLE_ENV, "MCP_RATE_LIMIT_PER_MINUTE"]
    previous = {name: os.environ.get(name) for name in names}
    os.environ.update({**FULL_TABLE_ENV, "MCP_RATE_LIMIT_PER_MINUTE": "100000"})
    del os.environ["MCP_CONSENT"]
    try:
        yield importlib.reload(server_module).workspace_mcp
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        importlib.reload(server_module)


@pytest.fixture
def google_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(google_auth, "_build_service_now", lambda *_a, **_k: GoogleRecorder(calls))
    return calls


def _call(server: FastMCP, tool: str, arguments: dict[str, Any]) -> Any:
    async def run() -> Any:
        async with Client(server) as session:  # a client that cannot be asked
            return await session.call_tool(tool, arguments, raise_on_error=False)

    return anyio.run(run)


@pytest.mark.parametrize(("tool", "action"), sorted(CONSENT_CASES))
def test_every_row_either_asks_or_runs_as_listed(tool: str, action: str) -> None:
    trigger = CONSENT_TABLE[tool].asking_trigger(CONSENT_CASES[(tool, action)], "essential")
    assert (trigger is None) == ((tool, action) in RUNS)
    if trigger is not None:
        assert trigger.action == action


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("calendar_create_event", {**CONSENT_CASES[("calendar_create_event", "create_event")], "send_updates": "all"}),
        ("calendar_update_event", {"event_id": "e1", "summary": "Moved", "send_updates": "externalOnly"}),
        ("calendar_delete_event", {"event_id": "e1", "send_updates": "all"}),
        # The first matching row runs freely; the one that emails guests still asks.
        ("calendar_set_event_attachments", {"event_id": "e1", "remove": [{"file_id": "f1"}], "send_updates": "all"}),
        ("forms_batch_update_form", {"form_id": "f1", "requests": [{"deleteItem": {"location": {"index": 0}}}]}),
        ("gmail_delete", {"message_ids": [f"m{i}" for i in range(20)], "mode": "permanent"}),
        ("drive_share_file", {"file_id": "f1", "type": "anyone", "role": "reader"}),
    ],
)
def test_calls_that_reach_people_or_destroy_data_still_ask(
    workspace: FastMCP, google_calls: list[str], tool: str, arguments: dict[str, Any]
) -> None:
    result = _call(workspace, tool, arguments)
    assert result.is_error is True
    assert result.structured_content["code"] == "confirmation_required"
    assert mutations(google_calls) == []


@pytest.mark.parametrize(
    ("tool", "action"),
    [
        ("gmail_modify_messages", "modify_messages"),
        ("gmail_delete", "batch_trash"),
        ("gmail_delete_draft", "delete_draft"),
        ("drive_unshare_file", "delete_permission"),
        ("tasks_delete_task", "delete_task"),
        ("calendar_delete_event", "delete_event"),
    ],
)
def test_everyday_changes_run_in_one_call_without_elicitation(
    workspace: FastMCP, google_calls: list[str], tool: str, action: str
) -> None:
    assert consent_mode() == "essential"
    result = _call(workspace, tool, CONSENT_CASES[(tool, action)])
    assert "confirmation_required" not in str(result.structured_content)
    assert mutations(google_calls)
    assert not any("batchDelete" in call for call in google_calls)


@pytest.mark.parametrize(
    ("tool", "action"),
    [
        ("gmail_send_email", "send_email"),
        ("gmail_reply", "reply_email"),
        ("gmail_reply", "reply_all_email"),
        ("gmail_send_draft", "send_draft"),
    ],
)
def test_mail_sends_run_once_by_default_and_ask_when_required(
    workspace: FastMCP, google_calls: list[str], monkeypatch: pytest.MonkeyPatch, tool: str, action: str
) -> None:
    arguments = CONSENT_CASES[(tool, action)]
    result = _call(workspace, tool, arguments)
    assert "confirmation_required" not in str(result.structured_content)
    assert len(mutations(google_calls)) == 1

    google_calls.clear()
    monkeypatch.setenv("MCP_CONSENT", "required")
    asked = _call(workspace, tool, arguments)
    assert asked.structured_content["code"] == "confirmation_required"
    assert mutations(google_calls) == []


def test_an_invalid_recipient_is_refused_without_the_preview(workspace: FastMCP, google_calls: list[str]) -> None:
    """The preview used to check addresses first; a direct send still refuses a bad one."""
    result = _call(workspace, "gmail_send_email", {"to": ["not an address"], "subject": "s", "text_body": "b"})
    assert result.is_error is True
    assert mutations(google_calls) == []


def test_dry_run_reports_what_the_active_mode_would_ask(
    workspace: FastMCP, google_calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    arguments = {**CONSENT_CASES[("gmail_modify_messages", "modify_messages")], "dry_run": True}
    assert _call(workspace, "gmail_modify_messages", arguments).structured_content["consent_required"] is False
    monkeypatch.setenv("MCP_CONSENT", "required")
    assert _call(workspace, "gmail_modify_messages", arguments).structured_content["consent_required"] is True
    assert mutations(google_calls) == []


def test_preparing_a_call_that_no_longer_asks_names_the_direct_call(workspace: FastMCP) -> None:
    result = _call(
        workspace, "prepare_workspace_action", {"tool_name": "tasks_delete_task", "arguments": {"task_id": "t1"}}
    )
    assert result.is_error is True
    assert result.structured_content["required_action"]["tool"] == "tasks_delete_task"


def test_tools_that_can_be_consequential_keep_their_destructive_hint(workspace: FastMCP) -> None:
    """Asking less does not hide the risk: hosts still see the hint and can prompt themselves."""
    tools = {tool.name: tool for tool in anyio.run(lambda: workspace.list_tools(run_middleware=False))}
    for tool, _action in RUNS:
        assert tools[tool].annotations.destructive_hint is True, tool
