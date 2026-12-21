# Raw batch updates

Requests in one call are applied in order and all together: if one is invalid, none is applied. Put related changes in one call. `dry_run: true` shows what a call would do without changing anything.

## Google Docs: `docs_batch_update_document`

Get positions from `docs_read_document` with `format: outline`, which gives `start_index` and `end_index` for each element.

- Every insert or delete shifts all later positions. **Order the requests from the end of the document to the start**, so that earlier positions stay valid.
- Positions go stale as soon as anyone edits. Pass `write_control: {"requiredRevisionId": "<revision_id>"}` from the same read, and read again if the call fails.
- The final line break of the document cannot be deleted.

Insert a heading at the top:

```json
[
  {"insertText": {"location": {"index": 1}, "text": "Summary\n"}},
  {"updateParagraphStyle": {
    "range": {"startIndex": 1, "endIndex": 9},
    "paragraphStyle": {"namedStyleType": "HEADING_1"},
    "fields": "namedStyleType"}}
]
```

Bold a range, and turn paragraphs into a bulleted list:

```json
[
  {"updateTextStyle": {
    "range": {"startIndex": 20, "endIndex": 31},
    "textStyle": {"bold": true},
    "fields": "bold"}},
  {"createParagraphBullets": {
    "range": {"startIndex": 40, "endIndex": 95},
    "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE"}}
]
```

Insert an empty table with `{"insertTable": {"rows": 3, "columns": 2, "endOfSegmentLocation": {}}}`. Read the outline again to find its cells, then fill them from the last cell to the first.

In a document with tabs, add the `tab_id` from the outline as `tabId` to each `location` or `range`. Without it, the change goes to the first tab.

## Google Sheets: `sheets_batch_update_spreadsheet`

- `sheetId` is the number in `sheet_id` from `sheets_get_spreadsheet`, not the tab's name.
- Rows and columns count from 0, and the end is not included: `A1:C1` is rows 0 to 1, columns 0 to 3.

Add a tab, and make a header row bold and frozen:

```json
[
  {"addSheet": {"properties": {"title": "Summary"}}},
  {"repeatCell": {
    "range": {"sheetId": 0, "startRowIndex": 0, "endRowIndex": 1},
    "cell": {"userEnteredFormat": {"textFormat": {"bold": true}}},
    "fields": "userEnteredFormat.textFormat.bold"}},
  {"updateSheetProperties": {
    "properties": {"sheetId": 0, "gridProperties": {"frozenRowCount": 1}},
    "fields": "gridProperties.frozenRowCount"}}
]
```

The new tab's ID is in `replies[0].addSheet.properties.sheetId`.

Format a column as currency:

```json
[{"repeatCell": {
  "range": {"sheetId": 0, "startRowIndex": 1, "startColumnIndex": 2, "endColumnIndex": 3},
  "cell": {"userEnteredFormat": {"numberFormat": {"type": "CURRENCY", "pattern": "$#,##0.00"}}},
  "fields": "userEnteredFormat.numberFormat"}}]
```

## Google Slides: `slides_batch_update_presentation`

Choose your own `objectId` (5 characters or more) for what you create, so that later requests in the same call can use it.

Add a slide with a title and a body:

```json
[
  {"createSlide": {
    "objectId": "slide_goals",
    "slideLayoutReference": {"predefinedLayout": "TITLE_AND_BODY"},
    "placeholderIdMappings": [
      {"layoutPlaceholder": {"type": "TITLE", "index": 0}, "objectId": "goals_title"},
      {"layoutPlaceholder": {"type": "BODY", "index": 0}, "objectId": "goals_body"}]}},
  {"insertText": {"objectId": "goals_title", "text": "Goals"}},
  {"insertText": {"objectId": "goals_body", "text": "First goal\nSecond goal"}}
]
```

A template may not have every predefined layout. If `createSlide` fails, duplicate a slide that looks right with `{"duplicateObject": {"objectId": "<slide object_id>"}}` and replace its text.

## Google Forms: `forms_batch_update_form`

Add a required multiple-choice question and an open question:

```json
[
  {"createItem": {
    "location": {"index": 0},
    "item": {
      "title": "Which day suits you?",
      "questionItem": {"question": {
        "required": true,
        "choiceQuestion": {"type": "RADIO", "options": [{"value": "Monday"}, {"value": "Tuesday"}]}}}}}},
  {"createItem": {
    "location": {"index": 1},
    "item": {
      "title": "Anything else?",
      "questionItem": {"question": {"textQuestion": {"paragraph": true}}}}}}
]
```

`type` is `RADIO`, `CHECKBOX` or `DROP_DOWN`. To change an existing question, send `updateItem` with the item's `itemId` and `questionId` from `forms_get_form`, its `location` and an `updateMask`.

To set the description, use `{"updateFormInfo": {"info": {"description": "..."}, "updateMask": "description"}}`.
