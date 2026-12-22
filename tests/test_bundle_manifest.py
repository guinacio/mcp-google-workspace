from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent.parent


def test_manifest_declares_uv_bundle_and_runtime_config() -> None:
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["manifest_version"] == "0.4"
    assert manifest["name"] == "mcp-google-workspace"
    assert manifest["icon"] == "icon.png"
    assert "https://policies.google.com/privacy" in manifest["privacy_policies"]
    assert manifest["server"]["type"] == "uv"
    assert (
        manifest["server"]["entry_point"] == "src/mcp_google_workspace/bundle_entry.py"
    )
    assert manifest["server"]["mcp_config"]["command"] == "uv"
    assert manifest["server"]["mcp_config"]["args"] == [
        "run",
        "src/mcp_google_workspace/bundle_entry.py",
    ]
    assert manifest["compatibility"]["runtimes"]["python"] == ">=3.12,<4.0"
    assert manifest["tools_generated"] is True


def test_manifest_maps_bundle_user_config_to_runtime_env() -> None:
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    env = manifest["server"]["mcp_config"]["env"]

    assert env["MCP_CREDENTIALS_DIR"] == "${user_config.credentials_dir}"
    assert env["ENABLE_CHAT"] == "${user_config.enable_chat}"
    assert env["ENABLE_GEMINI"] == "${user_config.enable_gemini}"
    assert env["GEMINI_API_KEY"] == "${user_config.gemini_api_key}"
    assert env["MCP_CONSENT"] == "${user_config.consent}"
    assert env["MCP_CLIENT_MODEL"] == "claude"
    assert env["PREFAB_BUNDLED_RENDERER"] == "1"


def test_manifest_asks_only_for_settings_a_user_decides_and_maps_each_one() -> None:
    """Tuning knobs (timeouts, retries, model IDs, log level) stay environment variables."""
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    user_config = manifest["user_config"]
    mapped = {
        value.removeprefix("${user_config.").removesuffix("}")
        for value in manifest["server"]["mcp_config"]["env"].values()
        if value.startswith("${user_config.")
    }

    assert set(user_config) == mapped == {
        "credentials_dir", "user_token_dir", "local_principal", "tool_tier", "consent",
        "enable_apps_dashboard", "enable_chat", "enable_gemini", "gemini_api_key", "gemini_output_dir",
        "enable_keep", "enable_meet",
    }
    assert not any(setting.get("required") for setting in user_config.values())
    assert user_config["consent"]["default"] == "essential"
    assert user_config["enable_gemini"]["default"] is False


def test_claude_code_plugin_runs_from_its_own_folder_and_tracks_the_release() -> None:
    plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    version = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["version"]

    args = plugin["mcpServers"]["google-workspace"]["args"]
    assert args[:3] == ["run", "--directory", "${CLAUDE_PLUGIN_ROOT}"]
    # Claude offers a plugin update only when this version changes. The marketplace
    # entry carries none: plugin.json wins anyway, and two can only disagree.
    assert plugin["version"] == version
    [entry] = marketplace["plugins"]
    assert entry["name"] == plugin["name"]
    assert entry["source"] == "./"
    assert "version" not in entry


def test_plugin_zip_has_the_manifest_and_the_server_but_no_secrets(monkeypatch, tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("build_mcpb", ROOT / "scripts" / "build_mcpb.py")
    assert spec is not None and spec.loader is not None
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    monkeypatch.setattr(build, "DIST", tmp_path)

    names = set(ZipFile(build.build_plugin_zip()).namelist())

    # Claude reads the manifest only at the zip root (or one folder down).
    assert {".claude-plugin/plugin.json", "pyproject.toml", "uv.lock", "src/mcp_google_workspace/__main__.py"} <= names
    assert "manifest.json" not in names
    # claude.ai and Cowork refuse a plugin with a top-level bin folder.
    assert not [name for name in names if name.startswith(("bin/", "tests/", ".git/")) or name.endswith("credentials.json")]


def test_mcpbignore_excludes_secrets_and_build_noise() -> None:
    ignore_text = (ROOT / ".mcpbignore").read_text(encoding="utf-8")

    assert "src/credentials/credentials.json" in ignore_text
    assert "src/credentials/token.json" in ignore_text
    assert "src/mcp_google_workspace/apps/ui/node_modules/" in ignore_text
    assert ".review-*/" in ignore_text
    assert "CODE_REVIEW_*.md" in ignore_text


