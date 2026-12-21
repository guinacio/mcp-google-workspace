---
name: edit-documents
description: Create and edit Google Docs, Sheets, Slides and Forms. Use to write or change a document, fill or update a spreadsheet, build a deck from a template, create a form, or apply formatting, tables, charts and other structural changes.
---

# Edit Docs, Sheets, Slides and Forms

Read the file before you change it, and read the changed part again afterwards. Use the simplest tool that does the job. The raw `batch_update` tools are for changes the others cannot make.

## Google Docs

| Change | Call |
| --- | --- |
| Create a document | `docs_create_document`, then `docs_append_document_text` |
| Add text at the end | `docs_append_document_text`. Start with a line break to begin a new paragraph. |
| Change wording | `docs_replace_document_text`. It replaces **every** match, so include enough surrounding words to match once. |
| Formatting, tables, images, text in the middle | `docs_batch_update_document` |

Appended text is plain: Markdown symbols stay as symbols. For headings and lists, append the text and then style it with `docs_batch_update_document`.

`occurrences_changed: 0` means that nothing matched. The text may have different quotes or line breaks than you think, so read the document again.

## Google Sheets

1. `sheets_get_spreadsheet` gives the tab names and sizes.
2. `sheets_read_sheet_values` with the header row and a few rows shows the columns.
3. Add rows with `sheets_append_sheet_values`, or overwrite a known range with `sheets_update_sheet_values`.

- **Pass `value_input_option: USER_ENTERED`** for formulas, dates and numbers. The default, `RAW`, stores `=SUM(A1:A3)` as text.
- Quote tab names with spaces: `'Q1 Plan'!A1:D20`.
- Read with `value_render_option: FORMULA` before you overwrite cells that may hold formulas.
- New tabs, formatting, charts and frozen rows need `sheets_batch_update_spreadsheet`.

## Google Slides

The dependable way to make a deck is from a template:

1. Copy it with `drive_copy_file`.
2. Find its placeholders, such as `{{name}}`, with `slides_read_presentation`.
3. Fill each one with `slides_replace_text_in_presentation`.
4. Check the result by looking at `slides_get_slide_thumbnail`.

New slides, shapes and images need `slides_batch_update_presentation`.

## Google Forms

`forms_create_form` makes an empty form that is **already open for answers**. Pass `unpublished: true` when the user wants to review it first, add questions with `forms_batch_update_form`, then open it with `forms_set_form_publish_settings`. Give the user `responder_url` to share, not the edit link.

## Raw batch updates

The four `batch_update` tools exist only when the server runs the extended tool tier. If they are not in your tool list, do what the simpler tools allow and tell the user that the rest needs `MCP_TOOL_TIER=extended`.

Read `references/batch-updates.md` before you write one. It has working requests for the common cases and the rules for positions.
