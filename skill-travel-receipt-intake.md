# Travel receipt intake (metadata-only, mail-call-free)

**What it does / why it's token-efficient:** a script scans already-fetched mail metadata (Gmail triage run files, saved search results, or a one-line-per-message Outlook search list) for airline, hotel, rideshare, card-alert and conference receipts and appends deduped metadata lines to `intake.jsonl`; it makes no mail calls and reads no bodies, so it adds zero tokens on normal days.

> **Starting code, not a finished product.** Save it on **your own computer**, run it yourself, and revise the vendor rules to match where YOU travel and shop.

**Save to:** `~/receipt-intake/receipt_intake.py` (output `~/receipt-intake/intake.jsonl`).

## Setup
Edit the CONFIG block: `LOCAL_TZ`, `TZ_LABEL`, `DEFAULT_INTAKE`, and the vendor lists `RIDESHARE_DOMAINS`, `AIR_DOMAINS`, `HOTEL_DOMAINS`, `CARD_ALERT_DOMAINS` (+ the subject wording in `CARD_SUBJ`, which matches "You made a $X transaction with <merchant>"), `REG_POSTER_HINT` (conference registration, housing, poster printing) and `REG_REF_RE`. Candidate selection happens in `classify()`; `NOISE_SUBJ` drops marketing.

## How to use
```bash
python3 receipt_intake.py --gmail-run ~/email-ledger/gmail/runs/gmail-YYYYMMDD.json          # nightly, after Gmail classify
python3 receipt_intake.py --gmail-pages 'raw/search-*.txt'                                    # monthly safety-net search results
python3 receipt_intake.py --outlook-list ~/receipt-intake/outlook-receipts-YYYYMMDD.txt       # weekly Outlook list
python3 receipt_intake.py --gmail-run FILE --dry-run                                          # preview
```
- Outlook list: one line per message, `date | sender | subject | message_id`. Always include the message id so reruns dedupe. If the dates are local time, append your `TZ_LABEL` (e.g. `2026-12-03 10:00 CT`); a bare timestamp is read as UTC.
- Weekly Outlook search (one search, read only the result list, never open bodies): `(from:vendor1 OR from:vendor2 ...) AND (receipt OR eTicket OR folio OR confirmation) AND received>=<8 days ago>`. Skip it quietly if Outlook asks for sign-in.
- Monthly safety net (1st of month): one Gmail search `label:travel-receipts after:<epoch of the 1st of last month>` saved to a file, then `--gmail-pages`. Also compare with `intake.jsonl` and note receipts that were missed and why (propose at most 2 rule changes).
- `intake.jsonl` fields: `intake_id, source, message_id, received_ct, expense_date, date_basis, sender, subject, category (flight|hotel|ground|registration_or_poster), doc_kind (vendor_receipt|card_alert|confirmation_only), amount_in_subject, booking_ref, added_by, added_ct`. Matching receipts to trips or reimbursements is a separate step.
- Read-only on mail; metadata only; never store card numbers beyond the last 4. Report only a cancellation/refund on a booked trip or a receipt that cannot be classified.

## Code
### `receipt_intake.py`
```python
#!/usr/bin/env python3
"""Append metadata-only travel-receipt lines to intake.jsonl (dedupes on (source, message_id)).
Modes (combine freely):
  --gmail-run PATH...      classified Gmail triage run JSON (gmail_triage.py classify --out ...)
  --gmail-pages PATH...    Gmail search_emails envelope files (globs ok)
  --outlook-list PATH...   Outlook result lists: JSON/JSONL (keys sender|from, subject, date|received_ct, message_id|id)
                           or text lines 'date | sender | subject | message_id' (tab or pipe; header optional; a stable
                           id is hashed when message_id is missing so reruns still dedupe)
No mail calls, no bodies, no card numbers. It does not match receipts to trips/events: a downstream process does that."""
from __future__ import annotations

import argparse
import fcntl
import glob
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# ============================== CONFIG (edit all CHANGE ME) ==============================
LOCAL_TZ = ZoneInfo("America/Chicago")   # CHANGE ME: your IANA time zone
TZ_LABEL = "CT"                          # CHANGE ME: label stored after times
DEFAULT_INTAKE = Path("~/receipt-intake/intake.jsonl").expanduser()   # CHANGE ME
RIDESHARE_DOMAINS = re.compile(r"(?i)(^|\.)(lyftmail\.com|lyft\.com|uber\.com|curb\.com|free-now\.com)$")           # CHANGE ME
AIR_DOMAINS = re.compile(r"(?i)(^|\.)(united\.com|delta\.com|aa\.com|southwest\.com|alaskaair\.com|jetblue\.com)$")  # CHANGE ME
HOTEL_DOMAINS = re.compile(r"(?i)(^|\.)(hilton\.com|marriott\.com|hyatt\.com)$")                                      # CHANGE ME
CARD_ALERT_DOMAINS = re.compile(r"(?i)(^|\.)(bank\.example\.com)$")   # CHANGE ME: your card issuer's alert sender domain
REG_POSTER_HINT = re.compile(r"(?i)(conference\.example\.org|housing-vendor\.example\.com|fedex\.com|fedexoffice|staples\.com|staples)")  # CHANGE ME
REG_REF_RE = re.compile(r"(?i)\{CONF\d+:(\d+)\}")   # CHANGE ME: registration reference embedded in subjects, or delete
# =========================================================================================
MARKETING_DOMAIN = re.compile(r"(?i)(marketing\.|enews\.|mail\.marketing)")
RIDESHARE_SUBJ = re.compile(
    r"(?i)(your ride with|trip with|ride receipt|(?<!confirm your )receipt)"
)
AIR_HOTEL_SUBJ = re.compile(
    r"(?i)(e-?ticket|receipt|booking confirmation|folio|cancellation|refund)"
)
REG_POSTER_SUBJ = re.compile(r"(?i)(receipt|confirm(?:ation|ed)|reservation|order)")
CARD_SUBJ = re.compile(
    r"(?i)you made an? \$([\d,]+\.\d{2}) transaction with (.+)$"
)
CARD_GROUND = re.compile(r"(?i)(lyft|uber|curb|freenow|taxi)")
CARD_AIR = re.compile(r"(?i)(united|delta|american air|southwest|alaska air|jetblue|airline)")
CARD_HOTEL = re.compile(r"(?i)(hotel|hilton|marriott|hyatt|sheraton|westin|ihg)")
NOISE_SUBJ = re.compile(
    r"(?i)(confirm your email|what to know about your trip|upgrade your stay|"
    r"upgrade your\b|% off|parking credit|holiday parking advisory|"
    r"subscription invoice|account statement is available|"
    r"exclusive card benefits|bonus miles|bonus points)"
)
RIDE_DATE_SUBJ = re.compile(
    r"(?i)\bon (January|February|March|April|May|June|July|August|September|"
    r"October|November|December) (\d{1,2})\b"
)
AMOUNT_SUBJ = re.compile(r"\$([\d,]+\.\d{2})")
BOOKING_REF = re.compile(
    r"(?i)(?:confirmation(?:\s*(?:number|#|ID))?|conf(?:irmation)?(?:\s*ID)?|"
    r"e-?ticket(?:\s*(?:number|#))?|record locator|acknowledgment number)\s*"
    r"[:–\-#]?\s*([A-Z0-9]{5,14})\b"
)
TRAILING_LOCATOR = re.compile(
    r"(?i)(?:booking confirmation|confirmation)\s*[–\-:]?\s+([A-Z0-9]{5,8})\s*$"
)
EMAIL_RE = re.compile(r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})")

INTAKE_FIELDS = [
    "intake_id",
    "source",
    "message_id",
    "received_ct",
    "expense_date",
    "date_basis",
    "sender",
    "subject",
    "category",
    "doc_kind",
    "amount_in_subject",
    "booking_ref",
    "added_by",
    "added_ct",
]

def load_json_maybe_wrapped(path: Path):
    text = path.read_text(errors="replace")
    start = text.find("{")
    arr = text.find("[")
    if start == -1 and arr == -1:
        raise ValueError(f"no JSON object or array in {path}")
    if arr != -1 and (start == -1 or arr < start):
        end = text.rfind("]")
        return json.loads(text[arr : end + 1])
    end = text.rfind("}")
    return json.loads(text[start : end + 1])

def domain_of(sender: str) -> str:
    m = EMAIL_RE.search(sender or "")
    if not m:
        return ""
    return m.group(1).rsplit("@", 1)[-1].lower()

def email_of(sender: str) -> str:
    m = EMAIL_RE.search(sender or "")
    return m.group(1).lower() if m else (sender or "").strip()

def is_marketing_sender(sender: str) -> bool:
    em = email_of(sender)
    if MARKETING_DOMAIN.search(em):
        return True
    if "enews." in em or "marketing." in em:
        return True
    return False

def classify(sender: str, subject: str):
    """Return (category, doc_kind) or None if this is not a receipt candidate."""
    subj = subject or ""
    if NOISE_SUBJ.search(subj):
        return None
    if is_marketing_sender(sender):
        return None
    dom = domain_of(sender)

    if RIDESHARE_DOMAINS.search(dom):
        if RIDESHARE_SUBJ.search(subj):
            return "ground", "vendor_receipt"
        return None

    if AIR_DOMAINS.search(dom):
        if AIR_HOTEL_SUBJ.search(subj):
            kind = "vendor_receipt" if re.search(r"(?i)(e-?ticket|receipt|folio|cancellation|refund)", subj) else "confirmation_only"
            return "flight", kind
        return None

    if HOTEL_DOMAINS.search(dom):
        if AIR_HOTEL_SUBJ.search(subj):
            kind = "vendor_receipt" if re.search(r"(?i)(receipt|folio|cancellation|refund)", subj) else "confirmation_only"
            return "hotel", kind
        return None

    if CARD_ALERT_DOMAINS.search(dom):
        m = CARD_SUBJ.search(subj)
        if not m:
            return None
        mer = m.group(2)
        if CARD_GROUND.search(mer):
            return "ground", "card_alert"
        if CARD_AIR.search(mer):
            return "flight", "card_alert"
        if CARD_HOTEL.search(mer):
            return "hotel", "card_alert"
        return None

    hay = f"{dom} {subj}"
    if REG_POSTER_HINT.search(hay) and REG_POSTER_SUBJ.search(subj):
        kind = "vendor_receipt" if re.search(r"(?i)(receipt|invoice|order)", subj) else "confirmation_only"
        if re.search(r"(?i)(hotel|housing|folio|reservation)", subj) and re.search(r"(?i)(housing|hotel)", hay):
            return "hotel", kind
        return "registration_or_poster", kind

    return None

def parse_amount(subject: str):
    m = AMOUNT_SUBJ.search(subject or "")
    return m.group(1).replace(",", "") if m else None

_REF_STOP = {
    "ITINERARY", "RECEIPT", "CONFIRMATION", "BOOKING", "NUMBER", "RECORD",
    "LOCATOR", "TICKET", "ETICKET", "FLIGHT", "UNITED", "AIRLINES", "HOTEL",
    "RESERVATION", "ORDER", "INVOICE", "STATEMENT", "ACCOUNT",
}

def parse_booking_ref(subject: str):
    s = subject or ""
    m = REG_REF_RE.search(s)
    if m:
        return m.group(1)
    m = re.search(
        r"(?i)(?:\bconfirmation(?:\s*(?:number|#|ID))?\b|\brecord locator\b|"
        r"\backnowledgment number\b)\s*[:–\-#]?\s*([A-Z0-9]{5,14})\b",
        s,
    )
    if m and m.group(1).upper() not in _REF_STOP:
        return m.group(1).upper()
    m = TRAILING_LOCATOR.search(s)
    if m and m.group(1).upper() not in _REF_STOP:
        return m.group(1).upper()
    m = re.search(r"(?i)e-?ticket(?:\s*(?:number|#))?\s*[:–\-#]?\s*(\d{10,16})\b", s)
    if m:
        return m.group(1)
    return None

def parse_received_ct(value) -> str:
    """Normalize a date to 'YYYY-MM-DD HH:MM <TZ_LABEL>'."""
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value, tz=timezone.utc).astimezone(LOCAL_TZ)
        return dt.strftime("%Y-%m-%d %H:%M " + TZ_LABEL)
    s = str(value).strip()
    if re.search(rf"\b{TZ_LABEL}\b", s):
        m = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", s)
        return (m.group(1) + " " + TZ_LABEL) if m else s
    iso = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s[:19], fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return s
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M " + TZ_LABEL)

def expense_date_and_basis(received_ct: str, subject: str):
    recv_s = received_ct[:10] if received_ct else ""
    try:
        recv = datetime.strptime(recv_s, "%Y-%m-%d").date() if recv_s else None
    except ValueError:
        recv = None
    m = RIDE_DATE_SUBJ.search(subject or "")
    if m and recv is not None:
        try:
            d = datetime.strptime(f"{m.group(1)} {m.group(2)} {recv.year}", "%B %d %Y").date()
            if d.month == 12 and recv.month == 1:
                d = d.replace(year=recv.year - 1)
            elif d.month == 1 and recv.month == 12:
                d = d.replace(year=recv.year + 1)
            return d.isoformat(), "ride date in subject"
        except ValueError:
            pass
    if recv is not None:
        return recv.isoformat(), "email received date"
    return "", "unknown"

def next_ids(existing_ids, n: int):
    mx = 0
    for i in existing_ids:
        m = re.fullmatch(r"I-(\d+)", i or "")
        if m:
            mx = max(mx, int(m.group(1)))
    return [f"I-{mx + k:04d}" for k in range(1, n + 1)]

def load_intake(path: Path):
    rows = []
    if path.exists() and path.stat().st_size:
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows

def keys_of(rows):
    return {(r.get("source"), r.get("message_id")) for r in rows if r.get("message_id")}

def now_ct():
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M " + TZ_LABEL)

def record_from_gmail(rec, added_by: str, added_ct: str):
    sender = rec.get("sender") or rec.get("from") or ""
    subject = rec.get("subject") or ""
    mid = rec.get("message_id") or rec.get("id") or ""
    received = rec.get("received_ct") or rec.get("date_ct") or rec.get("date") or ""
    received_ct = parse_received_ct(received)
    classified = classify(sender, subject)
    if not classified or not mid:
        return None
    category, doc_kind = classified
    exp, basis = expense_date_and_basis(received_ct, subject)
    return {
        "source": "gmail",
        "message_id": mid,
        "received_ct": received_ct,
        "expense_date": exp,
        "date_basis": basis,
        "sender": email_of(sender) or sender,
        "subject": subject,
        "category": category,
        "doc_kind": doc_kind,
        "amount_in_subject": parse_amount(subject),
        "booking_ref": parse_booking_ref(subject),
        "added_by": added_by,
        "added_ct": added_ct,
    }

def records_from_gmail_run(path: Path):
    data = load_json_maybe_wrapped(path)
    if isinstance(data, list):
        recs = data
    elif isinstance(data, dict):
        recs = data.get("records") or data.get("messages") or []
    else:
        recs = []
    out = []
    for r in recs:
        if not isinstance(r, dict):
            continue
        if "message_id" not in r and "id" in r:
            r = {**r, "message_id": r["id"], "sender": r.get("sender") or r.get("from")}
        rec = record_from_gmail(r, "receipt_intake.py --gmail-run", "")
        if rec:
            out.append(rec)
    return out

def records_from_gmail_pages(paths):
    recs = []
    seen = set()
    for path in paths:
        data = load_json_maybe_wrapped(path)
        messages = data.get("messages", data if isinstance(data, list) else [])
        if isinstance(data, dict) and "records" in data and not messages:
            messages = data["records"]
        for m in messages:
            if not isinstance(m, dict):
                continue
            mid = m.get("id") or m.get("message_id")
            if not mid or mid in seen:
                continue
            seen.add(mid)
            raw = {
                "message_id": mid,
                "sender": m.get("from") or m.get("sender") or "",
                "subject": m.get("subject") or "",
                "date": m.get("date") or m.get("date_ct") or "",
            }
            rec = record_from_gmail(raw, "receipt_intake.py --gmail-pages", "")
            if rec:
                recs.append(rec)
    return recs

def parse_outlook_list(path: Path):
    text = path.read_text(errors="replace").lstrip("\ufeff")
    stripped = text.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            data = json.loads(stripped)
            if isinstance(data, dict):
                data = data.get("messages") or data.get("records") or data.get("items") or [data]
            return [r for r in data if isinstance(r, dict)]
        except json.JSONDecodeError:
            return [json.loads(ln) for ln in stripped.splitlines() if ln.strip()]  # JSONL
    lines = [ln for ln in text.splitlines() if ln.strip()]

    rows = []
    for i, raw in enumerate(lines):
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = re.split(r"\s*\|\s*|\t", ln)
        headerish = [p.strip().lower() for p in parts]
        if any(h in headerish for h in ("sender", "subject", "date", "from")) and all(
            re.fullmatch(r"[a-z_ ]{2,20}", h or "") for h in headerish
        ):
            continue
        if len(parts) < 3:
            continue
        date, sender, subject = parts[0], parts[1], parts[2]
        mid = parts[3] if len(parts) > 3 else ""
        rows.append({"date": date, "sender": sender, "subject": subject, "message_id": mid})
    return rows

def stable_outlook_id(received_ct, sender, subject):
    h = hashlib.sha1(f"{received_ct}|{sender}|{subject}".encode("utf-8", "replace")).hexdigest()[:16]
    return f"outlook-{h}"

def records_from_outlook_list(path: Path):
    out = []
    for r in parse_outlook_list(path):
        sender = r.get("sender") or r.get("from") or ""
        subject = r.get("subject") or ""
        received_ct = parse_received_ct(r.get("received_ct") or r.get("date") or r.get("received") or "")
        mid = (r.get("message_id") or r.get("id") or r.get("entry_id") or "").strip()
        if not mid:
            mid = stable_outlook_id(received_ct, email_of(sender) or sender, subject)
        classified = classify(sender, subject)
        if not classified:
            continue
        category, doc_kind = classified
        exp, basis = expense_date_and_basis(received_ct, subject)
        out.append({
            "source": "outlook",
            "message_id": mid,
            "received_ct": received_ct,
            "expense_date": exp,
            "date_basis": basis,
            "sender": email_of(sender) or sender,
            "subject": subject,
            "category": category,
            "doc_kind": doc_kind,
            "amount_in_subject": parse_amount(subject),
            "booking_ref": parse_booking_ref(subject),
            "added_by": "receipt_intake.py --outlook-list",
            "added_ct": "",
        })
    return out

def expand_paths(values):
    out = []
    for v in values or []:
        hits = sorted(glob.glob(v))
        if hits:
            out.extend(Path(h) for h in hits)
        else:
            p = Path(v)
            if not p.exists():
                raise FileNotFoundError(f"no file matched: {v}")
            out.append(p)
    return out

def write_new_lines(intake: Path, new_rows, dry_run: bool):
    intake.parent.mkdir(parents=True, exist_ok=True)
    intake.touch(exist_ok=True)
    with open(intake, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0)
        existing = []
        for line in fh.read().splitlines():
            if line.strip():
                existing.append(json.loads(line))
        seen = keys_of(existing)
        existing_ids = [r.get("intake_id") for r in existing]
        to_add = []
        skipped = 0
        for row in new_rows:
            key = (row.get("source"), row.get("message_id"))
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            to_add.append(row)
        ids = next_ids(existing_ids, len(to_add))
        stamped = now_ct()
        written = []
        for i, row in zip(ids, to_add):
            row = dict(row)
            row["intake_id"] = i
            if not row.get("added_ct"):
                row["added_ct"] = stamped
            written.append({k: row.get(k) for k in INTAKE_FIELDS})
        if not dry_run and written:
            fh.seek(0, 2)
            if existing and intake.stat().st_size:
                fh.seek(intake.stat().st_size - 1)
                if fh.read(1) != "\n": fh.write("\n")
            for row in written:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
        fcntl.flock(fh, fcntl.LOCK_UN)
    return written, skipped, len(existing)

def summarize(written, skipped, existed, scanned, dry_run):
    verb = "would add" if dry_run else "added"
    print(
        f"scanned {scanned} candidate(s); {verb} {len(written)}; "
        f"skipped {skipped} already in intake; intake had {existed} line(s) before"
    )
    for row in written:
        print(
            f"  {row['intake_id']} | {row['source']} | {row['received_ct']} | "
            f"{row['category']} | {row['doc_kind']} | {row['sender']} | "
            f"{row['subject'][:70]} | {row['amount_in_subject']} | {row['booking_ref']}"
        )

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--gmail-run", nargs="+", metavar="PATH", help="classified Gmail run JSON (globs ok)")
    p.add_argument("--gmail-pages", nargs="+", metavar="PATH", help="Gmail envelope page files (globs ok)")
    p.add_argument("--outlook-list", nargs="+", metavar="PATH", help="Outlook result list files")
    p.add_argument("--intake", default=str(DEFAULT_INTAKE), help="intake.jsonl path")
    p.add_argument("--dry-run", action="store_true", help="print what would be added; do not write")
    args = p.parse_args(argv)

    if not (args.gmail_run or args.gmail_pages or args.outlook_list):
        p.error("one of --gmail-run, --gmail-pages, --outlook-list is required")

    candidates = []
    if args.gmail_run:
        for path in expand_paths(args.gmail_run):
            candidates.extend(records_from_gmail_run(path))
    if args.gmail_pages:
        candidates.extend(records_from_gmail_pages(expand_paths(args.gmail_pages)))
    if args.outlook_list:
        for path in expand_paths(args.outlook_list):
            candidates.extend(records_from_outlook_list(path))

    candidates.sort(key=lambda r: (r.get("received_ct") or "", r.get("source") or "", r.get("message_id") or ""))
    written, skipped, existed = write_new_lines(Path(args.intake), candidates, args.dry_run)
    summarize(written, skipped, existed, len(candidates), args.dry_run)
    return 0

if __name__ == "__main__":
    sys.exit(main())
```
