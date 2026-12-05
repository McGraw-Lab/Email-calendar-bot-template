# Routine: Sunday week-ahead sweep (8 PM)
**Schedule:** 19:45 your time on Sundays (cron `45 19 * * 0`, `# CHANGE ME` zone).
**What it does / why it's token-efficient:** combines the weekly ledger sweep, a calendar summary and the weekly maintenance steps into one run, with each step script-driven.

Prompt:
Sunday combined run:
1. Weekly ledger sweep as on Friday.
2. Summary of the coming week (Mon-Sun) from the work calendars: events, conflicts, deadlines, travel. On the first Sunday of the month, also the month ahead.
3. Gmail personal triage, including its Sunday steps: refresh known senders (`build_known.py`) and sample 10 junk-archived subjects for false positives.
4. Receipt intake: (a) the nightly `--gmail-run` intake as usual; (b) ONE Outlook search across all folders for your travel vendors (airline, hotel, rideshare, conference-housing domains; the list in `receipt_intake.py` CONFIG) AND (receipt OR eTicket OR folio OR confirmation) AND received >= 8 days ago. Read only the result list (date | sender | subject | message_id), save it to `outlook-receipts-YYYYMMDD.txt`, run `receipt_intake.py --outlook-list <file>`. On a sign-in prompt, skip and note it.
