---
name: workspace-setup
description: Connect Google Workspace and fix setup problems with this server. Use when a Workspace tool reports setup_required, reauth_required, missing_capability or a disabled API, when the user wants to connect, switch or disconnect a Google account, or when a tool they expect is missing.
---

# Set up Google Workspace

Start with `get_google_connection_status`. It does not call Google, and it returns `state`, `granted_capabilities` and, under `server`, the active `tool_tier` and `enabled_namespaces`.

## Connect

1. Call `connect_google_workspace`. On a local server it opens Google's sign-in in the user's browser and waits, so tell the user to look for the browser window. On a remote server it returns an `authorization_url`: give the user that link, wait until they say they have finished, then call `get_google_connection_status`.
2. If the user finished signing in remotely but the last page failed to load, ask for the full address in the browser's address bar and pass it to `connect_google_workspace` as `authorization_response`.
3. Run what the user asked for in the first place. Do not stop at "you are connected".

## Fix an error

Every error has a `code` and usually a `required_action`. Do what `required_action` says before trying anything else.

| Code or state | What it means | What to do |
| --- | --- | --- |
| `setup_required` | The server has no Google OAuth client yet. Only the user can create one. | Show the user the `steps` from `required_action`, wait, then connect. |
| `not_connected`, `reauth_required` | No sign-in, or it expired or was revoked. | Call `connect_google_workspace`. |
| `missing_capability`, `missing_scopes` | Signed in, but without access to this service. | Call `connect_google_workspace` with the service in `capabilities`. |
| `permission_denied` with `enable_api_in_google_cloud_project` | The Google API behind this service is off in the project that owns the OAuth client. | Ask the user to enable that API in the Google Cloud console, wait a few minutes, then retry. |
| `permission_denied` otherwise | The account cannot open that item. | Ask the user to request access, or use another item. Reconnecting does not help. |
| `rate_limited`, `provider_unavailable` | Google is limiting or failing requests. | Wait for `retry_after` seconds, then retry. |
| `outcome_unknown` | A change may or may not have been applied. | Read the item first. Repeat the change only if it is missing. |

Two problems come from the Google Cloud project, not from the server:

- **The sign-in stops working every 7 days.** The project's consent screen is External and still in Testing. Publishing the app ends that.
- **Google says "access blocked" during sign-in.** While the app is in Testing, the account must be listed as a test user on the consent screen.

## A tool is missing

Compare the tool with `server` in `get_google_connection_status`. These are settings of whoever runs the server, so give the user the exact variable and say that the server must be restarted:

- Raw `batch_update` tools, Gmail filters, forwarding and the vacation reply need `MCP_TOOL_TIER=extended`.
- Chat, Keep and Meet need `ENABLE_CHAT`, `ENABLE_KEEP` or `ENABLE_MEET` set to `true`, and a new `connect_google_workspace` afterwards. Google often refuses Keep access for ordinary accounts.
- Gemini media tools need `ENABLE_GEMINI=true` and `GEMINI_API_KEY`.
- On a remote server, tools for services the user has not granted are hidden until they connect them.

## Switch or disconnect the account

Call `disconnect_google_workspace`, which revokes the access at Google, and then `connect_google_workspace` to sign in with the other account. Files, mail and events are not touched.
