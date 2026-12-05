# Shared activity log and Drive filing

**What it does / why it's token-efficient:** every assistant appends one short row per meaningful action (what, who, where the output lives) to a Google Sheet plus a local backup file, so any assistant can check "what was already done" with one cheap lookup instead of re-deriving it from chat history.

> **Starting code, not a finished product.** Save it on **your own computer**, run it yourself, and revise it.

**Save to:** `~/activity-log/activity_log.py` (log file `~/activity-log/activity-log.jsonl`).

## Where things are (set these up once)
- A Drive folder (id in `DRIVE_ROOT_FOLDER_ID`) with sub-folders: `00_Index` (the log Sheet), `Projects/<project>` (finished or reviewable artifacts), `Bots/<assistant name>` (scratch and hand-off notes), `_Inbox` (unfiled), `_Archive` (superseded versions). Keep ids in one small JSON file; never guess an id.
- A Google Sheet whose first tab is named `Log` with this header in A1:M1: `entry_id, timestamp, bot, action, project, summary, artifact_title, artifact_link, other_location, status, needs_owner, related_entry, notes`. Put its id in `SHEET_ID`.
- Connectors: Google Drive (create/upload/move/search) and Google Sheets (append rows). Drive cannot edit an existing file's contents, so always append to the log through Sheets.

## Filing an artifact
1. Pick the project folder (else `_Inbox`). Name the file `YYYY-MM-DD_<project>_<what>_v<N>.<ext>`; include `DRAFT` if it waits on the owner.
2. Upload with the Drive create-file tool and the folder as parent. Keep the original format when needed (e.g. .docx for a form upload).
3. Never overwrite or trash: upload the next version and move the old one to `_Archive`.

## Logging (after you create or revise an artifact, draft an email/message, hand off work, need or record a decision, or confirm something the owner submitted; not for reads, searches or failed attempts)
```bash
python3 activity_log.py add --bot cos --action drafted-email --project "Grant X" --summary "Drafted reply to ..." \
    --other-location "Outlook Drafts" --status "awaiting owner" --needs-owner Y        # writes a JSONL line, synced:false
python3 activity_log.py pending        # JSON with "values" (rows of 13 columns) ready for the Sheets append tool, range Log!A:M
# append 'values' with the Sheets connector's append-values tool (spreadsheetId = SHEET_ID, range Log!A:M), then:
python3 activity_log.py mark-synced <entry_id> [<entry_id> ...]
```
- `action`: created, revised, filed, drafted-email, handoff, decision-needed, decision-made, submitted-by-owner, note. `status`: draft, awaiting owner, submitted, done, superseded. `summary`: one plain sentence.
- Rows are only ever added. To correct one, add a new row with `--related-entry`.
- If the Sheet append fails, the line stays `synced:false`; tell the owner (or the coordinating assistant), and re-run `pending` later: it backfills automatically.

## Guardrails
No patient/customer-identifiable data and no passwords, tokens or MFA codes in Drive or the log. Filing a file or writing a row is never permission to send, submit or share; drafts-only rules still apply. Do not share Drive files unless the owner explicitly asks.

## Code
### `activity_log.py`
```python
#!/usr/bin/env python3
"""Append-only activity log: local JSONL backup + rows ready to append to a Google Sheet (range Log!A:M).
  add --bot cos --action created --summary "..." [--project P --artifact-title T --artifact-link URL --other-location L
      --status draft --needs-owner N --related-entry ID --notes N]   -> writes a JSONL line (synced:false), prints the row
  pending            -> prints {"values": [[13 cols], ...], "entry_ids": [...]}: pass 'values' to your Sheets connector's append call
  mark-synced ID...  -> sets synced:true for those entry ids after the Sheets append succeeded
The script never talks to Google. The agent does the append through the Sheets connector, then runs mark-synced."""
import argparse, fcntl, json, os, sys
from datetime import datetime

# ============================== CONFIG ==============================
LOG_PATH = os.path.expanduser("~/activity-log/activity-log.jsonl")   # CHANGE ME
SHEET_ID = "YOUR_LOG_SHEET_ID"        # CHANGE ME: shown in 'pending' output as a reminder; the agent passes it to the Sheets tool
SHEET_RANGE = "Log!A:M"               # CHANGE ME if you rename the tab
DRIVE_ROOT_FOLDER_ID = "YOUR_DRIVE_FOLDER_ID"   # CHANGE ME: shared folder that holds the Sheet and filed artifacts
# =====================================================================
COLS = ["entry_id", "timestamp_ct", "bot", "action", "project", "summary", "artifact_title", "artifact_link",
        "other_location", "status", "needs_owner", "related_entry", "notes"]
ACTIONS = {"created", "revised", "filed", "drafted-email", "handoff", "decision-needed", "decision-made", "submitted-by-owner", "note"}

def read():
    if not os.path.exists(LOG_PATH): return []
    return [json.loads(l) for l in open(LOG_PATH) if l.strip()]

def write(rows):
    tmp = LOG_PATH + ".tmp"
    with open(tmp, "w") as f: f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    os.replace(tmp, LOG_PATH)

def locked(fn):
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    with open(LOG_PATH + ".lock", "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX); return fn()

def cmd_add(a):
    if a.action not in ACTIONS: sys.exit(f"action must be one of {sorted(ACTIONS)}")
    now = datetime.now().astimezone()
    def go():
        rows = read(); eid = f"{now:%Y%m%d-%H%M%S}-{a.bot}"
        while any(r["entry_id"] == eid for r in rows): eid += "x"
        r = {"entry_id": eid, "timestamp_ct": now.isoformat(timespec="seconds"), "bot": a.bot, "action": a.action, "project": a.project, "summary": a.summary,
             "artifact_title": a.artifact_title, "artifact_link": a.artifact_link, "other_location": a.other_location, "status": a.status,
             "needs_owner": a.needs_owner, "related_entry": a.related_entry, "notes": a.notes, "synced": False}
        write(rows + [r]); return r
    r = locked(go); print(json.dumps({"entry_id": r["entry_id"], "values": [[r.get(c, "") for c in COLS]]}))

def cmd_pending(a):
    rows = [r for r in read() if not r.get("synced")]
    print(json.dumps({"sheet_id": SHEET_ID, "range": SHEET_RANGE, "entry_ids": [r["entry_id"] for r in rows], "values": [[r.get(c, "") for c in COLS] for r in rows]}))

def cmd_mark(a):
    def go():
        rows = read(); n = 0
        for r in rows:
            if r["entry_id"] in a.ids and not r.get("synced"): r["synced"] = True; n += 1
        write(rows); return n
    print(f"marked {locked(go)} synced")

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("add"); s.set_defaults(f=cmd_add)
    for k, req in (("bot", True), ("action", True), ("summary", True)): s.add_argument("--" + k, required=req)
    for k in ("project", "artifact-title", "artifact-link", "other-location", "needs-owner", "related-entry", "notes"): s.add_argument("--" + k, default="")
    s.add_argument("--status", default="done")
    sub.add_parser("pending").set_defaults(f=cmd_pending)
    m = sub.add_parser("mark-synced"); m.add_argument("ids", nargs="+"); m.set_defaults(f=cmd_mark)
    a = p.parse_args(); a.f(a)
```
