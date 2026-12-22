<p align="center">
  <img src="docs/images/banner.webp" alt="Google Workspace MCP Server: your mail, calendar, files and docs, in the AI assistant you already use" width="100%">
</p>

<p align="center">
  <a href="https://github.com/guinacio/mcp-google-workspace/releases/latest"><img src="https://img.shields.io/github/v/release/guinacio/mcp-google-workspace?label=release&color=1a73e8" alt="Latest release"></a>
  <a href="https://github.com/guinacio/mcp-google-workspace/actions/workflows/ci.yml"><img src="https://github.com/guinacio/mcp-google-workspace/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="https://modelcontextprotocol.io"><img src="https://img.shields.io/badge/MCP-2026--07--28-1a73e8" alt="MCP 2026-07-28"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/guinacio/mcp-google-workspace?color=1a73e8" alt="MIT license"></a>
</p>

<p align="center">
  <a href="https://manufact.com/leaderboard/google-workspace-mcp"><img src="https://manufact.com/api/og/checklist/badge?slug=google-workspace-mcp" width="420" alt="MCP quality score for Google Workspace"></a>
</p>

<p align="center">
  <a href="#get-started">Get started</a> ·
  <a href="#what-it-can-do">What it can do</a> ·
  <a href="#you-stay-in-control">Control</a> ·
  <a href="#documentation">Documentation</a>
</p>

Connect Claude, or any other MCP client, to Gmail, Calendar, Drive, Docs, Sheets, Slides, Forms, Tasks and Contacts. The server runs on your computer with your own Google sign-in. Then ask in plain language:

> *"What came in overnight that needs a reply?"*
>
> *"Find 30 minutes with Maya and Tomás on Thursday and send the invite."*
>
> *"Put the figures from the budget sheet into the summary doc, then share it with the team."*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/dashboard-dark.webp">
  <img src="docs/images/dashboard-light.webp" alt="The optional dashboard: a week of calendar events beside the inbox" width="100%">
</picture>
<p align="center"><sub>The optional <a href="docs/CONFIGURATION.md#apps-dashboard">dashboard</a>, shown inside the chat. Sample data.</sub></p>

## Get started

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and a Google OAuth client. The client is a one-time setup that only you can do, because it belongs to your Google account.

### 1. Create your Google OAuth client

In the Google Cloud console:

1. Enable the APIs, one at a time in the [API library](https://console.cloud.google.com/apis/library), or all at once:

   ```bash
   gcloud services enable gmail.googleapis.com calendar-json.googleapis.com drive.googleapis.com sheets.googleapis.com docs.googleapis.com tasks.googleapis.com people.googleapis.com forms.googleapis.com slides.googleapis.com
   ```

2. Set up the [consent screen](https://console.cloud.google.com/auth/overview). With an External audience, add yourself as a test user.
3. Create a [client](https://console.cloud.google.com/auth/clients) of type **Desktop app**, select **Use this client for an AI-powered agent**, and download its JSON.
4. Save that file in a folder named `.mcp-google-workspace` in your home folder. You can keep the name Google gave it.

> [!TIP]
> While the app is in *Testing*, Google ends your sign-in [every 7 days](https://developers.google.com/identity/protocols/oauth2). Publish the app to stop that.

### 2. Install the server

| Where you use it | How to install |
| --- | --- |
| **Claude Code** | Run the two commands below. |
| **Claude Desktop**, Cowork and Code | **Customize > Plugins > Add > Add marketplace**, enter `guinacio/mcp-google-workspace`, then add the plugin. |
| **Claude Desktop**, chats too | Open the `.mcpb` file from the [latest release](https://github.com/guinacio/mcp-google-workspace/releases/latest) and keep the default settings. |
| **Any other MCP client** | Clone this repository and use the configuration below. |

In Claude Desktop, install the plugin or the `.mcpb`, not both, or Claude sees every tool twice.

**Claude Code**

```text
/plugin marketplace add guinacio/mcp-google-workspace
/plugin install google-workspace@google-workspace-mcp
```

The first start downloads the Python packages. If Claude Code gives up waiting for it, reconnect the server from `/mcp`.

<details>
<summary><b>Any other MCP client</b></summary>

```bash
git clone https://github.com/guinacio/mcp-google-workspace.git
```

```json
{
  "mcpServers": {
    "google-workspace": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/mcp-google-workspace", "python", "-m", "mcp_google_workspace"]
    }
  }
}
```

</details>

### 3. Ask for something

Try *"what's in my inbox?"*. Your browser opens once for the Google sign-in, and you're done. If something doesn't work, ask your assistant to check the Google connection, or see [Install and connect](docs/INSTALL.md).

## What it can do

| Service | Your assistant can |
| --- | --- |
| **Gmail** | Search, summarize, send, reply, draft, label, archive and clean up mail, with attachments |
| **Calendar** | Read your week, find a time that suits everyone, create and change events, answer invitations |
| **Drive** | Find, read, upload, organize and share files, shared drives included |
| **Docs, Sheets, Slides** | Read, create and edit documents, cell ranges and presentations |
| **Forms** | Create and publish forms, and read the responses |
| **Tasks** | Keep task lists, due dates and completion up to date |
| **Contacts** | Look up, add and update people and groups |
| **Off by default** | Google Chat, Meet, Keep, Gemini media tools and the dashboard: [turn them on](docs/CONFIGURATION.md#optional-service-feature-flags) |

It also comes with:

- **Several Google accounts.** Connect "Work" and "Personal" side by side. With more than one connected, every change has to name its account. [More](docs/INSTALL.md#several-google-accounts)
- **Built-in skills.** Guidance for email, scheduling, files and documents that clients with skills support load only when a task needs it. [More](docs/CLIENT_FEATURES.md#skills)
- **A file picker.** Attach files from your computer without passing them through the conversation. [More](docs/CLIENT_FEATURES.md#mcp-apps-file-picker)
- **Current and older clients.** It speaks MCP 2026-07-28 and every version back to 2024-11-05, over stdio and Streamable HTTP.

## You stay in control

Everyday work runs without extra questions. The server shows a preview and asks first about the steps that are hard to take back.

| Runs right away | Asks you first |
| --- | --- |
| Reading and searching | Calendar changes that email guests |
| Drafts, labels, archiving, moving to Trash | Sharing files |
| Editing documents, tasks and your own events | Deleting permanently |
| Sending mail, once your client allows it | Mail forwarding and auto-replies |

> [!IMPORTANT]
> Sending mail relies on your client's own permission prompt. If you set your client to always allow it, mail goes out without a question. Set `MCP_CONSENT=required` to have the server ask before every send.

Your Google sign-in is stored encrypted, and on your own computer the key stays in the system keychain. [How consent works](docs/CONFIGURATION.md#consent)

## Host it for several people

The same server runs over HTTP with bearer-token sign-in, a separate encrypted Google grant for each person, health checks and metrics. Each release has a signed container image:

```bash
docker pull ghcr.io/guinacio/mcp-google-workspace:latest
```

See [Host over HTTP](docs/HOSTING.md) for one server and the [multi-replica runbook](docs/DEPLOYMENT_FLEET.md) for a fleet.

## Documentation

| Guide | What's in it |
| --- | --- |
| [Install and connect](docs/INSTALL.md) | Every install route, the OAuth client, several accounts |
| [Configuration](docs/CONFIGURATION.md) | Tool tiers, consent, optional services |
| [Tools, resources and prompts](docs/TOOLS.md) | The full catalog and its input and error contracts |
| [Client features](docs/CLIENT_FEATURES.md) | File picker, dashboard, skills, background tasks |
| [Host over HTTP](docs/HOSTING.md) | Sign-in, Docker, Prefect Horizon, production settings |
| [Development](docs/DEVELOPMENT.md) | Set up the repository and run the tests |
| [Changelog](CHANGELOG.md) | What changed in each release |

## Contributing

[Issues](https://github.com/guinacio/mcp-google-workspace/issues) and pull requests are welcome. Start with [Development](docs/DEVELOPMENT.md).

Released under the [MIT license](LICENSE). This is an independent project, not affiliated with or endorsed by Google.
