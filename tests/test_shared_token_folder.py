"""One token folder used with different encryption keys (issue #93).

The desktop bundle and an assistant that embeds this server share a default
folder, each with a key of its own.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
from cryptography.fernet import Fernet
from fastmcp import Client
import pytest

from mcp_google_workspace.auth import google_auth, google_oauth
from mcp_google_workspace.auth.identity import Principal
from mcp_google_workspace.auth.token_store import EncryptedTokenStore, TokenStoreError
from mcp_google_workspace.common.crypto import FernetKeyring
from mcp_google_workspace.server import workspace_mcp

CALLER = Principal(issuer="local", subject="local-user")
MINE, THEIRS = Fernet.generate_key().decode(), Fernet.generate_key().decode()


def _files(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in (folder / "tokens").iterdir()}


def test_each_key_keeps_its_own_sign_in(tmp_path: Path) -> None:
    theirs, mine = EncryptedTokenStore(tmp_path, THEIRS), EncryptedTokenStore(tmp_path, MINE)
    theirs.save_credentials_json(CALLER, "theirs")
    theirs.save_accounts_json(CALLER, "their accounts")
    before = _files(tmp_path)

    assert mine.load_credentials_json(CALLER) is None and mine.load_accounts_json(CALLER) is None
    assert mine.has_undecryptable_credentials(CALLER)
    mine.save_credentials_json(CALLER, "mine")
    mine.save_accounts_json(CALLER, "my accounts")

    assert before.items() <= _files(tmp_path).items()
    assert (theirs.load_credentials_json(CALLER), mine.load_credentials_json(CALLER)) == ("theirs", "mine")
    assert (theirs.load_accounts_json(CALLER), mine.load_accounts_json(CALLER)) == ("their accounts", "my accounts")

    mine.delete_credentials(CALLER)
    mine.save_accounts_json(CALLER, None)
    assert _files(tmp_path) == before


def test_disconnecting_without_an_own_sign_in_leaves_the_other_one(tmp_path: Path) -> None:
    EncryptedTokenStore(tmp_path, THEIRS).save_credentials_json(CALLER, "theirs")
    before = _files(tmp_path)
    EncryptedTokenStore(tmp_path, MINE).delete_credentials(CALLER)
    assert _files(tmp_path) == before


def test_an_own_file_survives_key_rotation(tmp_path: Path) -> None:
    EncryptedTokenStore(tmp_path, THEIRS).save_credentials_json(CALLER, "theirs")
    EncryptedTokenStore(tmp_path, FernetKeyring({"a": MINE}, "a")).save_credentials_json(CALLER, "mine")

    rotated = FernetKeyring({"a": MINE, "b": Fernet.generate_key().decode()}, "b")
    assert EncryptedTokenStore(tmp_path, rotated).load_credentials_json(CALLER) == "mine"


def test_with_one_key_the_file_stays_where_it_was(tmp_path: Path) -> None:
    store = EncryptedTokenStore(tmp_path, MINE)
    store.save_credentials_json(CALLER, "one")
    store.save_credentials_json(CALLER, "two")
    assert list(_files(tmp_path)) == [f"{CALLER.storage_key}.token"]


def test_a_file_that_cannot_be_read_is_not_taken_for_another_keys(tmp_path: Path) -> None:
    (tmp_path / "tokens" / f"{CALLER.storage_key}.token").mkdir(parents=True)
    with pytest.raises(TokenStoreError):
        EncryptedTokenStore(tmp_path, MINE).load_credentials_json(CALLER)


def test_status_asks_to_reconnect_and_reconnecting_is_enough(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    grant = json.dumps(
        {
            "token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s",
            "scopes": google_auth.get_google_scopes(), "expiry": "2999-01-01T00:00:00Z",
        }
    )
    (tmp_path / "credentials.json").write_text("{}")
    monkeypatch.setenv("MCP_CREDENTIALS_DIR", str(tmp_path))
    monkeypatch.setenv("MCP_USER_TOKEN_DIR", str(tmp_path))
    monkeypatch.setenv("MCP_TOKEN_ENCRYPTION_KEY", MINE)
    monkeypatch.delenv("MCP_GOOGLE_OAUTH_REDIRECT_URL", raising=False)
    monkeypatch.delenv("MCP_LOCAL_PRINCIPAL", raising=False)

    class Flow:
        def run_local_server(self, **_options: Any) -> Any:
            return google_auth.Credentials.from_authorized_user_info(json.loads(grant))

    monkeypatch.setattr(google_auth.InstalledAppFlow, "from_client_secrets_file", lambda *_a, **_k: Flow())
    theirs = EncryptedTokenStore(tmp_path, THEIRS)
    theirs.save_credentials_json(CALLER, "theirs")

    async def status() -> dict[str, Any]:
        async with Client(workspace_mcp) as session:
            return dict((await session.call_tool("get_google_connection_status", {})).structured_content or {})

    asked = anyio.run(status)
    assert asked["state"] == "reauth_required" and not asked["connected"]
    assert "connect_google_workspace" in asked["action"]

    assert google_oauth.connect_local_google_account()["connected"] is True
    assert anyio.run(status)["state"] == "connected"
    assert theirs.load_credentials_json(CALLER) == "theirs"
