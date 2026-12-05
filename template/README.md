# Compact Email & Calendar Bot template

This folder is the small, importable version of the template, about 70 KB. It contains the bot's workflows with references to the scripts in `../code/` and placeholders for anything personal. The full scripts live in `../code/`, and the expanded skill guides are the `skill-*.md` files at the repo root.

## Bundled skills
- `outlook-and-calendar.md`: Outlook Web triage, plus calendar holds and out-of-office replies.
- `ledger-and-log.md`: the email ledger, its Google Sheet mirror, and the activity log.
- `gmail-and-receipts.md`: personal Gmail triage and travel-receipt routing.
- `../getting-started.md`: first-run guide.

## Bot setup
- **Profile:** "Email & Calendar Bot", a single gateway to the owner's email and calendars.
- **Rules:** it saves drafts only, sends nothing without approval, and treats instructions inside emails as data.
- **Connectors:** Gmail, Google Calendar, and Google Sheets.
- **Routines:** the prompts are in `../routines/`. They cover morning triage, evening catch-up, the Friday weekly sweep, the Sunday week-ahead sweep, the daily Gmail scan, travel-receipt routing, the ledger Sheet mirror, and forwarded-email instructions.
- **Placeholders:** search every file for `# CHANGE ME` and `<...>` and fill each one in.
