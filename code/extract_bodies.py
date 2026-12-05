#!/usr/bin/env python3
"""Turn raw reading-pane captures (owa_cdp_extract.py read) into ledger ingest JSON.
Offline; never touches Outlook. Snippet only (quoted thread stripped, redacted, truncated)."""
import argparse, json, os, re, sys
from datetime import datetime

# ============================== CONFIG ==============================
LEDGER_DIR = os.path.expanduser(os.environ.get("LEDGER_DIR", "~/email-ledger"))  # CHANGE ME: folder holding ledger_core.py
OWNER_DISPLAY_NAME = "Doe, Jane"          # CHANGE ME: your name exactly as OWA shows it in the From/To lists
OWNER_EMAILS = ("you@example.edu",)       # CHANGE ME: all your addresses, lower-case
REDACT = [re.compile(r"\bMRN[:#\s]*\d{5,}\b", re.I),            # CHANGE ME: add patterns that must never reach the ledger
          re.compile(r"\b\d{1,2}/\d{1,2}/(19|20)\d{2}\b")]       # (record numbers, dates of birth, ...)
# =====================================================================
sys.path.insert(0, LEDGER_DIR)
import ledger_core as ledger
QUOTE = re.compile(r"^\s*(From:\s|-{2,}\s*Original Message|_{5,}\s*$|On .{3,200}wrote:\s*$|>)", re.I | re.M)
PANE_SENT = re.compile(r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2})\s*([AP]M)", re.I)

def strip_quoted(body: str) -> str:
    m = QUOTE.search(body or "")
    return (body[: m.start()] if m else body or "")

def clean(body: str, n: int) -> str:
    t = re.sub(r"\s+", " ", strip_quoted(body)).strip()
    for p in REDACT:
        t = p.sub("[redacted]", t)
    return t[:n]

def pane_sent(s: str):
    m = PANE_SENT.search(s or "")
    if not m: return None
    return datetime.strptime(" ".join(m.groups()).upper(), "%m/%d/%Y %I:%M %p").strftime("%Y-%m-%d %H:%M:00")

def tidy(s: str) -> str:
    s = re.sub(r"^\s*(To|Cc|From):\s*", "", s or "", flags=re.I)
    return re.sub(r"\s*;\s*", "; ", re.sub(r"\s+", " ", s)).strip(" ;")

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

def split_from(frm: str):
    """'Name <a@b>' -> (Name, a@b); 'a@b' -> ('', a@b); multiple entries -> first only."""
    frm = (frm or "").split(";")[0].strip()
    em = EMAIL_RE.search(frm)
    email = em.group(0) if em else ""
    name = re.sub(r"<[^>]*>|\(.*?\)", "", frm).replace(email, "").strip(" ,<>\"'") if frm else ""
    return name, email

def convert(rec: dict, asof: datetime, folder: str, chars: int = 300):
    if rec.get("skipped"): return None, None
    m = ledger.parse_aria_label(rec.get("label", ""), asof, "Sent" if folder == "sent" else "Inbox")
    lab_date = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})\s*$", (rec.get("label") or "").strip())
    fallback_sent = pane_sent(rec.get("sent")) or (
        f"{int(lab_date[3]):04d}-{int(lab_date[1]):02d}-{int(lab_date[2]):02d} 00:00:00" if lab_date else None)
    if not m and fallback_sent and rec.get("subject"):
        flags, _ = ledger.strip_state_prefixes(rec.get("label", ""))
        m = {"sender": "", "to": "", "subject": rec["subject"], "sent": fallback_sent, "_sent_date_only": not pane_sent(rec.get("sent")),
             "conversation_id": None, "message_id": None, "from_me": False, "_flags": flags}
    if not m:
        return None, ("unparsed", "label/pane")
    m = dict(m)
    frm0 = tidy(rec.get("from"))
    _n, _e = split_from(frm0)
    from_me = folder == "sent" or _e.lower() in OWNER_EMAILS or ledger.is_owner(_n)
    m["from_me"] = from_me
    frm, to, cc = tidy(rec.get("from")), tidy(rec.get("to")), tidy(rec.get("cc"))
    name, email = split_from(frm)
    label_sender = (m.get("sender") or "").strip()
    if from_me:
        m["sender"] = OWNER_DISPLAY_NAME if folder == "sent" else (name or label_sender or OWNER_DISPLAY_NAME)
        m["to"] = to or m.get("to", "") or ""
    else:
        # sender = From header display name only; never recipients. The pane's
        # From selector can return a bare address, so prefer the list label's name.
        m["sender"] = name or label_sender or email
        m["to"] = to
    m["cc"] = cc
    m["sender_email"] = email
    m["sent"] = pane_sent(rec.get("sent")) or m["sent"]
    if rec.get("subject"): m["subject"] = rec["subject"].strip()
    m["conversation_id"] = rec.get("convid") or None
    m["snippet"] = clean(rec.get("body", ""), chars)
    warn = ("NOT_RESTORED_UNREAD", rec.get("label", "")[:60]) if rec.get("was_unread") and not rec.get("restored_unread") else None
    return m, warn

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("raw"); ap.add_argument("out")
    ap.add_argument("--asof", required=True)
    ap.add_argument("--folder", choices=["inbox", "sent"], required=True)
    ap.add_argument("--chars", type=int, default=300)
    a = ap.parse_args()
    asof = datetime.strptime(a.asof, "%Y-%m-%d")
    out, warns = [], []
    for r in json.load(open(a.raw)):
        m, w = convert(r, asof, a.folder, a.chars)
        if m: out.append(m)
        if w: warns.append(w)
    json.dump(out, open(a.out, "w"), indent=2)
    for w in warns: print("WARN", *w, file=sys.stderr)
    print(f"{len(out)} rows -> {a.out}; {len(warns)} warnings")

if __name__ == "__main__":
    main()
