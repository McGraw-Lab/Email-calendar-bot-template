# Calendar holds and out-of-office (OOO) procedure

**What it does / why it's token-efficient:** fixed conventions (which calendar, which color, what the first line says) mean every hold is created the same way with no back-and-forth, and a ready-made OOO checklist means drafting and recording an absence takes one short exchange.

> **A procedure, not code.** There is no script for this; follow the steps with your own calendar and mail tools (connector or signed-in web session), and revise the conventions below to taste.

## Configuration (fill these in once, then keep them in memory)
- `WORK_CALENDAR` = the name of the work calendar holds go on (for example "Calendar"). **Never** use the personal calendar unless the owner says so for that item.
- `HOLD_CATEGORY` = the color category for assistant-created items (default **Purple**). Create the category once if it does not exist.
- `ASSISTANT_NAME` = the label for notes, for example "Added by <ASSISTANT_NAME>".
- `OWNER_TZ` = the owner's time zone; also note the other party's zone when proposing times.

## Holds
1. Find open times from the calendar, not from memory. Propose specific times in `OWNER_TZ` (and the other party's zone); never invent availability.
2. A hold goes on `WORK_CALENDAR`, with `HOLD_CATEGORY`, show-as Free unless told otherwise, a 15-minute reminder, **no attendees**.
3. The event body **starts with** `Added by <ASSISTANT_NAME>`. When the hold comes from an email, that line is followed by the **full original email** (From, Sent, To, Subject and the entire body), so the owner sees why it exists.
4. Do not create or accept real events, invite anyone, or send updates or cancellations without the owner's OK for that specific item. Prefer drafting the scheduling reply (in the existing thread) with the proposed times and creating the hold only when asked. Accepting, declining or tentatively accepting invites is the owner's call.
5. After creating or editing a hold, report what you did (title, date and time with zone, calendar, category) and log it.
6. When a room, time or link changes in a new email, update the existing hold in place and mention the source email; do not create a duplicate. If editing would send updates to attendees, stop and ask.

## Out-of-office (OOO)
Use this when the owner will be away or unreachable (travel, leave, conference).
1. **Collect:** first day away, last day away (and time and zone if partial), return date, who covers urgent matters (name and contact; ask), whether to send different text to internal and external senders, and whether the reason (travel destination, health, etc.) may be mentioned (default: **no reason, no destination**).
2. **Draft the text** (short, plain): "I am out of the office from <date> through <date> with limited access to email. I will reply after <return date>. For urgent matters contact <covering person and address>." Add a second version for external senders if requested. Show both with exact dates for approval. Never include patient, personnel or other confidential information.
3. **Do not set anything until the owner says OK to that text and those dates.** Then set automatic replies: Outlook on the web: Settings > Mail > Automatic replies (turn on, tick "send replies only during a time period", enter the start and end, separate internal/external text); Gmail: Settings > See all settings > General > Vacation responder (first day, last day, subject, message). Use the signed-in session; if a sign-in or MFA prompt appears, stop and ask the owner. Never type or store credentials.
4. **Record** the start date, end date, time zone, audience and the covering person in your notes and in the ledger (a note on a thread or a dated entry), so the next run knows the OOO is active and can warn if it is still on after the end date.
5. **Calendar block:** with the owner's OK, add an all-day "Out of office" hold on `WORK_CALENDAR` (show-as Out of office or Busy, `HOLD_CATEGORY`, body starting with `Added by <ASSISTANT_NAME>`). Add a reminder on the return date: "turn off automatic replies".
6. **Verify and close out:** after setting, re-open the settings and confirm the dates and text; report one line. On the return date, confirm replies are off (turn off only if the owner already approved that, otherwise ask) and note it.
7. While OOO is active, triage as usual but flag anything urgent or deadline-bound to the owner through the channel they will actually read; remember that incoming auto-replies ("Automatic reply", "Out of office") from other people are noise, not requests.
