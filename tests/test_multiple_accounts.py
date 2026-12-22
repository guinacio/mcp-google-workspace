"""Several labelled Google accounts for one caller (auth/accounts.py, common/account_routing.py)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import json
from pathlib import Path
from typing import Any

import anyio
from cryptography.fernet import Fernet
from fastmcp import Client, FastMCP
from fastmcp_tasks import call_tool_task
import pytest

from contracts.confirmation_sites import GoogleRecorder
from mcp_google_workspace.apps import apps_mcp
from mcp_google_workspace.auth import google_auth, google_oauth
from mcp_google_workspace.auth.accounts import google_principal, load_accounts, normalized_label
from mcp_google_workspace.auth.identity import Principal, current_principal
from mcp_google_workspace.common.account_routing import AccountMiddleware, changes_account, takes_account
from mcp_google_workspace.common.consent import CONSENT_TABLE
from mcp_google_workspace.common.errors import RecoverableToolError
from mcp_google_workspace.gmail import gmail_mcp
from mcp_google_workspace.server import workspace_mcp

CALLER = Principal(issuer="local", subject="local-user")
ME, WORK, OTHER = "me@example.com", "me@work.example", "other@example.com"
SEND = {"to": ["ana@example.com"], "subject": "Hi", "text_body": "Hello"}


def _grant(email: str, capabilities: list[str] | None = None) -> str:
    return json.dumps(
        {
            "token": f"token-{email}",
            "refresh_token": f"refresh-{email}",
            "client_id": "client",
            "client_secret": "secret",
            "scopes": google_auth.get_google_scopes(capabilities),
            "expiry": "2999-01-01T00:00:00Z",
        }
    )


class Browser:
    """The person at Google's consent page: who they sign in as next."""

    def __init__(self) -> None:
        self.signs_in_as = ME
        self.options: list[dict[str, Any]] = []


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Browser:
    person = Browser()
    (tmp_path / "credentials.json").write_text("{}")
    monkeypatch.setenv("MCP_CREDENTIALS_DIR", str(tmp_path))
    monkeypatch.setenv("MCP_USER_TOKEN_DIR", str(tmp_path / "tokens"))
    monkeypatch.setenv("MCP_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("MCP_GOOGLE_OAUTH_REDIRECT_URL", raising=False)
    monkeypatch.delenv("MCP_LOCAL_PRINCIPAL", raising=False)

    class Flow:
        def run_local_server(self, *, port: int, open_browser: bool, timeout_seconds: int, **options: str) -> Any:
            person.options.append(options)
            return google_auth.Credentials.from_authorized_user_info(json.loads(_grant(person.signs_in_as)))

    monkeypatch.setattr(google_auth.InstalledAppFlow, "from_client_secrets_file", lambda *_a, **_k: Flow())
    monkeypatch.setattr(google_auth, "google_account_email", lambda creds: creds.token.removeprefix("token-"))
    return person


def _connect(browser: Browser, email: str, account: str | None = None) -> dict[str, Any]:
    browser.signs_in_as = email
    return google_oauth.connect_local_google_account(None, account)


def _stored_email(name: str | None) -> str:
    """Whose grant is stored under the account ``name`` calls."""
    account = load_accounts(CALLER).resolve(name)
    raw = google_auth.get_token_store().load_credentials_json(replace(CALLER, account=account.id))
    assert raw is not None
    return str(json.loads(raw)["token"]).removeprefix("token-")


@pytest.fixture
def two(browser: Browser) -> Browser:
    _connect(browser, ME, "Personal")
    _connect(browser, WORK, "Work")
    return browser


# --- connecting --------------------------------------------------------------


def test_one_account_needs_no_label_and_leaves_no_registry(browser: Browser) -> None:
    result = _connect(browser, ME)

    assert result["connected"] is True and "accounts" not in result
    assert browser.options == [{}]
    assert load_accounts(CALLER).registered is False
    # Stored exactly where earlier releases stored it.
    assert google_auth.get_token_store().load_credentials_json(CALLER) is not None


def test_two_labelled_accounts_are_stored_apart(two: Browser) -> None:
    accounts = load_accounts(CALLER)

    assert [(a.label, a.email) for a in accounts.accounts] == [("Personal", ME), ("Work", WORK)]
    assert accounts.default.label == "Personal"
    assert (_stored_email("personal"), _stored_email(WORK)) == (ME, WORK)
    # The second sign-in lets the user pick another account in the browser.
    assert two.options[1]["prompt"] == "select_account consent"


def test_an_account_connected_before_labels_stays_and_can_be_named(browser: Browser) -> None:
    _connect(browser, ME)
    result = _connect(browser, WORK, "Work")

    assert [(a["label"], a["email"], a["default"]) for a in result["accounts"]] == [
        ("me", ME, True), ("Work", WORK, False),
    ]
    assert result["connected_account"] == {"label": "Work", "email": WORK}
    assert "has no label" not in result["next"]

    updated = google_oauth.update_account(ME, label="Personal")
    assert [a["label"] for a in updated["accounts"]] == ["Personal", "Work"]
    assert _stored_email("Personal") == ME


def test_an_address_that_gives_no_free_label_leaves_the_account_unnamed(browser: Browser) -> None:
    _connect(browser, ME)
    result = _connect(browser, WORK, "Me")

    assert [a["label"] for a in result["accounts"]] == [None, "Me"]
    assert f"{ME} has no label" in result["next"]


def test_a_local_server_does_not_offer_arguments_it_ignores(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "capabilities" in _tools()["connect_google_workspace"]["properties"]
    monkeypatch.setenv("MCP_RUNTIME_MODE", "bundle")
    assert set(_tools()["connect_google_workspace"]["properties"]) == {"account"}

    # A caller that sends it anyway is told what was really requested.
    result = _call("connect_google_workspace", {"capabilities": ["gmail"]})
    assert {"gmail", "calendar", "drive"} <= set(result.structured_content["requested_capabilities"])


def test_a_label_for_the_account_already_connected_names_it(browser: Browser) -> None:
    _connect(browser, ME)
    result = _connect(browser, ME, "Personal")

    assert [(a["label"], a["email"]) for a in result["accounts"]] == [("Personal", ME)]


def test_signing_in_to_a_connected_account_again_adds_nothing(browser: Browser) -> None:
    _connect(browser, ME, "Personal")
    with pytest.raises(RecoverableToolError, match="already connected") as caught:
        _connect(browser, ME, "Work")

    assert caught.value.error_code == "account_already_connected"
    assert [a.label for a in load_accounts(CALLER).accounts] == ["Personal"]


def test_reconnecting_with_another_google_account_is_refused(two: Browser) -> None:
    google_auth.get_token_store().delete_credentials(replace(CALLER, account=load_accounts(CALLER).resolve("Work").id))
    with pytest.raises(RecoverableToolError) as caught:
        _connect(two, OTHER, "Work")
    assert caught.value.error_code == "wrong_google_account"

    _connect(two, WORK, "Work")
    assert two.options[-1]["login_hint"] == WORK
    assert _stored_email("Work") == WORK


def test_two_first_consents_open_at_once_do_not_overwrite_each_other(browser: Browser) -> None:
    for email, label in ((ME, "Personal"), (WORK, "Work")):
        credentials = google_auth.Credentials.from_authorized_user_info(json.loads(_grant(email)))
        google_auth.store_consent(CALLER, credentials, _grant(email), label=label, store=google_auth.get_token_store())

    assert (_stored_email("Personal"), _stored_email("Work")) == (ME, WORK)


def test_disconnect_names_the_account_and_keeps_the_other(two: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    revoked: list[str] = []

    class Response:
        status_code = 200

    def post(_url: str, *, params: dict[str, str], **_kwargs: Any) -> Response:
        revoked.append(params["token"])
        return Response()

    monkeypatch.setattr(google_oauth.requests, "post", post)
    with pytest.raises(RecoverableToolError) as caught:
        google_oauth.disconnect_google_account()
    assert caught.value.error_code == "account_required" and revoked == []

    google_oauth.disconnect_google_account("Personal")
    assert revoked == [f"refresh-{ME}"]
    accounts = load_accounts(CALLER)
    assert [a.label for a in accounts.accounts] == ["Work"] and accounts.default.label == "Work"
    # The only account left is used without being named.
    assert google_principal().account == accounts.default.id

    google_oauth.disconnect_google_account()
    assert load_accounts(CALLER).registered is False


@pytest.mark.parametrize("label", ["", "  ", "a@b", "x" * 41, "a\x00b"])
def test_unusable_labels_are_refused(label: str) -> None:
    with pytest.raises(ValueError):
        normalized_label(label)


def test_a_label_belongs_to_one_account(two: Browser) -> None:
    with pytest.raises(ValueError, match="already has the label"):
        google_oauth.update_account("Work", label="personal")


# --- remote consent ----------------------------------------------------------


def test_remote_consent_carries_the_label_to_the_callback(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_GOOGLE_OAUTH_REDIRECT_URL", "https://mcp.example.test/google/oauth/callback")
    monkeypatch.setenv("MCP_TRUSTED_GATEWAY_AUTH", "true")
    store = google_auth.get_token_store()
    store.save_credentials_json(CALLER, _grant(ME))
    urls: list[dict[str, Any]] = []

    class Flow:
        def __init__(self, state: str) -> None:
            self.state = state

        def authorization_url(self, **options: Any) -> tuple[str, str]:
            urls.append(options)
            return "https://accounts.google.com/x", self.state

        def fetch_token(self, *, code: str) -> None:
            self.credentials = google_auth.Credentials.from_authorized_user_info(json.loads(_grant(code)))

    monkeypatch.setattr(google_oauth, "_flow", lambda *, state, **_kwargs: Flow(state))

    started = google_oauth.create_google_authorization(["gmail"], account="Work")
    assert started["account"] == "Work" and urls[0]["prompt"] == "select_account consent"
    pasted = google_oauth.complete_pasted_authorization(f"?state={urls[0]['state']}&code={WORK}", current_principal())

    assert pasted["connected"] is True
    assert (_stored_email(ME), _stored_email("Work")) == (ME, WORK)

    google_oauth.create_google_authorization(["gmail"], account="Third")
    assert google_oauth.complete_google_authorization(urls[1]["state"], WORK, None, None) == "account_already_connected"
    assert len(load_accounts(CALLER).accounts) == 2


# --- tool calls --------------------------------------------------------------


@pytest.fixture
def used(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str | None, str]]:
    """``(label, Google method)`` of each executed request."""
    log: list[tuple[str | None, str]] = []

    def build(_api: str, _version: str) -> Any:
        account = load_accounts(CALLER).by_id(google_principal().account)
        assert account is not None

        class Calls(list):  # type: ignore[type-arg]
            def append(self, call: str) -> None:
                log.append((account.label, call))

        return GoogleRecorder(Calls())

    monkeypatch.setattr(google_auth, "_build_service_now", build)
    return log


def _call(tool: str, arguments: dict[str, Any], **client: Any) -> Any:
    async def run() -> Any:
        async with Client(workspace_mcp, **client) as session:
            return await session.call_tool(tool, arguments, raise_on_error=False)

    return anyio.run(run)


def _error(result: Any) -> dict[str, Any]:
    assert result.is_error, result
    return dict(result.structured_content)


def _tools() -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        async with Client(workspace_mcp) as session:
            return {tool.name: tool.input_schema for tool in await session.list_tools()}

    return anyio.run(run)


def test_every_google_call_of_a_tool_uses_the_named_account(two: Browser, used: list[Any]) -> None:
    result = _call("gmail_send_email", {**SEND, "account": "work"})

    assert not result.is_error, result
    assert ("Work", "users.messages.send") in used
    assert {label for label, _ in used} == {"Work"}


def test_a_change_without_an_account_runs_nothing(two: Browser, used: list[Any]) -> None:
    error = _error(_call("gmail_send_email", SEND))

    assert "account_required" in json.dumps(error)
    assert ME in json.dumps(error) and WORK in json.dumps(error)
    assert used == []


def test_an_unknown_account_is_refused(two: Browser, used: list[Any]) -> None:
    assert "unknown_account" in json.dumps(_error(_call("gmail_list_labels", {"account": "Wrok"})))
    assert used == []


def test_a_read_without_an_account_uses_the_default_and_says_so(two: Browser, used: list[Any]) -> None:
    google_oauth.update_account("Work", make_default=True)
    result = _call("gmail_list_labels", {})

    assert not result.is_error, result
    assert {label for label, _ in used} == {"Work"}
    assert result.content[-1].text == (
        f"From the default Google account, Work ({WORK}). Not included: Personal ({ME})."
    )


def test_with_one_account_nothing_is_asked_or_said(browser: Browser, used: list[Any]) -> None:
    _connect(browser, ME)
    published = _tools()
    assert "account" not in published["gmail_send_email"].get("required", [])
    assert not _call("gmail_send_email", SEND).is_error
    result = _call("gmail_list_labels", {})
    assert all("Google account" not in block.text for block in result.content)
    assert "google_account" not in result.structured_content


def test_a_tool_list_from_before_the_second_account_can_still_name_it(browser: Browser, used: list[Any]) -> None:
    _connect(browser, ME)
    listed_early = _tools()
    _connect(browser, WORK, account="Work")

    # A client that drops unlisted arguments still sends this one.
    assert "account" in listed_early["gmail_list_labels"]["properties"]
    result = _call("gmail_list_labels", {"account": "Work"})

    assert result.structured_content["google_account"] == {"label": "Work", "email": WORK}
    assert {label for label, _ in used} == {"Work"}


def test_changing_the_accounts_announces_a_new_tool_list(two: Browser) -> None:
    received: list[str] = []

    async def on_message(message: Any) -> None:
        received.append(type(message).__name__)

    result = _call("update_google_account", {"account": "Work", "make_default": True}, message_handler=on_message)

    assert not result.is_error, result
    assert "ToolListChangedNotification" in received


def test_dashboard_results_match_their_schemas_with_several_accounts(two: Browser, used: list[Any]) -> None:
    """The client validates results against the listed output schemas, and raises."""
    server = FastMCP("dashboard")
    server.add_middleware(AccountMiddleware())
    server.mount(apps_mcp, namespace="apps")

    async def run() -> tuple[Any, Any]:
        async with Client(server) as session:
            await session.list_tools()
            launched = await session.call_tool("apps_get_dashboard", {"account": "Work"})
            handle = launched.structured_content["view"]["handle"]
            return launched, await session.call_tool("apps_today", {"view_handle": handle, "account": "Work"})

    launched, moved = anyio.run(run)
    assert launched.structured_content["view"]["account"] == WORK
    assert moved.structured_content["view"]["account"] == WORK


def test_with_several_accounts_the_parameter_is_published(two: Browser) -> None:
    published = _tools()
    assert "account" in published["gmail_send_email"]["required"]
    assert "account" not in published["gmail_search_emails"].get("required", [])
    assert "Personal, Work. Default: Personal." in published["gmail_search_emails"]["properties"]["account"]["description"]
    assert "account" not in published["commit_workspace_action"]["properties"]


def test_consent_preview_and_commit_token_are_bound_to_the_account(two: Browser, used: list[Any]) -> None:
    share = {"file_id": "f1", "role": "reader", "type": "user", "email_address": "ana@example.com"}
    direct = _error(_call("drive_share_file", {**share, "account": "Work"}))
    assert '"account": "Work"' in json.dumps(direct)

    prepared = _call(
        "prepare_workspace_action", {"tool_name": "drive_share_file", "arguments": {**share, "account": "Work"}}
    ).structured_content
    assert prepared["preview"].endswith(f"Google account: Work ({WORK})")
    used.clear()

    # The label moves to the other account before the commit: nothing runs.
    google_oauth.update_account("Work", label="Old")
    google_oauth.update_account("Personal", label="Work")
    refused = _call("commit_workspace_action", {"commit_token": prepared["commit_token"]})
    assert refused.is_error
    assert not [call for _, call in used if call == "permissions.create"]


def test_reconnect_advice_names_the_account(two: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    def expired(_api: str, _version: str) -> Any:
        raise google_auth.GoogleAccountReauthenticationRequired("Google authorization expired for this user.")

    monkeypatch.setattr(google_auth, "_build_service_now", expired)
    error = json.dumps(_error(_call("gmail_list_labels", {"account": "Work"})))
    assert '"tool": "connect_google_workspace"' in error and '"account": "Work"' in error


def test_a_tool_run_without_middleware_still_follows_the_account(two: Browser, used: list[Any]) -> None:
    """Background task workers call the tool function directly."""

    async def run(**arguments: Any) -> Any:
        tool = await gmail_mcp.get_tool("send_email")
        assert tool is not None
        return await tool.fn(**arguments)  # type: ignore[attr-defined]

    refused = anyio.run(lambda: run(**SEND))
    assert refused.is_error and used == []
    anyio.run(lambda: run(**SEND, account=WORK))
    assert {label for label, _ in used} == {"Work"}


def test_a_background_task_runs_on_the_account_it_was_submitted_for(two: Browser, used: list[Any]) -> None:
    async def run() -> Any:
        async with Client(workspace_mcp) as session:
            task = await call_tool_task(session, "drive_upload_file", {"name": "note.txt", "account": "Work"})
            return await task.result()

    anyio.run(run)
    assert ("Work", "files.create") in used
    assert {label for label, _ in used} == {"Work"}


def test_remote_grants_are_checked_per_account(
    two: Browser, used: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    store = google_auth.get_token_store()
    work = replace(CALLER, account=load_accounts(CALLER).resolve("Work").id)
    store.save_credentials_json(CALLER, _grant(ME, ["gmail"]))
    store.save_credentials_json(work, _grant(WORK, ["drive"]))
    monkeypatch.setattr("mcp_google_workspace.common.production.get_access_token", lambda: object())

    published = _tools()
    # Listed when any account can use it, callable only on one that can.
    assert "gmail_list_labels" in published and "drive_list_files" in published
    assert "calendar_read_events" not in published and "sheets_get_spreadsheet" not in published
    refused = json.dumps(_error(_call("gmail_list_labels", {"account": "Work"})))
    assert "missing_capability" in refused and '"account": "Work"' in refused
    assert used == []
    assert not _call("gmail_list_labels", {"account": "Personal"}).is_error


def test_routing_covers_every_google_tool() -> None:
    routed = {tool for tool in CONSENT_TABLE if takes_account(tool)}
    namespaces: Callable[[str], str] = lambda tool: tool.split("_", 1)[0]  # noqa: E731
    assert {namespaces(tool) for tool in routed} >= set(google_auth.CAPABILITY_SCOPES)
    assert not any(takes_account(t) for t in ("uploads_list_files", "connect_google_workspace", "commit_workspace_action"))
    assert changes_account("gmail_send_email") and not changes_account("gmail_search_emails")
