# Configuration

Every setting is optional. Set them as environment variables; the `.mcpb` also shows the common ones on its settings screen.

## Tool tiers

`MCP_TOOL_TIER` selects how much of the catalog is published:

- `core` (default): the everyday tools of every core service (83 tools).
- `extended`: core plus the raw `*_batch_update_*` tools for Docs, Sheets, Slides and Forms, the Gmail settings tools (`gmail_manage_filters`, `gmail_manage_forwarding`, `gmail_manage_vacation`), `drive_update_drive` and `get_mcp_apps_diagnostics` (92 tools).
- `complete`: extended plus every optional integration (Apps dashboard, Chat, Keep, Meet, and Gemini when `GEMINI_API_KEY` is set) unless its `ENABLE_*` flag is explicitly `false`.

Tools above the active tier are not registered: they are absent from `tools/list`, a call to one is an unknown tool, and `prepare_workspace_action` does not offer them. `format: raw` on `sheets_get_spreadsheet`, `slides_read_presentation` and `forms_get_form` (Google's resource unchanged, to read before a raw batch update) also needs `extended` or `complete`; under `core` it fails with `invalid_input`. `get_google_connection_status` reports the active tier under `server.tool_tier`.

## Consent

The server asks you first about calendar changes that email guests, Chat messages, sharing, permanent deletion, forwarding and the auto-reply, and disconnecting. Sending mail (new mail, replies and saved drafts) is left to your client: the send tools are annotated `destructiveHint: true`, and a client that prompts shows the call's arguments (for a reply or a saved draft, that is an ID instead of the recipients). If your client is set to always allow them, mail goes out with no question; set `MCP_CONSENT=required` to have the server ask before every send. Everything else runs: labels, archiving and Trash at any size, drafts, document edits, calendar changes that email no one, tasks, and removing access. No tool argument skips the question; arguments that change what happens (`mode: permanent`, `send_updates`, the recipients) decide whether it is asked.

A client that supports elicitation shows the question with a preview of exactly what will happen. Other clients get a `confirmation_required` error whose next step is `prepare_workspace_action`, which returns the same preview and a one-time token; `commit_workspace_action` then runs that exact call once. For those clients the host's own permission prompt on `commit_workspace_action` is the point where a person approves, so do not auto-approve that tool. `gmail_modify_messages`, `gmail_delete` and the `*_batch_update_*` tools take `dry_run: true` to return the preview without changing anything.

| Variable | Default | Effect |
| --- | --- | --- |
| `MCP_CONSENT` | `essential` | `essential`: ask as above. `required`: also ask before every mail send and about recoverable changes (10 or more items in one call, deleting a task or event, removing access, guest lists; the default before this setting). `preview_only`: never elicit; every consequential call goes through prepare/commit. `off`: run consequential calls without asking (for unattended deployments; logged as a warning at startup). |
| `MCP_EMAIL_PREPARE_RECIPIENTS` | `10` | Recipient count from which a send preview flags a large send. It does not decide whether a send asks; `MCP_CONSENT` does. |

Classification is per call; the table is in `src/mcp_google_workspace/common/consent.py` and the model in [CONSENT.md](CONSENT.md).

## Optional service feature flags

Sheets, Docs, Tasks, People, Forms, and Slides are mounted by default and their scopes are always requested.
When scopes change, reconnect the affected user so their encrypted per-user token receives the expanded grant.

Google Keep OAuth scope can return `invalid_scope` in standard user OAuth flows.
Keep integration is therefore disabled by default.

Enable Keep when your Google Workspace setup supports it:

```powershell
$env:ENABLE_KEEP="true"
```

Google Chat OAuth scopes also commonly require Google Workspace accounts.
Chat integration is therefore disabled by default.

Enable Chat when your Google Workspace setup supports it:

```powershell
$env:ENABLE_CHAT="true"
```

Google Meet integration is also disabled by default.
Enable it only after enabling the Meet API for the same OAuth client:

```powershell
$env:ENABLE_MEET="true"
```

Gemini media integration is also disabled by default.
Enable it with a Gemini Developer API key:

```powershell
$env:ENABLE_GEMINI="true"
$env:GEMINI_API_KEY="your-api-key"
```

Capability-specific Gemini model defaults:

```powershell
$env:GEMINI_IMAGE_GENERATE_MODEL="gemini-3.1-flash-image"
$env:GEMINI_IMAGE_EDIT_MODEL="gemini-3.1-flash-image"
$env:GEMINI_VIDEO_UNDERSTANDING_MODEL="gemini-3-flash-preview"
$env:GEMINI_AUDIO_UNDERSTANDING_MODEL="gemini-3-flash-preview"
$env:GEMINI_REASONING_MODEL="gemini-3.1-pro-preview"
```

Image generation and editing default to the generally available `gemini-3.1-flash-image`. Without configuration, the other allowed image models are `gemini-nano-banana-2.1`, `gemini-3.1-flash-lite-image` and `gemini-3-pro-image`. The `*-image-preview` IDs were shut down by Google on 2026-06-25 and are no longer offered; any model set explicitly as a default is still accepted.

Whenever you enable an optional integration or otherwise change scopes, reconnect each affected user.

## Apps dashboard

The MCP app-layer dashboard namespace is opt-in for controlled rollout.

Enable apps namespace:

```powershell
$env:ENABLE_APPS_DASHBOARD="true"
```

## Progressive Tool Discovery

Progressive discovery is **opt-in**. Claude clients search large tool catalogs themselves, so by default every client gets the complete catalog and no `search_tools`/`call_tool` layer. For a client without its own tool search, `MCP_TOOL_SEARCH=on` switches on FastMCP's [BM25 Tool Search transform](https://fastmcp.wiki/en/servers/transforms/tool-search): the model-visible catalog is reduced to the connection and consent tools, `search_workspace`, the main read entry point of each core service (`gmail_search_emails`, `gmail_get_mail_digest`, `calendar_search_events`, `calendar_get_calendar_digest`, `drive_list_files`, `tasks_tasks_digest`), plus `search_tools` and `call_tool`; hidden tools, including the upload picker and diagnostics, remain callable after discovery.

Independently of discovery, HTTP hides namespaces whose OAuth capability is not granted and removes host-filesystem-only tools and parameters. The catalog is sorted and evaluated against the caller's current grants on every request (and re-checked when a tool is called, so a stale catalog cannot run a revoked capability); after a consent, list tools again (`get_google_connection_status` reports the grants; no notification is sent).

Configuration:

- `MCP_TOOL_SEARCH=off` (default): expose the complete catalog.
- `MCP_TOOL_SEARCH=on`: enable progressive discovery (for clients without their own tool search).
- `MCP_TOOL_SEARCH=auto`: enable progressive discovery unless `MCP_CLIENT_MODEL` contains `claude`.

The official MCPB manifest also declares `MCP_CLIENT_MODEL=claude`, which keeps Claude Desktop on the complete catalog even under `auto`.

`get_google_connection_status` reports, besides the user's grants, the active tool tier, enabled namespaces, OAuth capability names, and supported file-input strategies. `search_workspace` searches Drive (names and content), contacts, and Gmail concurrently and returns normalized hits: Gmail hits carry subject, sender, date and snippet. `docs_read_document` and `drive_read_file` return a document or file as text (Docs also as Markdown) in pages, with the same `next_offset`, `body_chars` and `body_sha256` paging fields as email bodies, so a remote client can read content without the server's filesystem.
