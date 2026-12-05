#!/usr/bin/env python3
"""Print the ledger as a Sheets-ready JSON payload: {"spreadsheetId","range","values"} (header row + one row per thread).
The agent then calls its Google Sheets connector: clear_range on the 'Ledger' tab, then write_range at Ledger!A1 with 'values'.
This script makes no network calls. Metadata only (no bodies). Keep the Sheet private to the owner."""
import csv, io, json, os, subprocess, sys

# ============================== CONFIG ==============================
SHEET_ID = "YOUR_SHEET_ID"      # CHANGE ME: the Google Sheet id (the long string in its URL)
TAB = "Ledger"                  # CHANGE ME if you name the tab differently
LEDGER_CORE = os.path.expanduser("~/email-ledger/ledger_core.py")   # CHANGE ME
# =====================================================================
tsv = subprocess.run([sys.executable, LEDGER_CORE, "export-sheet-values"], capture_output=True, text=True, check=True).stdout
rows = list(csv.reader(io.StringIO(tsv), delimiter="\t"))
print(json.dumps({"spreadsheetId": SHEET_ID, "range": f"{TAB}!A1", "clear_range": f"{TAB}!A:U", "rows": len(rows) - 1, "values": rows}))
