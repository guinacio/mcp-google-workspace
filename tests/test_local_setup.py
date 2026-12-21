"""Local stdio setup: no variables to set, and a missing client file explains itself."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

from cryptography.fernet import Fernet
import pytest

from mcp_google_workspace.auth import google_auth
from mcp_google_workspace.common.admission import AdmissionLimits, tool_cost
from mcp_google_workspace.common.errors import classify_error
from mcp_google_workspace.runtime import get_token_storage_settings


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A local server with an empty home folder and working directory."""
    for name in ("MCP_CREDENTIALS_DIR", "MCP_USER_TOKEN_DIR", "MCP_GOOGLE_OAUTH_REDIRECT_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MCP_RUNTIME_MODE", "bundle")
    monkeypatch.setenv("MCP_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    folder = tmp_path / "home" / ".mcp-google-workspace"
    folder.mkdir(parents=True)
    return folder


def test_tokens_default_to_the_home_folder_locally(home: Path) -> None:
    assert get_token_storage_settings().user_token_dir == (home / "workspace-user-tokens").resolve()


@pytest.mark.parametrize("empty", ["", "  "])
def test_an_unset_bundle_setting_uses_the_default(home: Path, monkeypatch: pytest.MonkeyPatch, empty: str) -> None:
    monkeypatch.setenv("MCP_CREDENTIALS_DIR", empty)
    assert get_token_storage_settings().user_token_dir.parent == home.resolve()


def test_the_bundle_ignores_settings_the_host_left_unfilled(tmp_path: Path) -> None:
    """An MCPB host can pass an empty optional setting through as its literal placeholder."""
    script = """
import json, os
import mcp_google_workspace.bundle_entry
from mcp_google_workspace.auth.google_auth import resolve_client_credentials_path
from mcp_google_workspace.runtime import get_runtime_settings, get_token_storage_settings
print(json.dumps({
    "client": str(resolve_client_credentials_path()),
    "tokens": str(get_token_storage_settings().user_token_dir),
    "gemini_key": get_runtime_settings().gemini_api_key,
    "principal": os.environ.get("MCP_LOCAL_PRINCIPAL"),
}))
"""
    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir()
    work.mkdir()
    environment = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "MCP_RUNTIME_MODE": "bundle",
        "MCP_CREDENTIALS_DIR": "${user_config.credentials_dir}",
        "MCP_USER_TOKEN_DIR": "${user_config.user_token_dir}",
        "GEMINI_API_KEY": "${user_config.gemini_api_key}",
        "MCP_LOCAL_PRINCIPAL": "me",
        "MCP_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    }
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=work, env=environment, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    folder = home / ".mcp-google-workspace"
    assert json.loads(result.stdout.splitlines()[-1]) == {
        "client": str(folder / "credentials.json"),
        "tokens": str((folder / "workspace-user-tokens").resolve()),
        "gemini_key": None,
        "principal": "me",
    }


def test_http_deployments_still_have_to_choose_a_token_folder(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_RUNTIME_MODE")
    with pytest.raises(ValueError, match="MCP_USER_TOKEN_DIR is required"):
        get_token_storage_settings()


def test_a_configured_folder_keeps_its_tokens(home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MCP_CREDENTIALS_DIR", str(tmp_path / "mine"))
    assert get_token_storage_settings().user_token_dir == (tmp_path / "mine" / "workspace-user-tokens").resolve()


def test_googles_download_name_works_in_dedicated_folders_only(home: Path) -> None:
    Path("client_secret_planted.json").write_text("{}", encoding="utf-8")  # working directory: ignored
    assert google_auth.resolve_client_credentials_path().exists() is False
    download = home / "client_secret_123.apps.googleusercontent.com.json"
    download.write_text("{}", encoding="utf-8")
    assert google_auth.resolve_client_credentials_path() == download
    (home / "client_secret_456.json").write_text("{}", encoding="utf-8")  # ambiguous
    assert google_auth.resolve_client_credentials_path().exists() is False
    (home / "credentials.json").write_text("{}", encoding="utf-8")
    assert google_auth.resolve_client_credentials_path() == home / "credentials.json"


def test_missing_client_file_returns_the_setup_steps(home: Path) -> None:
    with pytest.raises(FileNotFoundError) as caught:
        google_auth.get_credentials()
    rpc_code, envelope = classify_error(caught.value)
    assert rpc_code is None and envelope["code"] == "setup_required"
    action: dict[str, Any] = envelope["required_action"]
    assert action["then"]["tool"] == "connect_google_workspace"
    steps = " ".join(action["steps"])
    assert str(home) in steps and "https://console.cloud.google.com/auth/clients" in steps


def test_connecting_may_outlast_the_standard_tool_deadline() -> None:
    limits = AdmissionLimits()
    browser_wait = 180  # MCP_LOCAL_OAUTH_TIMEOUT_SECONDS default
    assert limits.deadline_for(tool_cost("connect_google_workspace")) > browser_wait
    assert limits.deadline_for(tool_cost("gmail_search_emails")) == limits.standard_deadline
