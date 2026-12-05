# Routine: Friday weekly sweep (8 PM)
**Schedule:** 19:45 your time on Fridays (cron `45 19 * * 5`, `# CHANGE ME` zone).
**What it does / why it's token-efficient:** the ledger is the record, so the weekly review needs no rescan of old mail.

Prompt:
Friday weekly sweep: catch up as in the morning run, then `ledger_core.py classify --mode weekly --since <since> --mark-surfaced --skip-category PERSONAL`. Report from the ledger: new items by tier, NEW/ASKED items older than 3 days, WAITING threads with no reply after 7+ days (draft nudges only if asked), and open focus-folder items. Do not rescan old mail. Then run the Gmail personal triage and receipt intake as in the evening run.
