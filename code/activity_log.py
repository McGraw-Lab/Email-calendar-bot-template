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
