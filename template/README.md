# Full Email & Calendar Bot template

This folder holds the full template, about 160 KB. Every script, routine reference, skill procedure and placeholder is bundled into three skill files and a first-run guide. Each script appears in full inside fenced code blocks.

## Files
- `outlook-and-calendar.md`: Outlook Web extraction and triage, plus calendar holds and out-of-office replies.
- `ledger-and-log.md`: the email ledger, its Google Sheet mirror, and the activity log.
- `gmail-and-receipts.md`: personal Gmail triage and travel-receipt routing.
- `getting-started.md`: the first-run guide. It walks the importer through saving the scripts, filling in the placeholders, and smoke-testing them.

## Bot setup
- **Connectors:** Gmail, Google Calendar, and Google Sheets.
- **Routines:** the prompts are in `../routines/`.
- **Scripts:** standalone copies are in `../code/`.
- **Placeholders:** search for `# CHANGE ME` and `<...>` and fill each one in.
