---
name: scheduling
description: Schedule and change Google Calendar events. Use to find a time that suits several people, book or move meetings, invite guests, set up recurring events, add a Meet link, answer invitations or plan the user's week.
---

# Schedule with Google Calendar

## Get the date right first

Call `calendar_get_calendar_context` before you turn "tomorrow at 3" or "next Friday" into a date. It returns today's date and the account's time zone. Pass times without an offset, such as `2026-03-02T15:00:00`, and they are read in that zone. If the user names another city, pass its IANA `timezone` instead of converting the time yourself.

## Find a time and book it

1. Get the guests' addresses from the user, `people_search_contacts` or earlier mail. Never guess one.
2. Call `calendar_find_free_time` with `primary` and every guest in `participants`, a window, and the meeting length. Set `working_hours_start` and `working_hours_end` to hours that suit everyone.
3. Look at `calendars` before you trust `suggested_slots`. A calendar whose `free` is null could not be read and is counted as free, so say whose availability is unknown.
4. Offer two or three slots with the day of the week and the time zone, unless the user asked you to just book one.
5. Book with `calendar_create_event`. Set `add_meet_link` for a video call.

**Guests are emailed only if you ask for it.** `send_updates` defaults to no email. When the user wants to invite people, pass `send_updates: all`, and say in your answer whether invitations went out.

`calendar_create_event` checks only the calendar it writes to. Use `calendar_find_free_time` for other people's calendars.

If the call may be retried, pass an `idempotency_key` so that a second call returns the same event instead of creating another.

## Change an event

1. Find it with `calendar_search_events` (`query` searches titles, descriptions, places and guests), then read it with `calendar_read_events`.
2. Change it with `calendar_update_event`. Pass only the fields that change, with one exception: `attendees`, `attachments` and `recurrence` replace the whole list. To change single guests, use `add_attendees` and `remove_attendees`, which keep everyone else.
3. To add or remove one file, `calendar_set_event_attachments` keeps the others.

Move a meeting by updating it. Deleting it and creating another one loses the guests' answers.

## Recurring events

Pass RFC 5545 lines in `recurrence`:

| Pattern | Line |
| --- | --- |
| Every weekday | `RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR` |
| Every second Tuesday | `RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=TU` |
| First Monday of the month, 6 times | `RRULE:FREQ=MONTHLY;BYDAY=1MO;COUNT=6` |

`calendar_search_events` lists single occurrences by default, and changing one of them changes only that date. To change the whole series, read an occurrence with `calendar_read_events` and use its `recurring_event_id`. When the user has not said which they mean, ask.

## Review a week

`calendar_get_calendar_digest` returns the coming events and `requires_response`, the invitations the user has not answered. Point out overlaps and unanswered invitations, and answer them with `calendar_respond_to_event` once the user decides; `comment` adds a note to the answer.

All-day events cannot be created with these tools. Offer a timed event instead, or a dated to-do with `tasks_create_task`.
