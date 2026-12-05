# Routine: mirror the ledger to a Google Sheet (daily, 9 PM)
**Schedule:** daily 21:00 your time (cron `0 21 * * *`, `# CHANGE ME` zone). Optional.
**What it does / why it's token-efficient:** a script prints the whole ledger as a Sheets payload; the model only forwards it to the Sheets connector.

Prompt:
Run `python3 ~/email-ledger/ledger_mirror_values.py`, then with the Google Sheets connector clear `Ledger!A:U` and write the printed `values` at `Ledger!A1` of the Sheet in `SHEET_ID`. Keep the Sheet owner-only; metadata only. Stay quiet on success; report a failure in one line.
