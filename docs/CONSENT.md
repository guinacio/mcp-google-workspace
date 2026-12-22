# Consent for consequential calls

One model decides when a tool call needs the user's consent and how that
consent is collected. The table is `CONSENT_TABLE` in
`src/mcp_google_workspace/common/consent.py`; the tool guard, the task
submission check, `prepare_workspace_action`, the tool annotations and the
contract tests all read it.

## Classes

Every call is classified from its tool and its validated arguments (defaults
applied) into one of three classes:

| Class | Meaning | Consent |
| --- | --- | --- |
| `read` | Changes nothing. | No |
| `write` | A reversible change: a draft, a label, a document edit, a move to Trash, fewer than 10 items. | No |
| `consequential` | Sends mail, replies, drafts, invitations or Chat messages; shares or unshares; deletes permanently; changes forwarding, a filter that forwards or trashes, or turns the auto-reply on; disconnects the account; changes 10 or more items in one call (`BULK_THRESHOLD`). | By mode, below |

`MCP_CONSENT` decides which consequential calls ask:

- `essential` (default) asks when the call emails guests, posts to Chat, opens
  access, or destroys what cannot be recovered. It does not ask about the
  three mail sends; see "Mail sends" below. A recoverable change runs like any
  other write: Trash keeps mail for 30 days, Docs, Sheets and Slides keep
  version history, and a label or a removed permission can be put back.
- `required` asks about every consequential call.
- `preview_only` and `off` are described under "How consent is collected".

Every consequential tool keeps `destructiveHint: true` in every mode, so a
host can still prompt for a call the server does not ask about.

### Mail sends

`gmail_send_email`, `gmail_reply` and `gmail_send_draft` run in one call in
`essential`, so that a client with its own permission prompt does not ask
twice. The client is then the only gate: a client set to always allow these
tools sends mail with no question, including a send prompted by instructions
hidden in content the model reads. A reply or draft send also shows the client
only the message or draft ID, not the recipients. Set `MCP_CONSENT=required`
to have the server ask before every send with the full preview.

Arguments that change what happens decide the class: `mode: permanent`,
`delete_mode: permanent`, `send_updates` that emails guests, a guest list, the
number of distinct message IDs, the kinds of raw batch requests. No argument
can skip a question the active mode asks.

With several Google accounts connected, a call that changes something must name
its account before the gate is reached (`common/account_routing.py`); every
preview then ends with the account, and the continuation or commit token is
bound to it.

## The table

Rows of `CONSENT_TABLE` that can be consequential; every other tool is `read`
or `write`. The first matching condition of a tool selects the action name
the user sees and the continuation binds.

| Tool | Consequential when | Action | Asks in `essential` | Tier |
| --- | --- | --- | --- | --- |
| `calendar_create_event` | attendees not empty | `create_event` | When guests are emailed | core |
| `calendar_delete_event` | always | `delete_event` | When guests are emailed | core |
| `calendar_set_event_attachments` | remove not empty | `remove_event_attachment` | No | core |
| `calendar_set_event_attachments` | send_updates 'all' or 'externalOnly' | `update_event_attachments` | Yes | core |
| `calendar_update_event` | attendees, add_attendees, remove_attendees or recurrence given, or send_updates 'all' or 'externalOnly' | `update_event` | When guests are emailed | core |
| `chat_create_message` | always | `create_message` | Yes | optional |
| `chat_delete_message` | always | `delete_message` | Yes | optional |
| `chat_post_message_simple` | always | `post_message_simple` | Yes | optional |
| `chat_reply_to_message` | always | `reply_to_message` | Yes | optional |
| `disconnect_google_workspace` | always | `disconnect` | Yes | core |
| `docs_batch_update_document` | 10 or more requests, or any delete* request | `batch_update_document` | No | extended |
| `drive_delete_file` | delete_mode 'permanent' | `delete_file` | Yes | core |
| `drive_share_file` | permission_id given | `update_permission` | Yes | core |
| `drive_share_file` | always (a new grant, any type) | `create_permission` | Yes | core |
| `drive_unshare_file` | always | `delete_permission` | No | core |
| `forms_batch_update_form` | 10 or more requests, or any delete* request | `batch_update_form` | With a delete* request | extended |
| `gmail_delete` | mode 'permanent' with thread_id | `delete_thread` | Yes | core |
| `gmail_delete` | mode 'permanent' with one message | `delete_email` | Yes | core |
| `gmail_delete` | mode 'permanent' with several messages | `batch_delete` | Yes | core |
| `gmail_delete` | mode 'trash' with 10 or more distinct message_ids | `batch_trash` | No | core |
| `gmail_delete_draft` | always | `delete_draft` | Yes | core |
| `gmail_manage_filters` | action 'delete' | `delete_filter` | No | extended |
| `gmail_manage_filters` | action 'create' with filter_action.forward or a TRASH label | `create_filter` | Yes | extended |
| `gmail_manage_forwarding` | action 'create' | `create_forwarding_address` | Yes | extended |
| `gmail_manage_forwarding` | action 'delete' | `delete_forwarding_address` | No | extended |
| `gmail_manage_labels` | action 'delete' | `delete_label` | Yes | core |
| `gmail_manage_vacation` | action 'update' with enable_auto_reply true | `update_vacation` | Yes | extended |
| `gmail_modify_messages` | 10 or more distinct message_ids | `modify_messages` | No | core |
| `gmail_reply` | reply_all true | `reply_all_email` | No | core |
| `gmail_reply` | always (reply_all false) | `reply_email` | No | core |
| `gmail_send_draft` | always | `send_draft` | No | core |
| `gmail_send_email` | always | `send_email` | No | core |
| `keep_append_note_content` | apply_via_replacement and delete_original_on_apply true | `delete_note` | Yes | optional |
| `keep_create_note` | collaborator_emails not empty | `create_note` | Yes | optional |
| `keep_delete_note` | always | `delete_note` | Yes | optional |
| `keep_patch_note_checklist` | apply_via_replacement and delete_original_on_apply true | `delete_note` | Yes | optional |
| `keep_share_note` | always | `share_note` | Yes | optional |
| `keep_unshare_note` | always | `unshare_note` | No | optional |
| `meet_end_active_conference` | always | `end_active_conference` | Yes | optional |
| `meet_update_space` | config.accessType 'OPEN' | `update_space` | Yes | optional |
| `people_delete_contact` | always | `delete_contact` | Yes | core |
| `sheets_batch_update_spreadsheet` | 10 or more requests, or any delete* request | `batch_update_spreadsheet` | No | extended |
| `slides_batch_update_presentation` | 10 or more requests, or any delete* request | `batch_update_presentation` | No | extended |
| `tasks_delete_task` | always | `delete_task` | No | core |
| `tasks_update_task` | deleted true | `delete_task` | No | core |

## How consent is collected

For a call the active mode asks about (`essential`, the default, and `required`
differ only in which calls those are):

| Client | `essential`, `required` | `preview_only` | `off` |
| --- | --- | --- | --- |
| Declared elicitation, MCP 2026-07-28 | The call returns `input_required` with the preview; the answering retry runs it once. | `confirmation_required` + prepare step | Runs |
| Declared elicitation, handshake era | `ctx.elicit` with the preview. | `confirmation_required` + prepare step | Runs |
| No elicitation (either era) | `confirmation_required` + prepare step | `confirmation_required` + prepare step | Runs |
| Background task, client can elicit | The task parks in `input_required`; `tasks/update` answers. | Refused at submission with the prepare step | Runs |
| Background task, client cannot elicit | Refused at submission with the prepare step (the worker cannot see the client's capabilities). | Same | Runs |

No tool that can ask is currently published as a background task; the last two
rows are what would happen to one.

The prepare step: the error's `required_action` is
`{"tool": "prepare_workspace_action", "arguments": {"tool_name": ..., "arguments": ...}}`
and `details` carries `action` and `preview`. `prepare_workspace_action` runs
the call up to its consent gate through the full middleware chain (input
schema, authorization, admission) without running the tool, and returns
`action`, the same `preview` text, a one-time `commit_token` and
`expires_at`. `commit_workspace_action` runs exactly that call once:

- The token is bound to the principal and to the digest of the validated
  arguments; a record whose arguments no longer match is rejected
  (`confirmation_invalid`), and nothing else can be committed with it.
- A repeated commit returns the saved result; an expired, unknown or other
  user's token is rejected; an uncertain outcome reports `outcome_unknown`.
- The grant covers one call of one tool. A client that can elicit is still
  asked when it commits, with the same preview, so prepare/commit never
  replaces the user's own answer.
- For clients without elicitation, the host's permission prompt on
  `commit_workspace_action` is the human gate. Hosts should not auto-approve
  that tool; it is annotated `destructiveHint: true`.

The question is a form with one optional choice, `decision`, that starts on
`Approve`, so accepting the form is the approval and takes one click. An
accepted form with the choice left out approves too, because clients omit
untouched optional fields; `Do not approve`, declining and cancelling do not.
There is no checkbox: a client returns `false` for an unticked one, which reads
as a refusal after the user pressed Accept. For scripted clients, the boolean
answers of releases up to 2.3 (`{"value": true}`, `{"confirm": true}`) still
work. A client that accepts forms without showing them to anyone gives the
model that consent.

Declining or cancelling returns
`{"status": "cancelled", "action": ..., "reason": ...}` with nothing changed.
`MCP_CONSENT=off` is for unattended deployments that accept the risk; the
server logs a warning at every start.

## Previews

The preview renderer of each row produces the exact text shown in the
elicitation, in `details.preview` and in the prepare result: who (every
address, deduplicated, with the total), what (subject, the start of the text,
IDs, roles, labels, request kinds) and how many. Replies and draft sends read
the source message or the draft to show the real recipients; those reads are
made once per call and reused by the tool. `MCP_EMAIL_PREPARE_RECIPIENTS`
(default 10) only adds a "large send" line to a send preview.

When the mode asks about them, the three mail sends (`gmail_send_email`,
`gmail_reply`, `gmail_send_draft`) show the whole e-mail as plain text with line breaks: a headline, then
labelled lines at the start of a line (`To:`, `Cc:`, `Bcc:` naming up to 10
addresses each before "and N more", `Recipients:`, `Subject:`,
`Attachments:` with names and sizes), then `Body:` and the body, every body
line indented by two spaces so no body text can pass for a label. The body is
the plain text, else the HTML as text (head, script and style skipped,
character references decoded once, text hidden by styles kept and links
shown with their whole target, since all of it is sent); an HTML alternative
whose words differ from the plain text is shown after it. Invisible,
bidirectional-override and control characters are dropped. A body longer than
3,000 characters ends with "... (N more characters, the full text is sent)".
`gmail_send_draft` reads the draft in full for this; if it cannot be read the
preview says so and that the body is unknown (a disconnected account still
fails with its reconnect step).

`gmail_modify_messages`, `gmail_delete` and the four `*_batch_update_*` tools
take `dry_run: true`: the result is `{"status": "dry_run", "preview",
"consent_required", "action"}` and nothing is sent to Google. A dry run never
asks the user; `consent_required` says whether the same call without
`dry_run` would ask, and `action` names the confirmation it would show. The
two Gmail tools add `count` (distinct message IDs, null for a `thread_id`) and
`requested_count` (the IDs as given), since the preview text lists only the
first few.

## Annotations

`readOnlyHint` is true only for `read` tools; `destructiveHint` is true for
every tool some call of which is consequential (and for
`commit_workspace_action`); `idempotentHint` is stated per row. Name prefixes
play no part.

## Known limits

- Classification is per call. Ten changes split into calls of nine are not
  detected as one bulk change.
- A whole thread counts as one item: trashing or relabelling a thread is a
  `write` however many messages it holds (trash is reversible for 30 days).
- Additive raw batch updates under 10 requests are `write`: Docs, Sheets and
  Slides keep version history, but an `updateCells` that overwrites values is
  not distinguished from one that fills empty cells.
- `drive_move_file` into a shared folder can widen who sees a file; moves are
  `write`.
- `calendar_respond_to_event` notifies the organizer (default
  `send_updates: all`); answering an invitation,
  with or without a note (`comment`), is `write`.
- Preview text shows arguments as given (a label name, a file ID); it does
  not read names for every ID.
- With prepare/commit the human gate is the host's permission prompt; a host
  configured to approve every tool call gives the model that consent.
