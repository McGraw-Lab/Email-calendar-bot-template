#!/usr/bin/env python3
"""Routine entry point: extract an Outlook folder's messages in a date window into
ledger-ingest JSON (snippets only). Deterministic, ~0 LLM tokens.
Safety: mouse only (wheel + left click), no page.evaluate/keystrokes/cookies/storage;
unread rows skipped unless --allow-unread; aborts if any row's read state changes;
never ingests. Full bodies only in a temp
dir removed at exit unless --keep-bodies."""
import argparse, re, atexit, copy, fcntl, json, os, shutil, sys, tempfile, time
from datetime import datetime, timedelta
from pathlib import Path
HERE = Path(__file__).resolve().parent

# ============================== CONFIG ==============================
LEDGER_DIR = os.path.expanduser(os.environ.get("LEDGER_DIR", "~/email-ledger"))  # CHANGE ME: folder holding ledger_core.py
OWA_MAIL_BASE = "https://outlook.office.com/mail"   # CHANGE ME: your Outlook Web mail URL (no trailing slash)
CDP_PORT = 9222                                      # CHANGE ME: Chromium --remote-debugging-port (or pass --port)
FOCUS_FOLDER_DISPLAY = "@focus"                      # CHANGE ME: left-pane folder name of your 'must process' folder (lower-case)
DONE_CATEGORY_NAME = "done"                          # CHANGE ME: Outlook category meaning 'nothing pending' (must match ledger_core.DONE_CATEGORY)
# =====================================================================
sys.path.insert(0, str(HERE)); sys.path.insert(0, LEDGER_DIR)
import ledger_core as ledger, extract_bodies as eb
from owa_cdp_extract import CDP_HOST, OWA_RE, ROW, PANE_BODY, MEETING_BODY, SEL, txt, is_unread, find_owa

LOCK = HERE / "run_window.lock"
FOLDER_URL = {"inbox": OWA_MAIL_BASE + "/inbox", "sent": OWA_MAIL_BASE + "/sentitems"}

CAT_PREFIX = "Search for all messages with the category "
DT_TITLE_RE = re.compile(r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})\s*([AP]M)$")
EMAIL_TITLE_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

class Abort(Exception): pass

def open_folder(page, name):
    """Left-pane folder click (navigation only; no message state changes)."""
    page.locator(f'[role="treeitem"][data-folder-name="{name}"]').first.click(button="left", timeout=5000)
    page.locator(ROW).first.wait_for(timeout=20000); time.sleep(1.2); guard(page)

def parse_list_row(label, titles, buttons):
    """Pure: list-row facts from aria-label, element titles and button names (no DOM access)."""
    cats = [t[len(CAT_PREFIX):] for t in titles if t.startswith(CAT_PREFIX)]
    email = next((t for t in titles if EMAIL_TITLE_RE.match(t)), "")
    sent = ""
    for t in titles:
        m = DT_TITLE_RE.match(t.strip())
        if m:
            mo, d, y, h, mi, ap = m.groups(); h = int(h) % 12 + (12 if ap == "PM" else 0)
            sent = f"{int(y):04d}-{int(mo):02d}-{int(d):02d} {h:02d}:{mi}:00"; break
    flagged = "Unflag this message" in buttons or bool(re.search(r"\bFlagged\b", label))
    return {"categories": cats, "sender_email": email, "sent": sent, "flagged": flagged,
            "unread": "Mark as read" in buttons, "replied": bool(re.match(r"^(?:\w+\s)*?Replied\b", label))}

def read_focus(page, max_scrolls, asof):
    open_folder(page, FOCUS_FOLDER_DISPLAY)
    rows_out, seen, stale = [], set(), 0
    for _ in range(max_scrolls):
        rows = page.locator(ROW); n0 = len(seen)
        for i in range(rows.count()):
            r = rows.nth(i)
            try:
                cid = r.get_attribute("data-convid", timeout=1000); label = r.get_attribute("aria-label", timeout=1000) or ""
            except Exception: continue
            if not cid or cid in seen: continue
            seen.add(cid)
            titles = [e.get_attribute("title") or "" for e in r.locator("[title]").all()]
            buttons = [b.get_attribute("aria-label") or b.get_attribute("title") or "" for b in r.locator("button").all()]
            f = parse_list_row(label, titles, buttons)
            m = ledger.parse_aria_label(label, asof, "Inbox") or {}
            rows_out.append({"sender": m.get("sender") or f["sender_email"], "sender_email": f["sender_email"],
                             "to": "", "subject": m.get("subject") or "", "sent": f["sent"] or m.get("sent") or "",
                             "conversation_id": cid, "message_id": None, "from_me": False, "snippet": "",
                             "flagged": f["flagged"], "categories": f["categories"], "unread": f["unread"],
                             "replied": f["replied"], "folder_snapshot": "focus"})
        stale = stale + 1 if len(seen) == n0 else 0
        if stale >= 3: break
        n = page.locator(ROW).count()
        box = page.locator(ROW).nth(n // 2).bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 5); page.mouse.wheel(0, 600); time.sleep(0.7)
    return rows_out

def lock():
    fh = open(LOCK, "w")
    try: fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: sys.exit("another run_window holder is active; exiting")
    fh.write(f"{os.getpid()} {datetime.now().isoformat(timespec='seconds')}\n"); fh.flush()
    return fh

def guard(page):
    if not OWA_RE.match(page.url): raise Abort("left Outlook (sign-in/redirect?)")
    if "Request Too Long" in (page.title() or ""): raise Abort("Request Too Long")
    dlg = page.locator('[role="dialog"], [role="alertdialog"]')
    for k in range(min(dlg.count(), 5)):
        t = (dlg.nth(k).inner_text(timeout=1000) or "").lower()
        if any(w in t for w in ("read receipt", "sign in", "verify your identity", "duo")):
            raise Abort("blocking dialog: " + next(w for w in ("read receipt","sign in","verify your identity","duo") if w in t))

def read_row(page, row, max_body):
    rec = {}; t0 = time.monotonic()
    row.click(button="left", timeout=3000)
    page.locator(PANE_BODY).first.wait_for(timeout=8000)
    guard(page)
    rec.update({f: txt(page, s, f == "attachments") for f, s in SEL.items()})
    body = ""
    for _ in range(10):
        body = txt(page, PANE_BODY)
        if body: break
        body = txt(page, MEETING_BODY)
        if body: rec["body_source"] = "meeting"; break
        time.sleep(0.3)
    rec["body"] = body[:max_body]; rec["ms"] = int((time.monotonic() - t0) * 1000)
    return rec

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default=""); ap.add_argument("--until")
    ap.add_argument("--folder", choices=["inbox", "sent", "focus"], default="inbox")
    ap.add_argument("--out", required=True); ap.add_argument("--port", type=int, default=CDP_PORT)
    ap.add_argument("--allow-unread", action="store_true")
    ap.add_argument("--keep-bodies", action="store_true"); ap.add_argument("--max-reads", type=int, default=200)
    ap.add_argument("--max-scrolls", type=int, default=60); ap.add_argument("--chars", type=int, default=300)
    a = ap.parse_args()
    if a.folder == "focus":
        return main_focus(a)
    if not a.since: ap.error("--since is required for inbox/sent")
    _lk = lock(); t_start = time.monotonic(); started = datetime.now().isoformat(timespec="seconds")
    since = ledger.parse_window_arg(a.since)
    until = ledger.parse_window_arg(a.until, end=True) if a.until and a.until != "now" else datetime.now()
    # Date-only labels resolve to 00:00; compare such rows by day so they aren't dropped
    since_day = since.replace(hour=0, minute=0, second=0)
    asof = datetime.now()  # labels show time-only for today; resolve against real today
    tmp = Path(tempfile.mkdtemp(prefix="owa-bodies-", dir=HERE))
    if not a.keep_bodies: atexit.register(shutil.rmtree, tmp, True)
    raws, seen, summary = [], set(), {"started": started, "folder": a.folder, "since": a.since, "until": a.until,
                                       "read": 0, "skipped_unread": 0, "out_of_window": 0, "errors": []}
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as pw:
            page = find_owa(pw.chromium.connect_over_cdp(f"http://{CDP_HOST}:{a.port}"))
            if True:  # always reload folder so the list starts at the top
                page.goto(FOLDER_URL[a.folder]); page.locator(ROW).first.wait_for(timeout=20000)
            guard(page)
            past = False
            unparsed_labels = set()
            for _ in range(a.max_scrolls):
                rows = page.locator(ROW)
                snap = []
                for i in range(rows.count()):
                    try: snap.append((rows.nth(i).get_attribute("data-convid", timeout=1000), rows.nth(i).get_attribute("aria-label", timeout=1000) or ""))
                    except Exception: pass
                for cid, label in snap:
                    r = page.locator(f'{ROW}[data-convid="{cid}"]').first
                    if not cid or cid in seen: continue
                    m = ledger.parse_aria_label(label, asof, "Sent" if a.folder == "sent" else "Inbox")
                    if not m:
                        dm = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})\s*$", label.strip())
                        if not dm:
                            # do not mark cid seen: another row of the same conversation may parse (e.g. FW + RE)
                            if label not in unparsed_labels:
                                unparsed_labels.add(label); summary["unparsed"] = summary.get("unparsed", 0) + 1
                            continue
                        m = {"sent": f"{int(dm[3]):04d}-{int(dm[1]):02d}-{int(dm[2]):02d} 00:00"}
                    sent = datetime.strptime(m["sent"][:16], "%Y-%m-%d %H:%M")
                    seen.add(cid)
                    if os.environ.get("RW_DEBUG"): print("dbg", m["sent"], label.split()[-3:-2] if False else "", file=sys.stderr)
                    date_only = sent.hour == 0 and sent.minute == 0
                    if sent < (since_day if date_only else since):
                        if sent < since_day: past = True
                        summary["out_of_window"] += 1; continue
                    if sent > until: summary["out_of_window"] += 1; continue
                    rec = {"label": label, "convid": cid, "was_unread": is_unread(label)}
                    if rec["was_unread"] and not a.allow_unread:
                        rec["skipped"] = "unread"; summary["skipped_unread"] += 1; raws.append(rec); continue
                    if summary["read"] >= a.max_reads: past = True; break
                    try:
                        rec.update(read_row(page, r, 20000))
                    except Abort:
                        raise
                    except Exception as e:
                        summary["errors_row"] = summary.get("errors_row", 0) + 1; seen.discard(cid); continue
                    after = page.locator(f'{ROW}[data-convid="{cid}"]').first.get_attribute("aria-label") or ""
                    rec["unread_after"] = is_unread(after); rec["restored_unread"] = rec["unread_after"] == rec["was_unread"]
                    raws.append(rec); summary["read"] += 1
                    if rec["unread_after"] != rec["was_unread"]:
                        raise Abort(f"read state changed on a row (was_unread={rec['was_unread']}); auto-mark-as-read may be ON")
                if past: break
                n = page.locator(ROW).count()
                if not n: break
                box = page.locator(ROW).nth(n // 2).bounding_box()
                page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 5)
                page.mouse.wheel(0, 600); time.sleep(0.8)
    except Abort as e:
        summary["errors"].append(str(e))
    except Exception as e:
        summary["errors"].append(f"{type(e).__name__}: {str(e).splitlines()[0][:120]}")
    (tmp / "raw.json").write_text(json.dumps(raws, indent=2))
    out, warns = [], []
    for r in raws:
        m, w = eb.convert(r, asof, a.folder, a.chars)
        if m: out.append(m)
        if w: warns.append(list(w))
    # Final time filter on resolved sent (pane time beats label); keep date-only rows of boundary day
    kept = []
    for m in out:
        dt = ledger.parse_sent_dt(m.get("sent") or "")
        if dt is None: kept.append(m); continue
        lo = since_day if m.get("_sent_date_only") else since
        if lo <= dt <= until: kept.append(m)
        else: summary["out_of_window"] += 1
    out = kept
    summary["window"] = {"since": since.isoformat(timespec="minutes"), "until": until.isoformat(timespec="minutes")}
    summary["ledger_ingest"] = "NOT performed by this script; run ledger_core.py ingest on --out (its printed counts are authoritative)"
    Path(a.out).write_text(json.dumps(out, indent=2))
    summary.update({"rows_in_window_written": len(out), "warnings": warns, "seconds": round(time.monotonic() - t_start, 1),
                    "bodies_kept": str(tmp) if a.keep_bodies else None})
    print(json.dumps(summary, indent=2))
    sys.exit(1 if summary["errors"] else 0)

def main_focus(a):
    """Whole-folder list snapshot (no window, no message opens). Returns tab to Inbox via left pane."""
    _lk = lock(); t0 = time.monotonic(); summary = {"started": datetime.now().isoformat(timespec="seconds"),
                                                     "folder": "focus", "errors": []}
    rows = []
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as pw:
            page = find_owa(pw.chromium.connect_over_cdp(f"http://{CDP_HOST}:{a.port}"))
            guard(page)
            try:
                rows = read_focus(page, a.max_scrolls, datetime.now())
            finally:
                try: open_folder(page, "inbox"); summary["returned_to"] = "inbox"
                except Exception as e: summary["errors"].append(f"return to inbox failed: {str(e).splitlines()[0][:100]}")
    except Abort as e:
        summary["errors"].append(str(e))
    except Exception as e:
        summary["errors"].append(f"{type(e).__name__}: {str(e).splitlines()[0][:120]}")
    Path(a.out).write_text(json.dumps(rows, indent=2))
    summary.update({"rows": len(rows), "flagged": sum(r["flagged"] for r in rows),
                    "done_category": sum(any(c.casefold() == DONE_CATEGORY_NAME.casefold() for c in r["categories"]) for r in rows),
                    "with_categories": sum(bool(r["categories"]) for r in rows),
                    "category_counts": {c: sum(c in r["categories"] for r in rows) for c in sorted({c for r in rows for c in r["categories"]})},
                    "missing_sent": sum(not r["sent"] for r in rows),
                    "ledger_ingest": "NOT performed; run ledger_core.py ingest on --out",
                    "seconds": round(time.monotonic() - t0, 1)})
    print(json.dumps(summary, indent=2))
    sys.exit(1 if summary["errors"] or not rows else 0)

if __name__ == "__main__":
    main()
