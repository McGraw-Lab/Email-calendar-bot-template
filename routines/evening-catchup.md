# Routine: evening catch-up (Mon-Thu and Sat, 8 PM)
**Schedule:** 19:45 your time (cron `45 19 * * 1-4,6`, `# CHANGE ME` zone).
**What it does / why it's token-efficient:** same script-driven pass as the morning, reporting only what is new since morning; Gmail and receipt steps reuse their scripts and add no mail reads of their own.

Prompt:
Evening triage. Same as the morning routine (relaunch check, preconditions, script reads Sent > Inbox > focus, ingest, tiers, focus section, `record-run`, staleness warning), except: `classify --mode evening ...`, report only new or reopened items plus the focus folder, and do NOT re-ask old questions. Use one Outlook tab.
Parked items: forwarded or non-urgent emails are handled here by default. Read `~/email-ledger/parked.md`, include unraised entries as "Parked for tonight", then mark them raised with the date.
Then personal Gmail: run the *gmail-personal-triage* skill with the Gmail connector only (labels and archives junk and reading; never trash, spam, send, draft or delete). Add a "Personal (Gmail)" section of at most ~10 lines. Run Gmail even if Outlook fails.
Then travel-receipt intake: `receipt_intake.py --gmail-run <tonight's gmail run json>` (no mail calls; appends deduped metadata to intake.jsonl). Report only when a booked trip shows a cancellation or refund, or a receipt cannot be classified.
