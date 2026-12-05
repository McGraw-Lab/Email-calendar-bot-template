# Email & Calendar Bot template

These are the working scripts and procedures for a Grok Bot "Email & Calendar Bot". It handles Outlook Web (read through the browser) and Gmail, Google Calendar, and Google Sheets (read through connectors). Its rules are strict: it drafts and never sends, it keeps a ledger of email threads, and it logs everything it does.

Personal identifiers are swapped for placeholders. Before you run anything, search for `# CHANGE ME` and fill in each value.

## What's here
- `code/`: Python scripts.
  - Outlook Web extraction: `owa_cdp_extract.py`, `extract_bodies.py`, `run_window.py`.
  - Email ledger: `ledger_core.py`, `build_known.py`, `ledger_mirror_values.py`.
  - Gmail personal triage: `gmail_triage.py`.
  - Travel-receipt routing: `receipt_intake.py`.
  - Activity log: `activity_log.py`.
  - Example rule files: `*.example.json`.
- `skill-*.md`: skill procedures that wrap the scripts. They cover Outlook triage, the email ledger, Gmail triage, travel-receipt intake, the activity log, and calendar holds and out-of-office replies.
- `routines/`: routine prompts.
  - Triage: morning triage, evening catch-up, Friday weekly sweep, and Sunday week-ahead sweep.
  - Other: daily Gmail scan, travel-receipt routing, ledger Sheet mirror, and forwarded-email instructions.
- `getting-started.md`: first-run guide for the person importing the template.

## Connectors
Install these Grok Bot connectors: Gmail, Google Calendar, and Google Sheets. Outlook Web runs in the bot's own browser, so it doesn't need a connector.

## Setup
1. Copy `code/` to `~/email-ledger/` on the bot's computer.
2. Fill in every `# CHANGE ME` value in the CONFIG blocks.
3. Smoke-test each script: run `python3 -m py_compile code/*.py`, then run it with `--help`, then do a dry run.
4. Check the Outlook Web selectors in `owa_cdp_extract.py`. They are best-effort guesses, so adjust them to match your Outlook tenant.

## Why it's token-efficient
The scripts pull complete message text and inbox lists out of Outlook Web as plain text and tables. Each routine then reads only threads that are new or reopened since the ledger last saw them, instead of taking screenshots or re-reading the whole inbox.
