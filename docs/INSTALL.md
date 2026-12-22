# Install and connect

The [README](../README.md) has the short version. This page covers every way to install the server, the Google OAuth client, and using several accounts.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Node.js 20+ and npm, only to develop the MCP Apps UI in `src/mcp_google_workspace/apps/ui`
- Google Cloud OAuth client credentials (`credentials.json`) for a client marked **Use this client for an AI-powered agent** (see [OAuth setup](#oauth-setup))
- Google APIs enabled in your Google Cloud project: Gmail, Calendar, Drive, Sheets, Docs, Tasks, People, Forms, and Slides
- Optional APIs when enabling feature-flagged integrations: Google Keep, Google Chat, and Google Meet
- Gemini Developer API key when enabling Gemini media tools

## OAuth setup

Create the server's OAuth client as an AI agent client:

1. In the Google Cloud console, open **Google Auth Platform → Clients** and create a client: **Desktop app** for local stdio/MCPB, or **Web application** with `MCP_GOOGLE_OAUTH_REDIRECT_URL` as an authorized redirect URI for HTTP deployments.
2. Select **Use this client for an AI-powered agent**.
3. Download the client JSON as `credentials.json`.

Google asks developers to mark every OAuth client that an AI agent uses, even one that only calls the Workspace REST APIs, and to keep agent and non-agent workflows on separate client IDs. Use a dedicated client for this server rather than one shared with other apps. The mark grants no extra scopes and does not replace user consent; it lets Workspace administrators apply agent-specific access controls. From November 11, 2026, Google's hosted Workspace MCP servers reject clients that are not marked. This server calls the Workspace REST APIs, not those hosted servers, so an unmarked client still works here. On November 12, 2026, the setting becomes permanent on existing clients: if yours is unmarked after that date, create a new client. See [Manage OAuth clients](https://support.google.com/cloud/answer/15549257).

To switch an existing installation to a new client, replace `credentials.json`, then call `disconnect_google_workspace` (it asks you to confirm) and connect again (each user, over HTTP). Saved grants keep refreshing through the client that issued them until you reconnect.

The server looks for `credentials.json` in this order:

- the folder in `MCP_CREDENTIALS_DIR`, when set
- package credentials folder: `./src/credentials/credentials.json`
- working directory: `./credentials.json`
- local stdio only: `.mcp-google-workspace` in your home folder

In the first and last of these it also accepts the name Google gives the download (`client_secret_*.json`), when there is exactly one. Encrypted sign-ins are kept in `MCP_USER_TOKEN_DIR`, else in `workspace-user-tokens` beside `MCP_CREDENTIALS_DIR`'s file, else (local stdio) in the home folder above.

Each user's Google refresh token is encrypted separately with Fernet; the MCP never writes a shared `token.json`.

**Local stdio / MCPB:** nothing to configure. On first use the server generates the encryption key and keeps it in the OS keychain (Windows Credential Manager, macOS Keychain, or the Secret Service on Linux), never in a file or in the host's extension settings. If no secure keychain is available (for example headless Linux), startup stops and asks you to set `MCP_TOKEN_ENCRYPTION_KEY` instead. Losing the keychain entry (new machine, OS reinstall) only means reconnecting Google once.

**HTTP deployments:** configure a versioned key ring from your secret manager. Mount a secret-manager document through `MCP_SECRET_FILE`; `MCP_TOKEN_ENCRYPTION_KEY` remains a single-key development option. The keychain is never used over HTTP.

Generate a key once and store it in your secret manager:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Mounted secret document:

```json
{
  "active_token_encryption_key_id": "2026-07",
  "token_encryption_keys": {
    "2026-07": "<active Fernet key>",
    "2026-04": "<retained previous Fernet key>"
  }
}
```

Reads accept retained keys and rewrite ciphertext with the active key. Remove an old key only after a rotation/restore drill confirms all durable records have been rewritten.

## Several Google accounts

One account needs no label and needs nothing beyond the steps above. To use more, tell the assistant which accounts you have; it asks what to call each ("Personal", "Work", or anything else) and connects them one at a time with `connect_google_workspace(account="Work")`. An account connected earlier stays connected, and `update_google_account` gives it a label or makes it the default. While the Google Cloud app is in Testing, add every account as a test user first.

Every tool that works on Google data takes `account`, a label or an address. With two or more accounts:

- A read without `account` uses the default account, and its result says so.
- A call that changes something must name the account. Without it nothing runs, and the error lists the accounts so the assistant can repeat the call with the right one. You are not asked.
- A confirmation shows the account it is for, and an approval for one account never covers another.
- The server checks who actually signed in, so choosing the wrong account in the browser does not store it under another account's label.

Each account has its own encrypted grant. Resources and prompts use the default account. Results name the account used in `google_account`. The server announces a new tool list when the accounts change; a client that ignores this shows the old account names until it lists the tools again, but can already pass `account`.

## Plugin

This repo includes:

- `.claude-plugin/marketplace.json`
- `.claude-plugin/plugin.json`

`uv run python scripts/build_mcpb.py` also writes `dist/mcp-google-workspace-<version>-plugin.zip`, for **Customize > Plugins > Add > Upload plugin**.

A plugin's local server runs in Cowork (on your computer) and Claude Code, not in chats; the `.mcpb` covers chats. Install one of them, not both, or Claude sees every tool twice. The plugin has no settings screen: it uses `.mcp-google-workspace` in your home folder, or [environment variables](CONFIGURATION.md).

Reference docs:

- [Plugin feature support across platforms](https://claude.com/docs/plugins/platform-support)
- [Create and distribute a plugin marketplace](https://code.claude.com/docs/en/plugin-marketplaces.md)
- [Discover and install prebuilt plugins](https://code.claude.com/docs/en/discover-plugins.md)

### Claude Code

From within Claude Code:

```bash
/plugin marketplace add guinacio/mcp-google-workspace
/plugin install google-workspace@google-workspace-mcp
```

Local checkout flow (from this repository root):

```bash
/plugin marketplace add .
/plugin install google-workspace@google-workspace-mcp
```

To update:

```bash
/plugin marketplace update google-workspace-mcp
```

Automatic updates are off by default for third-party marketplaces; turn them on in `/plugin` under **Marketplaces**.

The first start downloads about 230 MB (unpacked) of Python packages, and Claude Code waits 30 seconds for a server. If that is not enough, reconnect from `/mcp`, or start with `MCP_TIMEOUT=120000 claude`.

## Claude Desktop bundle (.mcpb)

1. Download the latest `.mcpb` from [GitHub Releases](https://github.com/guinacio/mcp-google-workspace/releases/latest).
2. In Claude Desktop, open the MCP bundle install flow.
3. Select the downloaded `mcp-google-workspace-*.mcpb` file.
4. Choose the credentials directory that contains `credentials.json` (a Desktop app client marked as an AI agent client; see [OAuth setup](#oauth-setup)), or leave it empty to use `.mcp-google-workspace` in your home folder.
5. Enable optional integrations only if your Google Workspace account and OAuth client support their scopes.
6. Finish the install and authenticate in the browser on first launch.

Gemini media tools are API-key-based rather than OAuth-based. If you enable Gemini in the bundle UI, also set the Gemini API key and optional model defaults there.

Build a local `.mcpb` archive only if you are developing or testing bundle changes:

```powershell
uv run python scripts/build_mcpb.py
```

The packaging command runs `npm ci` and rebuilds the Apps UI from the exact
frontend lock before creating the archive. It fails instead of packaging a
stale generated UI.

Note: Claude Desktop currently rejects extra `server` metadata keys such as `package_manager`, `python_version`, and `working_dir`, so this bundle keeps the `uv` server block to the manifest fields Claude accepts.

Bundle settings, packaging and validation: [MCPB bundle](MCPB.md).

## Claude Desktop JSON (`mcpServers`)

If you want to run it directly in Claude Desktop without the plugin or the bundle, add this to your Claude Desktop config JSON under `mcpServers`.

Windows config file:

- `%APPDATA%\Claude\claude_desktop_config.json`

macOS config file:

- `~/Library/Application Support/Claude/claude_desktop_config.json`

Linux config file:

- `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "google-workspace": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "c:/path/to/mcp-google-workspace",
        "python",
        "-m",
        "mcp_google_workspace"
      ],
      "env": {
        "ENABLE_APPS_DASHBOARD": "true",
        "ENABLE_KEEP": "false",
        "ENABLE_CHAT": "false",
        "ENABLE_MEET": "false"
      }
    }
  }
}
```

Replace `c:/path/to/mcp-google-workspace` with your local repo path.

## Run (STDIO)

```powershell
uv run python -m mcp_google_workspace
```

### Local stdio trust boundary

A local stdio server (including the MCPB bundle) serves exactly one trusted user: the
person running it. There is no bearer token, so every request runs as one explicit
trusted-local principal (`MCP_LOCAL_PRINCIPAL`, default `local-user`). That principal owns
the Google grant, the picker uploads, and the dashboard views of this process.

Dashboard view handles and upload IDs are still unguessable (256-bit and 192-bit random
values) and are checked on every call, but over stdio they only keep one view's state
apart from another view's. They are **not** multitenant isolation: anything that can talk
to this stdio process already acts as that user. Serve more than one user only through
the authenticated Streamable HTTP entrypoint, where every handle and upload is bound to
the verified `(issuer, subject)` of the bearer token.
