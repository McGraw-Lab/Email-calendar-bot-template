# Routine: travel receipt routing (nightly step + Sunday search + monthly safety net)
**Schedule:** nightly inside the evening run; Sundays inside the Sunday sweep; monthly on the 1st at 20:00 your time (cron `0 20 1 * *`, `# CHANGE ME` zone).
**What it does / why it's token-efficient:** `receipt_intake.py` reads metadata the other routines already fetched, so normal days cost no extra mail calls (target: 0 on normal days, 1 Outlook search on Sundays, 1 Gmail search on the 1st).

Prompt (monthly safety net, 1st of the month):
Read-only, metadata only; no card numbers beyond the last 4.
1. ONE Gmail search: `label:travel-receipts after:<epoch of the 1st of the previous month>`. Save to a file, run `receipt_intake.py --gmail-pages <file>` (appends deduped lines to intake.jsonl).
2. Self-review: compare with that month's `outlook-receipts-*.txt` files and `intake.jsonl`. Note missed receipts and why, the extra calls made, and at most 2 proposed rule changes (a sender or regex to add).
3. Send the review (5 lines max) to the owner's primary channel.
Nightly and Sunday steps are described in the evening-catchup and sunday-week-ahead-sweep routines. Never forward, draft, delete, move or relabel mail for this routine.
