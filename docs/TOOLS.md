# Tools, resources and prompts

## Tools

The catalog is organised around tasks rather than Google API methods: one tool per job, with typed parameters, and an `action` enum where a resource has several operations. The default `core` tier publishes 83 tools (81 for the model plus two app-only upload callbacks); see [Tool tiers](CONFIGURATION.md#tool-tiers) for the rest.

Gmail (namespaced as `gmail_*` in composed server):

- `search_emails` (Gmail query plus sender, recipient, subject, unread, attachment and age filters; `group_by_thread` lists conversations)
- `get_mail_digest`, `check_mail_updates` (unbiased received/sent feeds, including routed and automated mail)
- `read_emails` (one to 100 messages at one detail level; attachments carry their `download_id`), `get_thread`, `download_attachment`
- `send_email`, `reply` (true Gmail-thread replies with RFC reply headers; `reply_all` copies everyone)
- `modify_messages`: labels by name or ID, read/unread, archive or back to the inbox, spam/not spam and restore from Trash, for messages or a whole thread
- `delete`: Trash (default) or permanent deletion of messages or a thread
- Drafts: `save_draft` (create, or rewrite with `draft_id`), `list_drafts` (`draft_id` reads one), `send_draft`, `delete_draft`
- Labels: `list_labels`, `manage_labels` (`create`, `update`, `delete`)
- Extended tier: `manage_filters`, `manage_forwarding`, `manage_vacation`

Label parameters accept names as shown in Gmail ("Clients/Acme") or IDs; system labels such as INBOX, UNREAD or STARRED match case-insensitively. A name costs one `users.labels.list` per call; an unknown or ambiguous name fails with `not_found` and the candidate labels, and no label is ever created implicitly.

Calendar (namespaced as `calendar_*`):

- `search_events` (by text with `query`, by time window, or both), `read_events`, `get_calendar_digest`
- `get_calendar_context`: the account time zone and current time, plus the user's calendars
- `find_free_time`: one FreeBusy query that reports whether a window is free for everyone (`all_free`, busy periods per calendar) and suggests slots of a given length inside working hours
- `create_event`, `update_event` (`add_meet_link`, `reminder_minutes` or `reminders` with popup and email methods, `send_updates`, color, visibility, transparency, attendees, `add_attendees`/`remove_attendees` for single guests, attachments, recurrence), `respond_to_event` (with an optional `comment`), `delete_event`
- `set_event_attachments`: add and remove attachments in one change; attached Drive files download through `drive_download_file`
- Conflict prevention: create/update run overlap checks and fail with `conflict` when the slot is unavailable; updates exclude the event being moved
- Retry safety: pass a stable `idempotency_key` to `create_event`; the App does this automatically and Google Calendar stores a deterministic event ID

`find_free_time` takes `participants` (calendar IDs or attendee emails, as a native JSON array), `time_min`/`time_max`, `slot_duration_minutes` (default 30), `granularity_minutes` (15), `max_results` (10), `time_zone` and `working_hours_start`/`working_hours_end` (`08:00`/`17:00`). To check one proposed time, pass it as the window and read `all_free`.

Drive (namespaced as `drive_*`):

- Find and read: `list_files` (Drive query plus `folder_id`, `kind`, `modified_after` and `full_text` filters), `get_file` (metadata plus how the content can be retrieved), `read_file` (text of Docs, Sheets, Slides and text files)
- Write: `upload_file` (new file from an upload or local path, replace an existing file's content with `file_id`, or an empty/native Google file from metadata alone), `create_folder`, `update_file_metadata`, `move_file` (to `folder_id`), `copy_file`, `delete_file`
- Save locally: `download_file` (stored files, and Google files exported to PDF or `export_mime_type`; local stdio only)
- Sharing: `list_permissions`, `share_file` (new grant, or change one with `permission_id`), `unshare_file`
- Shared drives: `list_drives`; extended tier: `update_drive` (hide or unhide)
- Progress reporting: `upload_file` and `download_file` emit MCP progress updates

Sheets (namespaced as `sheets_*`):

- `get_spreadsheet` (`format: raw` in the extended tier: Google's Spreadsheet resource, paged by sheet), `create_spreadsheet`
- Values: `read_sheet_values` (one or many ranges), `update_sheet_values`, `append_sheet_values`
- Extended tier: `batch_update_spreadsheet` (raw request escape hatch)

Docs (namespaced as `docs_*`):

- `read_document` (`text`, `markdown`, `outline` with the indices batch updates need, or `raw`), `create_document`
- Convenience text mutations: `append_document_text`, `replace_document_text`
- Extended tier: `batch_update_document`

Tasks (namespaced as `tasks_*`):

- Task lists: `list_tasklists` (`tasklist_id` reads one), `create_tasklist`
- Tasks: `list_tasks` (`task_id` reads one), `tasks_digest`, `create_task`, `update_task` (fields, completion, and moves within or across lists), `delete_task`; every task tool defaults to the account's default list

People (namespaced as `people_*`):

- Contacts: `search_contacts` (without `query` it lists every contact), `get_contact`, `create_contact`, `update_contact`, `delete_contact`
- Contact groups: `manage_contact_groups` (`list`, `create`, `modify_members`)
- Scope note: v1 is personal contacts only; Workspace directory lookup is intentionally excluded

Forms (namespaced as `forms_*`):

- `get_form` (`format: raw` in the extended tier: Google's Form resource, paged by item), `create_form`, `set_form_publish_settings`
- Responses: `list_form_responses` (`response_id` reads one)
- Extended tier: `batch_update_form`

Slides (namespaced as `slides_*`):

- `read_presentation` (outline with each slide's text and notes; `slide_ids` adds element geometry; `format: raw` in the extended tier: Google's Presentation, or the Pages of `slide_ids`, paged), `create_presentation`, `get_slide_thumbnail`
- Text mutation: `replace_text_in_presentation`; extended tier: `batch_update_presentation`

Apps (namespaced as `apps_*`, mounted when `ENABLE_APPS_DASHBOARD=true`):

- State/navigation: `get_state`, `set_state`, `patch_state`, `today`, `next_range`, `prev_range`
- Dashboard: `get_dashboard`
- Weekly calendar layout: `get_weekly_calendar_view` (Google Calendar-like week columns)
- Detail views: `get_event_detail`, `get_email_detail`, `get_email_attachment`
- Calendar mutations are provided only by the core `calendar_*` tools; the App namespace contains view/state tools only.

Keep (namespaced as `keep_*`):

- `create_note`, `get_note`, `list_notes`, `delete_note`
- `share_note`, `unshare_note`
- compatibility stubs for unsupported Keep v1 operations:
  - `update_note`
  - `archive_note`, `unarchive_note`
  - `list_keep_labels`, `create_keep_label`, `delete_keep_label`
  - checklist mutation helpers

Note: Keep tools/resources are mounted only when `ENABLE_KEEP=true`.

Chat (namespaced as `chat_*`):

- `list_spaces`, `get_space`
- `list_messages`, `get_message`
- `create_message`, `update_message`, `delete_message`

Note: Chat tools/resources are mounted only when `ENABLE_CHAT=true`.

Meet (namespaced as `meet_*`, mounted when `ENABLE_MEET=true`):

- Spaces: `create_space`, `get_space`, `update_space`, `end_active_conference`
- Conference records: `list_conference_records`, `get_conference_record`
- Artifacts and attendance metadata: `list_conference_participants`, `list_conference_recordings`, `list_conference_transcripts`
- v1 scope boundary: metadata only; transcript or recording file downloads still belong in Drive if added later

Gemini (namespaced as `gemini_*`, mounted when `ENABLE_GEMINI=true`):

- `generate_image`, `edit_image`
- `describe_video`, `analyze_audio`
- local filesystem or Drive file ID inputs for media tools
- generated images are written locally under `GEMINI_OUTPUT_DIR`

## Resources and prompts

Gmail resources:

- `gmail://inbox/summary`
- `gmail://labels`
- `gmail://email/{message_id}`

Calendar resources:

- `calendar://today`
- `calendar://week`

Drive resources:

- `drive://recent`
- `drive://shared-drives`
- `drive://file/{file_id}`

Keep resources:

- `keep://notes/recent`
- `keep://note/{note_id}`

Chat resources:

- `chat://spaces`
- `chat://space/{space_id}/messages`
- `chat://space/{space_id}/members`
- `chat://users/{user_ref}`
- `chat://users/me`

Apps resources (mounted when `ENABLE_APPS_DASHBOARD=true`; the root composition adds the `apps` namespace prefix, matching the mounted `ui://apps/dashboard-ui` address below):

- `apps://apps/dashboard/current`
- `apps://apps/dashboard/day/{ymd}`
- `apps://apps/dashboard/week/{ymd}`
- `apps://apps/calendar/week/{ymd}`

Prompts:

- `compose_email_prompt`
- `reply_email_prompt`
- `summarize_inbox_prompt`
- `summarize_keep_note_prompt`
- `extract_actions_from_keep_notes_prompt`
- `draft_chat_announcement_prompt`
- `summarize_chat_thread_prompt`

## Tool Input Contract

The published JSON Schema is the runtime contract. Send a native JSON object using the documented field names and native arrays/objects. Unknown keys, camelCase aliases, JSON-stringified objects, comma-delimited arrays, and legacy parameter aliases are rejected rather than silently coerced.

## Response and Error Contracts

All model-visible tools publish documented input schemas with closed objects; open input objects are limited to an audited set of genuine Google polymorphic batch maps. Argument size limits (1,000,000 characters per string, 10,000 items per array or properties per object) are enforced on every call but not repeated in the schemas. Every response is normalized by the server (snake_case keys, dates in the account's time zone, people as `{name, email}`, a `resource` handle per Workspace item carrying only what the item does not already say) and publishes an open output schema; batch-update tools keep Google's per-request `replies` inside that envelope. Every list-shaped response (list and search tools, digests, thread reads) carries the same `count`, `has_more`, `next_page_token` and `fetched_at` fields next to its resource-named list, plus `account_timezone` when its items carry dates; `status` appears only on results of changes. Uncaught tool failures use a machine-readable envelope with `code`, `message`, `retryable`, `retry_after`, executable `required_action`, `provider_status`, and `field_errors`.

Drive, Calendar, and Gemini Drive-media downloads stream through bounded temporary files instead of buffering complete files in memory. `MCP_MAX_DOWNLOAD_BYTES` controls the per-download ceiling (default 250 MiB, maximum 10 GiB). Setting `MCP_REDIS_URL` makes prepare/commit records cross-replica and atomic.

## Incremental Google Consent

`connect_google_workspace` accepts a `capabilities` list such as `["drive"]`, `["gmail", "calendar"]`, or `["people"]`. When omitted it requests Gmail only. Tools build clients with service-specific scopes and return an actionable reconnect error when that capability has not yet been granted. `get_google_connection_status` accepts an optional `capability` to verify one grant and reports all currently granted capabilities. Disconnect attempts to revoke the Google grant before deleting encrypted local credentials.

## Google Keep API limitations

Google Keep API v1 currently exposes `create`, `get`, `list`, and `delete` for notes, plus permission batch create/delete. It does not expose a direct update/patch endpoint, archive/unarchive endpoints, or dedicated label endpoints in v1. The MCP server returns explicit `unsupported` responses for those operations.
