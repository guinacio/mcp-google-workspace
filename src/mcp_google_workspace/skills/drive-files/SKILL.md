---
name: drive-files
description: Find, read, upload, download, organize and share files in Google Drive. Use to locate a file, summarize its content, bring in a file from the user's device, move or copy files between folders, or check and change who has access.
---

# Work with Drive files

## Find a file

- Unsure whether it is a file, a mail or a contact: `search_workspace`.
- Looking for a file: `drive_list_files` with `full_text`, `kind` or `folder_id`. Without a filter it also lists trashed files, so add `query: "trashed = false"`.
- In a shared drive: get its ID from `drive_list_drives` and pass it as `drive_id`.
- The user pasted a link: the long ID in the address is the file ID.

`folder_id` lists one folder, not its subfolders. When several files match, show the name, the date of the last change and the owner, and let the user pick.

## Read it

| File | Call |
| --- | --- |
| Google Doc | `docs_read_document`, with `format: markdown` when structure matters |
| Google Sheet | `sheets_get_spreadsheet` for the tabs, then `sheets_read_sheet_values` |
| Google Slides | `slides_read_presentation` |
| Google Form | `forms_get_form`, answers with `forms_list_form_responses` |
| Text, Markdown, CSV, JSON, HTML | `drive_read_file` |
| PDF, Word, Excel, images | Not readable as text here. On a local server, save it with `drive_download_file` and open it from there. |

Long files come in pages. Keep going with `offset` set to `next_offset` until it is null before you summarize the whole file, or say which part you read.

## Bring in a file from the user

- Local server: `drive_upload_file` with `local_path`.
- Remote server: open `uploads_file_manager` so the user can pick the file, get its ID from `uploads_list_files`, then call `drive_upload_file` with `uploaded_file`. Uploads expire after an hour by default.

An upload whose name already exists in the folder is saved under a new name. To publish a new version of the same file, pass its `file_id`: the link and the sharing stay as they are.

Uploads and downloads can run as a background task in clients that support it. Do not repeat a transfer because it has not returned yet, since that creates a second file.

## Organize

- Rename with `drive_update_file_metadata`, duplicate with `drive_copy_file`, make folders with `drive_create_folder`.
- `drive_move_file` needs both the new folder and the current one. Get the current one from `parent_ids` in `drive_get_file`.
- `drive_delete_file` moves to the trash by default. Leave it that way unless the user asks for permanent deletion.

## Share

1. See who has access with `drive_list_permissions`.
2. Give access with `drive_share_file`. Choose the lowest `role` that works: `reader`, `commenter`, then `writer`.
3. Prefer named people. `type: anyone` opens the file to everyone who has the link, so use it only when the user asks for exactly that.
4. Google emails people when you share with them. Pass `send_notification_email: false` if the user wants it quiet.

Sharing a folder shares everything in it, now and later. Say so before you do it.
