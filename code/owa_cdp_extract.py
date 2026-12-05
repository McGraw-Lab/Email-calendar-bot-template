#!/usr/bin/env python3
"""Deterministic Outlook-Web (OWA) reading-pane extractor over Chrome DevTools Protocol (CDP).
Read-only: no cookies/tokens/storage access, no page.evaluate, no keyboard input; only locator reads
+ single left-clicks on list rows. SELECTORS ARE BEST-EFFORT: OWA's DOM changes often, so verify with
`list` and one `read` on your own mailbox before trusting a run, and fix SEL below if fields come back empty.
Requires: pip install playwright (no browser download needed: it attaches to YOUR running Chromium).

Modes:
  identify            GET /json/list on given ports -> print tab titles+URLs only (no attach)
  list                attach, dump first N row aria-labels (no clicks)
  read                click already-read rows only (unread skipped unless --allow-unread),
                      record read state before/after, timing, write raw JSON
"""
import argparse, json, re, sys, time, urllib.request
from pathlib import Path

# ============================== CONFIG ==============================
# Regex for YOUR Outlook Web mail URL (the tab must be signed in already; this script never signs in).
OWA_RE = re.compile(r"^https://outlook\.(office|office365|live|cloud)\.(com|microsoft)/mail")  # CHANGE ME if your OWA host differs
CDP_HOST = "127.0.0.1"  # CHANGE ME only if Chromium runs elsewhere (keep it local: the CDP port is full browser control)
DEFAULT_OUT = "tmp/raw.json"  # CHANGE ME (raw captures hold full bodies: keep them in a private temp dir)
# =====================================================================
ROW = '[role="option"]'
PANE_BODY = '[aria-label="Message body"], [role="document"]'
# Meeting requests/responses render the note outside "Message body"; best-effort, verify live
MEETING_BODY = '[role="main"] [data-testid*="Meeting" i], [role="main"] [aria-label*="meeting" i] [dir]'
SEL = {  # best-effort; verify on first live list/read, OWA DOM changes often
    "subject": '[role="main"] [role="heading"]',
    "from": '[role="main"] [aria-label^="From"], [role="main"] span[title*="@"]',
    "to": '[role="main"] [aria-label^="To"]',
    "cc": '[role="main"] [aria-label^="Cc"]',
    "sent": '[role="main"] [data-testid="SentReceivedSavedTime"]',
    "attachments": '[role="main"] [aria-label*="attachment" i] [title]',
}

def identify(ports):
    for p in ports:
        try:
            tabs = json.load(urllib.request.urlopen(f"http://{CDP_HOST}:{p}/json/list", timeout=3))
        except Exception as e:
            print(f"{p}\tERROR {e}"); continue
        for t in tabs:
            if t.get("type") == "page":
                u = t.get("url", "")
                print(f"{p}\t{'OWA' if OWA_RE.match(u) else '-'}\t{t.get('title','')[:60]}\t{u.split('?')[0][:80]}")

def is_unread(label): return bool(label) and label.lstrip().lower().startswith("unread")

def txt(page, sel, many=False):
    loc = page.locator(sel)
    try:
        if many:
            return [a for a in (loc.nth(i).get_attribute("title") for i in range(min(loc.count(), 20))) if a]
        return loc.first.inner_text(timeout=1500).strip() if loc.count() else ""
    except Exception:
        return ""

def find_owa(browser):
    pages = [pg for c in browser.contexts for pg in c.pages if OWA_RE.match(pg.url)]
    if len(pages) != 1:
        sys.exit(f"expected exactly 1 OWA tab, found {len(pages)}; aborting")
    return pages[0]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["identify", "list", "read"])
    ap.add_argument("--port", type=int, action="append", required=True, help="Chromium --remote-debugging-port (your CDP port)")
    ap.add_argument("-n", type=int, default=5)
    ap.add_argument("--max-reads", type=int, default=0, help="stop after this many clicked rows (0 = no cap)")
    ap.add_argument("--allow-unread", action="store_true")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--restore-selection", action="store_true",
                    help="re-click the row that was selected before the run (by data-convid); no keystrokes")
    ap.add_argument("--max-body", type=int, default=4000)
    a = ap.parse_args()
    if a.mode == "identify":
        return identify(a.port)
    if len(a.port) != 1:
        sys.exit("list/read need exactly one --port")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(f"http://{CDP_HOST}:{a.port[0]}")
        page = find_owa(b)
        rows = page.locator(ROW)
        k = min(rows.count(), a.n)
        if a.mode == "list":
            for i in range(k):
                r = rows.nth(i)
                print(json.dumps({"i": i, "label": r.get_attribute("aria-label"),
                                  "convid": r.get_attribute("data-convid"),
                                  "itemid": r.get_attribute("data-item-id") or r.get_attribute("id")}))
            return  # no b.close(): never close the user's browser
        out = []
        prev = page.locator(ROW + '[aria-selected="true"]')
        prev_convid = prev.first.get_attribute("data-convid") if prev.count() else None
        for i in range(k):
            r = rows.nth(i)
            label = r.get_attribute("aria-label") or ""
            rec = {"i": i, "label": label, "was_unread": is_unread(label),
                   "convid": r.get_attribute("data-convid")}
            if rec["was_unread"] and not a.allow_unread:
                rec["skipped"] = "unread"; out.append(rec); continue
            if a.max_reads and sum(1 for o in out if "ms" in o) >= a.max_reads:
                break
            t0 = time.monotonic()
            r.click(button="left", modifiers=[], timeout=3000)  # single click, no keys
            page.locator(PANE_BODY).first.wait_for(timeout=8000)
            rec.update({f: txt(page, s, f == "attachments") for f, s in SEL.items()})
            body = ""
            for _ in range(10):  # body renders after header; poll up to ~3s
                body = txt(page, PANE_BODY)
                if body: break
                body = txt(page, MEETING_BODY)
                if body: rec["body_source"] = "meeting"; break
                time.sleep(0.3)
            rec["body"] = body[: a.max_body]
            for f in ("to", "cc"):
                rec[f] = re.sub(r"^(To|Cc):\s*", "", rec[f]).replace("\n", " ").strip()
            rec["ms"] = int((time.monotonic() - t0) * 1000)
            rec["label_after"] = rows.nth(i).get_attribute("aria-label") or ""
            rec["unread_after"] = is_unread(rec["label_after"])
            rec["restored_unread"] = (not rec["was_unread"]) or rec["unread_after"]
            if rec["was_unread"] and not rec["unread_after"]:
                print(f"WARN row {i} was unread and is now read; needs manual Mark as unread", file=sys.stderr)
            out.append(rec)
        if a.restore_selection:
            if prev_convid:
                tgt = page.locator(f'{ROW}[data-convid="{prev_convid}"]')
                if tgt.count() and not is_unread(tgt.first.get_attribute("aria-label") or ""):
                    tgt.first.click(button="left", timeout=3000); print("selection restored", file=sys.stderr)
                else:
                    print("WARN previous selection not restorable (gone or unread)", file=sys.stderr)
            else:
                print("NOTE nothing was selected before; deselect needs Esc (keystroke) - left selected", file=sys.stderr)
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        json.dump(out, open(a.out, "w"), indent=2)
        print(f"wrote {len(out)} records -> {a.out}")

if __name__ == "__main__":
    main()
