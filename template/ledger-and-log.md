# Email ledger (thread status store + optional Google Sheet mirror)

**What it does / why it's token-efficient:** keeps one record per email thread (metadata only) with a status, so each triage run surfaces only threads that are new, reopened or still awaiting an answer instead of re-reading mail; your decisions stick to the thread and nothing is handled twice.

> **Starting code, not a finished product.** Save it on **your own computer**, run it yourself, and revise it. This is a condensed rewrite: it omits fuzzy near-duplicate merging, bulk migrations/backfills and v1 importers.

**Save to:** `~/email-ledger/ledger_core.py`, `~/email-ledger/rules.json` (copy of `rules.example.json`), `~/email-ledger/ledger_mirror_values.py` (optional). Data lives in `~/email-ledger/ledger.json` (+ `backups/`, last 30 snapshots, taken before every write).

## Setup
1. Edit the CONFIG block at the top of `ledger_core.py`: `OWNER_EMAIL`, `OWNER_NAME_PATTERNS` (regexes that match you in From/To, address and display name), `OWN_ADDRESSES`, `BOT_INBOX_REGEX` (the assistant's own inbox; forwards to it are not replies), `FOCUS_FOLDER`, `DONE_CATEGORY`, `CLINICAL_REDACTION`.
2. Copy `rules.example.json` to `~/email-ledger/rules.json` and replace the placeholder senders/domains with yours (see *Rules* below).
3. Smoke test: `python3 ledger_core.py ingest --run test --file ingest.example.json && python3 ledger_core.py report` (delete `ledger.json` afterwards).
4. Only ONE assistant should write the ledger; writes are serialized by a file lock (never delete `ledger.json.lock`).

## Data model
- **Thread** `T-NNNN` (work mailbox) or `G-NNNN` (Gmail, own counter, never merged with work threads). **Message** `T-NNNN.k`. **Decision item** `T-NNNN/a`, `/b`, ...
- Thread matching, in order: conversation id; hash of normalized subject + participants; same normalized subject with participant overlap. Gmail rows match only by `gmail:<threadId>`. Message dedupe: message id, else hash of sender+subject+sent time.
- Normalized subject: leading RE/FW/Fwd stripped, whitespace collapsed, case-folded.
- **Statuses:** `NEW` (not yet shown, or reopened) > `ASKED` (question out to the owner: `asked_at`, `question`, `options`) > `ACTING` (`owner`, `action`) > `WAITING` (`waiting_on`, `recheck_date`) > `DECIDED` (`decision`, `decided_by`) > `DONE` (reason: `replied`, `no_action`, `delegated`, `filed`, `baseline_reviewed`, `done_category`) > `FYI` > `IGNORE` (`ignore_rule`). A thread shows its most open item.
- **Arrival rules:** your own sent reply closes the thread (`DONE`/`replied`) unless IGNORE; forwards only to yourself or the bot inbox, and meeting accepts/declines, do not count as replies. A closed thread reopens to NEW only for a new message from someone else that is addressed to you or asks something (`?`, "please", "could you", "deadline", ...). `rules.json` `ignore`/`fyi` rules apply on every ingest; `keep_new` beats them.
- **Folder snapshot** rows (`folder_snapshot: "focus"`) record focus-folder membership, flag and categories. A row carrying your "done" category closes the thread (or sets WAITING if your last reply asked/promised something).
- **Priority** (`rules.json` `priority`): first matching rule wins; P1 Do today, P2 This week (default), P3 Batch/delegate; FYI/IGNORE = P3; `clinical: true` rules redact the subject in reports.
- Ingest row (JSON list or TSV): `sender, to, cc, subject, sent ("YYYY-MM-DD HH:MM:SS" local), conversation_id, message_id, from_me, snippet`; optional `source` (`outlook`|`gmail`), `category`, `folder_snapshot`, `categories`, `flagged`.

## Commands
| Command | Use |
|---|---|
| `ingest --run R --file F [--auto-ignore-newsletters]` | add rows (Sent first, then Inbox, then focus snapshot) |
| `classify --mode morning\|evening\|weekly [--since --until --mark-surfaced --skip-category PERSONAL --source all\|outlook\|gmail]` | the report: NEW by tier, FYI/IGNORE counts, replies that closed threads, ASKED re-asks (morning/weekly only), weekly adds aging NEW/ASKED 3+ days and WAITING 7+ days, focus-folder items |
| `set-status T-0001 STATUS [--reason --question --options --decision --by --owner --action --waiting-on --recheck --rule --note --source]` | record a decision or change status; DONE needs `--reason` from the enum |
| `record-run`, `last-run [--folder F --next-since]` | window bookkeeping |
| `baseline --before DATE` | first-run only, with the owner's OK: close never-surfaced NEW threads older than DATE |
| `report [--thread T-0001]` | counts and open items, or one thread as JSON |
| `export-sheet-values` | TSV of all threads for the Sheet mirror |

When the owner decides something, record it immediately with `set-status` and cite the thread id.

## Rules (`rules.json`)
Case-insensitive regexes. A rule matches on `sender_domains` / `sender_patterns` / `subject_patterns` (OR; `"require_all": true` for AND). Lists: `keep_new`, `ignore`, `fyi`, `question_subject_patterns`, `skip_categories`, and `priority` (`tiers`, `default_tier`, `rules[]` with `tier`, optional `clinical`). Add a rule whenever the same sender keeps costing attention.

## Google Sheet mirror (optional, daily)
1. Put your Sheet id in `SHEET_ID` of `ledger_mirror_values.py` (`# CHANGE ME`). Keep the Sheet private to the owner: metadata only, no bodies.
2. Run `python3 ~/email-ledger/ledger_mirror_values.py` (no network). It prints `{spreadsheetId, range, clear_range, rows, values}`.
3. With the Google Sheets connector: clear `Ledger!A:U`, then write `values` at `Ledger!A1`. Stay quiet on success; report a failure in one line. (The same `export-sheet-values` TSV also pastes cleanly into any spreadsheet.)

## Code
### `ledger_core.py`
```python
#!/usr/bin/env python3
"""ledger_core.py - thread-status ledger for email triage (condensed, generalized).
Stores METADATA ONLY (no bodies, no PHI) in ledger.json. Single writer: your triage bot.
Thread ids: T-NNNN (Outlook/work), G-NNNN (Gmail). Messages T-NNNN.k, decision items T-NNNN/a.
Subcommands: ingest, classify, record-run, last-run, set-status, report, baseline, export-sheet-values. Writes take a file lock and snapshot a backup first."""
from __future__ import annotations
import argparse, csv, fcntl, hashlib, json, os, re, shutil, sys, tempfile
from datetime import datetime, timedelta
from pathlib import Path

# ============================== CONFIG (edit all CHANGE ME) ==============================
LEDGER_DIR = Path(os.environ.get("LEDGER_DIR", "~/email-ledger")).expanduser()  # CHANGE ME if elsewhere
OWNER_EMAIL = "you@example.edu"                      # CHANGE ME: your work address (canonical form)
OWNER_NAME_PATTERNS = [                              # CHANGE ME: regexes matching YOU in From/To (address or display name)
    r"you@example\.edu", r"^jane\s+q\.?\s+doe\b", r"doe,\s*jane",
]
OWN_ADDRESSES = {"you@example.edu", "you@example.com"}  # CHANGE ME: all your addresses (self-forward detection)
BOT_INBOX_REGEX = r"bot-inbox@example\.com"          # CHANGE ME: the bot's own inbox (forwards to it are not replies)
FOCUS_FOLDER = "focus"                               # key for the 'must-process' folder snapshot (name in run_window.py: FOCUS_FOLDER_DISPLAY)
DONE_CATEGORY = "done"                               # Outlook category meaning 'nothing pending on me'
SECURITY_ALERT_P1 = True                             # NEW security alerts jump to P1
CLINICAL_REDACTION = "[sensitive item - details in mailbox only]"  # shown instead of subject for rules with clinical:true
# =========================================================================================
LEDGER_JSON = LEDGER_DIR / "ledger.json"
RULES_JSON = LEDGER_DIR / "rules.json"      # copy rules.example.json -> rules.json
BACKUP_DIR = LEDGER_DIR / "backups"; BACKUP_KEEP = 30

STATUSES = ("NEW", "ASKED", "DECIDED", "ACTING", "WAITING", "DONE", "FYI", "IGNORE")
OPENNESS = {"NEW": 60, "ASKED": 50, "ACTING": 40, "WAITING": 30, "DECIDED": 20, "DONE": 10, "FYI": 5, "IGNORE": 0}
DONE_REASONS = ("replied", "no_action", "delegated", "filed", "baseline_reviewed", "done_category")
CLOSED = frozenset({"DONE", "IGNORE", "FYI", "DECIDED", "WAITING", "ACTING"})
TIER_ORDER = {"P1": 0, "P2": 1, "P3": 2}
OWNER_RES = [re.compile(p, re.I) for p in OWNER_NAME_PATTERNS]

PREFIX_RE = re.compile(r"^(?:RE|FW|Fwd|Fw)\s*:\s*", re.I)
QUESTION_RE = re.compile(r"(\?|\bplease\b|\bcould you\b|\bcan you\b|\bwould you\b|\bneed you to\b|\baction required\b|\brsvp\b|"
                         r"\blet me know\b|\bconfirm\b|\bkindly\b|\brequest(?:ing)?\b|\bdo you\b|\bare you able\b|\breminder\b|\bdeadline\b)", re.I)
NEWSLETTER_SENDER_RE = re.compile(r"(newsletter|no-?reply@|noreply@|digest)", re.I)           # extend via rules.json 'ignore'
NEWSLETTER_SUBJECT_RE = re.compile(r"(newsletter|webinar|open house|register by|save \$|% off|price drop)", re.I)
FOLLOWUP_RE = re.compile(r"\?|\blet me know\b|\bplease (send|share|confirm|let|advise|review|reply)\b|\bi['\u2019]ll\b|\bi will\b|"
                         r"\bfollow(ing)? up\b|\bget back to you\b|\bcan you\b|\bcould you\b|\bwaiting (on|for)\b|\bkeep me posted\b", re.I)
STATE_PREFIXES = ["Has attachments", "External sender", "Unread", "Replied", "Forwarded", "Important", "Flagged", "Meeting"]
MEETING_RESPONSE_RE = re.compile(r"^Meeting\s+(accepted|declined|tentative)\b", re.I)
TIME_TAIL_RE = re.compile(r"\s+(?:(?P<day>Yesterday|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+)?(?P<time>\d{1,2}:\d{2}\s*(?:AM|PM))\s*$", re.I)
EMAIL_SENDER_RE = re.compile(r"^(?P<sender>\S+@\S+(?:\s+via\s+\S+)?)\s+(?P<subject>.+)$")
LAST_FIRST_RE = re.compile(r"^(?P<sender>[A-Za-z][A-Za-z'-]+(?:\s+(?:de|da|del|van|von|la|le|di)\s+[A-Za-z][A-Za-z'-]+)?,\s*[A-Z][A-Za-z'-]+"
                           r"(?:\s*\([^)]+\))?(?:\s*;\s*[A-Za-z][A-Za-z' -]+,\s*[A-Z][A-Za-z'-]+)*)\s+(?P<subject>.+)$")
WEEKDAY = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}

# --------------------------------- basics ---------------------------------
def now_stamp() -> str: return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def normalize_subject(s: str) -> str:
    s = (s or "").strip().replace("\u2013", "-").replace("\u2014", "-")
    while PREFIX_RE.match(s): s = PREFIX_RE.sub("", s, 1).strip()
    return re.sub(r"\s+", " ", s).casefold()

def is_owner(v: str) -> bool: return bool(v) and any(p.search(v.strip()) for p in OWNER_RES)

def normalize_participant(p: str) -> str:
    p = (p or "").strip()
    if not p: return ""
    if is_owner(p): return OWNER_EMAIL
    m = re.search(r"[\w.+-]+@[\w.-]+", p)
    return m.group(0).casefold() if m else re.sub(r"\s+", " ", p).casefold()

def split_recipients(f: str) -> list:
    raw = (f or "").strip()
    if not raw: return []
    parts = re.split(r"\s*;\s*", raw) if ";" in raw else (re.split(r"\s*,\s*", raw) if "@" in raw else [raw])
    return [x for x in (normalize_participant(p) for p in parts) if x]

def to_owner(f: str) -> bool:
    return any(p == OWNER_EMAIL or is_owner(p) for p in split_recipients(f)) or OWNER_EMAIL in (f or "").casefold() or is_owner(f or "")

def addressed_to_owner(m: dict) -> bool:
    to, cc = (m.get("to") or "").strip(), (m.get("cc") or "").strip()
    return to_owner(to) or to_owner(cc) or (not to and not cc and not m.get("from_me"))  # inbox rows often lack To

def is_self_forward(m: dict) -> bool:
    """FW:/Fwd: sent only to your own addresses or the bot inbox = not a human reply."""
    if not re.match(r"^\s*(fw|fwd)\s*:", m.get("subject") or "", re.I): return False
    parts = [p.strip(" \uf61f\t") for p in re.split(r"[;\n]", ";".join(x for x in (m.get("to") or "", m.get("cc") or "") if x)) if p.strip(" \uf61f\t")]
    return bool(parts) and all(re.search(BOT_INBOX_REGEX, p, re.I) or is_owner(p) or p.lower() in OWN_ADDRESSES for p in parts)

_RULES = None
def load_rules(force=False) -> dict:
    global _RULES
    if _RULES is None or force:
        _RULES = json.loads(RULES_JSON.read_text()) if RULES_JSON.exists() else {
            "ignore": [], "fyi": [], "keep_new": [], "question_subject_patterns": []}
    return _RULES

def _pats(ps): return [re.compile(p, re.I) for p in ps or []]
def sender_domain(s: str) -> str:
    m = re.search(r"@([\w.-]+)", s or ""); return m.group(1).casefold() if m else ""

def rule_matches(rule: dict, sender: str, subject: str) -> bool:
    sd = sender_domain(sender); doms = [d.casefold() for d in rule.get("sender_domains") or []]
    dh = bool(doms and sd and any(sd == d or sd.endswith("." + d) for d in doms))
    sh = any(p.search(sender or "") for p in _pats(rule.get("sender_patterns")))
    jh = any(p.search(subject or "") for p in _pats(rule.get("subject_patterns")))
    has_s = bool(doms or rule.get("sender_patterns")); has_j = bool(rule.get("subject_patterns"))
    if has_s and has_j: return ((dh or sh) and jh) if rule.get("require_all") else (dh or sh or jh)
    return (dh or sh) if has_s else (jh if has_j else False)

def standing_rule(sender: str, subject: str):
    R = load_rules()
    if any(rule_matches(r, sender, subject) for r in R.get("keep_new") or []): return None
    for key, bucket in (("ignore", "IGNORE"), ("fyi", "FYI")):
        for r in R.get(key) or []:
            if rule_matches(r, sender, subject): return bucket, r.get("name") or key
    return None

def looks_like_newsletter(sender, subject) -> bool:
    return bool(NEWSLETTER_SENDER_RE.search(sender or "") or NEWSLETTER_SUBJECT_RE.search(subject or ""))

def looks_like_question(subject, snippet="") -> bool:
    t = f"{subject or ''} {snippet or ''}"
    return bool(QUESTION_RE.search(t)) or any(p.search(t) for p in _pats(load_rules().get("question_subject_patterns")))

def normalize_sent(s: str) -> str:
    s = (s or "").strip().replace("T", " ")
    for fmt, n in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16)):
        try: return datetime.strptime(s[:n], fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError: pass
    return s

def parse_sent_dt(s: str):
    try: return datetime.strptime(normalize_sent(s)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError: return None

def parse_window_arg(v, end=False):
    """YYYY-MM-DD[THH:MM[:SS]] local wall time; date-only --until = end of that day."""
    if not v: return None
    v = v.strip().replace(" ", "T")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try: return datetime.strptime(v, fmt)
        except ValueError: pass
    d = datetime.strptime(v, "%Y-%m-%d")
    return d + timedelta(days=1) - timedelta(seconds=1) if end else d

def sha(raw: str) -> str: return hashlib.sha256(raw.encode()).hexdigest()[:24]
def participant_key(norm, parts) -> str: return sha(norm + "||" + "|".join(sorted({p for p in parts if p})))

# --------------------------------- storage ---------------------------------
def empty_ledger() -> dict:
    return {"version": 2, "next_thread_num": 1, "next_gmail_thread_num": 1, "threads": {}, "message_index": {},
            "conversation_index": {}, "subject_participant_index": {}, "runs": [], "meta": {"created": now_stamp(), "updated": now_stamp()}}

class LedgerLock:
    """Exclusive flock around read-modify-write; snapshot to backups/ before every save; atomic replace."""
    def __enter__(self):
        LEDGER_DIR.mkdir(parents=True, exist_ok=True)
        self._fh = open(str(LEDGER_JSON) + ".lock", "a+"); fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX); return self
    def __exit__(self, *a): fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN); self._fh.close()
    def load(self) -> dict: return json.loads(LEDGER_JSON.read_text()) if LEDGER_JSON.exists() else empty_ledger()
    def save(self, data: dict):
        data.setdefault("meta", {})["updated"] = now_stamp()
        if LEDGER_JSON.exists():
            BACKUP_DIR.mkdir(exist_ok=True)
            shutil.copy2(LEDGER_JSON, BACKUP_DIR / f"ledger.{datetime.now():%Y%m%d-%H%M%S-%f}.json")
            for old in sorted(BACKUP_DIR.glob("ledger.*.json"))[:-BACKUP_KEEP]: old.unlink()
        fd, tmp = tempfile.mkstemp(prefix="ledger.", suffix=".tmp", dir=str(LEDGER_DIR))
        with open(fd, "w") as f: json.dump(data, f, indent=2, ensure_ascii=False)
        Path(tmp).replace(LEDGER_JSON)

def load_ledger() -> dict:
    with LedgerLock() as lk: return lk.load()

def update_ledger(mut) -> dict:
    with LedgerLock() as lk:
        d = lk.load(); mut(d); lk.save(d); return d

# ------------------------------ threads & messages ------------------------------
PREFIX_COUNTER = {"outlook": ("T", "next_thread_num"), "gmail": ("G", "next_gmail_thread_num")}
def alloc_thread_id(data, source="outlook") -> str:
    p, c = PREFIX_COUNTER.get(source, PREFIX_COUNTER["outlook"]); n = int(data.get(c, 1)); data[c] = n + 1
    return f"{p}-{n:04d}"

def thread_source(th) -> str: return th.get("mailbox") or "outlook"
def next_msg_index(th) -> int:
    nums = [int(m["id"].rsplit(".", 1)[1]) for m in th.get("messages") or [] if "." in m.get("id", "")]
    return (max(nums) if nums else len(th.get("messages") or [])) + 1

def next_decision_letter(th) -> str:
    used = {d.get("item_id", "").rsplit("/", 1)[-1] for d in th.get("decisions") or []}
    return next(chr(97 + i) for i in range(26) if chr(97 + i) not in used)

def recompute_thread_status(th):
    ds = th.get("decisions") or []
    if not ds: return
    best = max(ds, key=lambda d: OPENNESS.get(d.get("status", "DONE"), 0)); th["status"] = best["status"]
    for k in ("asked_at", "decision", "decided_by", "decided_at", "source", "owner", "action", "waiting_on", "recheck_date",
              "done_reason", "ignore_rule", "question", "options"):
        if best.get(k) is not None: th[k] = best[k]

def find_thread_for_message(data, msg):
    src = msg.get("source") or "outlook"; cid = (msg.get("conversation_id") or "").strip()
    if cid and cid in data["conversation_index"]:
        hit = data["conversation_index"][cid]
        if thread_source(data["threads"].get(hit, {})) == src: return hit
    if src != "outlook": return None                       # Gmail threads match ONLY by threadId
    norm = normalize_subject(msg.get("subject") or "")
    if not norm: return None
    parts = set(split_recipients(msg.get("to") or "")); sp = normalize_participant(msg.get("sender") or "")
    if sp: parts.add(sp)
    hit = data["subject_participant_index"].get(participant_key(norm, parts))
    if hit and thread_source(data["threads"].get(hit, {})) == src: return hit
    same = [t for t in data["threads"].values() if t.get("norm_subject") == norm and thread_source(t) == src]
    if same:
        scored = sorted(((len(parts & set(t.get("participants") or [])), t["thread_id"]) for t in same), reverse=True)
        if scored[0][0] > 0 or len(same) == 1: return scored[0][1]
        return sorted(t["thread_id"] for t in same)[0]
    return None

def ensure_thread(data, msg, run) -> dict:
    parts = set(split_recipients(msg.get("to") or "")); sp = normalize_participant(msg.get("sender") or "")
    if sp: parts.add(sp)
    cid = (msg.get("conversation_id") or "").strip(); tid = find_thread_for_message(data, msg)
    if tid:
        th = data["threads"][tid]; th["participants"] = sorted(set(th.get("participants") or []) | parts)
        if cid: th["conversation_id"] = cid; data["conversation_index"][cid] = tid
    else:
        src = msg.get("source") or "outlook"; tid = alloc_thread_id(data, src); norm = normalize_subject(msg.get("subject") or "")
        th = {"thread_id": tid, "conversation_id": cid or None, "norm_subject": norm, "display_subject": (msg.get("subject") or "").strip(),
              "participants": sorted(parts), "parent_thread_id": None, "status": "NEW", "messages": [], "decisions": [], "first_seen_run": run}
        if src != "outlook": th["mailbox"] = src; th["category"] = msg.get("category") or "PERSONAL"
        data["threads"][tid] = th
        if cid: data["conversation_index"][cid] = tid
    data["subject_participant_index"][participant_key(th["norm_subject"], th["participants"])] = tid
    th["last_updated"] = now_stamp(); return th

def msg_keys(msg) -> list:
    keys = ["mid:" + msg["message_id"]] if (msg.get("message_id") or "").strip() else []
    return keys + ["fb:" + sha(f"{normalize_participant(msg.get('sender') or '')}|{normalize_subject(msg.get('subject') or '')}|{normalize_sent(msg.get('sent') or '')}")]

def add_message(data, th, msg, run):
    keys = msg_keys(msg)
    for k in keys:
        if k in data["message_index"]:
            for t in data["threads"].values():
                for m in t.get("messages") or []:
                    if m["id"] == data["message_index"][k]: return m, False
    mid = f"{th['thread_id']}.{next_msg_index(th)}"
    rec = {"id": mid, "sender": (msg.get("sender") or "").strip(), "to": (msg.get("to") or "").strip(), "subject": (msg.get("subject") or "").strip(),
           "sent": normalize_sent(msg.get("sent") or ""), "conversation_id": (msg.get("conversation_id") or "").strip() or None,
           "message_id": (msg.get("message_id") or "").strip() or None, "from_me": bool(msg.get("from_me")) or is_owner(msg.get("sender") or ""),
           "snippet": (msg.get("snippet") or "").strip(), "first_seen_run": run}
    th["messages"].append(rec)
    for k in keys: data["message_index"][k] = mid
    th["last_updated"] = now_stamp(); return rec, True

def set_bucket(th, bucket, rule):
    th["status"] = bucket; th["ignore_rule" if bucket == "IGNORE" else "fyi_rule"] = rule
    th.pop("fyi_rule" if bucket == "IGNORE" else "ignore_rule", None)
    item = {"item_id": f"{th['thread_id']}/{next_decision_letter(th)}", "status": bucket, "decided_at": now_stamp(), "source": "standing rule",
            "decision": f"{bucket}:{rule}", "decided_by": "system", "ignore_rule" if bucket == "IGNORE" else "fyi_rule": rule}
    th.setdefault("decisions", []).append(item)

def add_done(th, reason, source, decision, when=None, by="system"):
    for d in th.get("decisions") or []:
        if d.get("status") in ("NEW", "ASKED", "DECIDED", "ACTING", "WAITING"): d.update(status="DONE", done_reason=reason, closed_by=source)
    th.setdefault("decisions", []).append({"item_id": f"{th['thread_id']}/{next_decision_letter(th)}", "status": "DONE", "done_reason": reason,
                                           "decided_at": when or now_stamp(), "source": source, "decision": decision, "decided_by": by})
    th.update(status="DONE", done_reason=reason, source=source, decided_at=when or now_stamp())

def apply_rules(th, msg, auto_newsletters):
    """Standing IGNORE/FYI rules (never downgrade an open or decided thread), then arrival rules."""
    subj = msg.get("subject") or th.get("display_subject") or ""; sender = f"{msg.get('sender') or ''} {msg.get('sender_email') or ''}".strip()
    if th["status"] not in ("ASKED", "DECIDED", "ACTING", "WAITING", "DONE"):
        hit = standing_rule(sender, subj)
        if hit and th["status"] in ("NEW", "IGNORE", "FYI") and (th["status"] == "NEW" or th["status"] == hit[0]): set_bucket(th, *hit)
        elif not hit and auto_newsletters and th["status"] == "NEW" and looks_like_newsletter(sender, subj): set_bucket(th, "IGNORE", "newsletter")
    if msg.get("from_me"):
        if re.search(BOT_INBOX_REGEX, msg.get("to") or "", re.I) or is_self_forward(msg): return     # bot forwards are not replies
        if subj.strip().lower().startswith(("accepted:", "declined:", "tentative:")):
            if th["status"] == "NEW" and len(th["messages"]) <= 1: add_done(th, "no_action", "auto: meeting response", "Meeting response in Sent", msg.get("sent"))
        elif th["status"] != "IGNORE": add_done(th, "replied", "auto: owner sent reply", "Owner replied", msg.get("sent"), by="owner")
        return
    hit = standing_rule(sender, subj)
    if hit: set_bucket(th, *hit); return
    if th["status"] in CLOSED:                    # reopen only if addressed to owner or it asks something
        to_me, asks = addressed_to_owner(msg), looks_like_question(subj, msg.get("snippet") or "")
        if to_me or asks:
            th.update(reopened_from=th["status"], reopened_at=now_stamp(), reopen_message_id=msg["id"], status="NEW",
                      reopen_note=f"Reopened from {th['reopened_from']}: inbound {msg['id']} ({'to owner' if to_me else 'question/request'})")

# --------------------------------- ingest ---------------------------------
def normalize_row(m: dict) -> dict:
    m = dict(m); src = (m.get("source") or "outlook").strip().lower()
    if src == "gmail":                           # namespace Gmail ids so they never collide with Outlook ids
        for k in ("conversation_id", "message_id"):
            v = (m.get(k) or "").strip()
            if v and not v.startswith("gmail:"): m[k] = "gmail:" + v
        m.setdefault("category", "PERSONAL")
    fm = m.get("from_me", False); fm = fm.strip().lower() in ("1", "true", "yes", "y") if isinstance(fm, str) else bool(fm)
    g = lambda k: (m.get(k) or "").strip()
    return {"sender": g("sender"), "to": g("to"), "cc": g("cc"), "sender_email": g("sender_email"), "subject": g("subject"),
            "sent": normalize_sent(m.get("sent") or ""), "conversation_id": g("conversation_id") or None, "message_id": g("message_id") or None,
            "from_me": fm, "snippet": g("snippet"), "source": src, "category": g("category").upper() or None}

def parse_ingest(path: Path, fmt: str):
    if fmt == "auto": fmt = "json" if path.suffix.lower() == ".json" else "tsv"
    if fmt == "json":
        raw = json.loads(path.read_text()); raw = raw["messages"] if isinstance(raw, dict) else raw
    else: raw = list(csv.DictReader(path.open(), delimiter="\t"))
    return raw, [normalize_row(r) for r in raw]

def ingest_messages(data, msgs, run, auto_newsletters=False) -> dict:
    st = dict(added_messages=0, dup_messages=0, new_threads=0, reopened=0); before = set(data["threads"])
    for msg in msgs:
        if not msg.get("subject") and not msg.get("sender"): continue
        th = ensure_thread(data, msg, run)
        if th["thread_id"] not in before: st["new_threads"] += 1; before.add(th["thread_id"])
        prev = th["status"]; rec, new = add_message(data, th, msg, run)
        if not new: st["dup_messages"] += 1; continue
        st["added_messages"] += 1; apply_rules(th, {**msg, "id": rec["id"], "from_me": rec["from_me"]}, auto_newsletters)
        if prev in CLOSED and th["status"] == "NEW": st["reopened"] += 1
    return st

def thread_by_convid(data, cid):
    return next((t for t in data["threads"].values() if cid and (t.get("conversation_id") == cid or any(m.get("conversation_id") == cid for m in t.get("messages") or []))), None)

def has_done_category(cats) -> bool: return any((c or "").strip().casefold() == DONE_CATEGORY.casefold() for c in cats or [])

def apply_done_category(t, row_sent) -> str:
    """Outlook 'done' category: nothing pending on the owner. Owner's last reply that asks/promises -> WAITING else DONE."""
    rdt = parse_sent_dt(row_sent or "")
    if rdt and any(not m.get("from_me") and (parse_sent_dt(m.get("sent") or "") or rdt) > rdt for m in t["messages"]): return "skipped_newer_inbound"
    if t["status"] in ("IGNORE", "FYI"): return "unchanged_" + t["status"].lower()
    mine = sorted((m for m in t["messages"] if m.get("from_me") and not is_self_forward(m)), key=lambda m: m.get("sent") or "")
    if mine and FOLLOWUP_RE.search(mine[-1].get("snippet") or mine[-1].get("subject") or ""):
        for d in t.get("decisions") or []:
            if d.get("status") in ("NEW", "ASKED", "DECIDED", "ACTING"): d.update(status="DONE", done_reason="done_category")
        t.setdefault("decisions", []).append({"item_id": f"{t['thread_id']}/{next_decision_letter(t)}", "status": "WAITING", "waiting_on": "reply to owner's last message",
                                              "decided_at": now_stamp(), "source": "auto: done category", "decided_by": "owner"})
        t.update(status="WAITING", waiting_since=mine[-1].get("sent")); return "WAITING"
    add_done(t, "done_category", "auto: done category", "Done category" + ("" if mine else ", no reply"), by="owner"); return "DONE(done_category)"

def apply_folder_snapshot(data, folder, rows, run) -> dict:
    """List-only snapshot of a folder (membership, flag, categories). Never adds messages to known threads."""
    stamp = now_stamp(); present = set(); st = {"rows": len(rows), "done_rows": 0, "flagged": 0, "results": {}}
    for r in rows:
        t = thread_by_convid(data, r.get("conversation_id") or "")
        if not t: continue
        present.add(t["thread_id"]); prev = (t.get("folders") or {}).get(folder) or {}; cats = list(r.get("categories") or [])
        t.setdefault("folders", {})[folder] = {"in": True, "flagged": bool(r.get("flagged")), "categories": cats, "seen_at": stamp, "run": run, "first_seen": prev.get("first_seen") or stamp}
        st["flagged"] += bool(r.get("flagged"))
        if has_done_category(cats):
            st["done_rows"] += 1
            if not has_done_category(prev.get("categories")) or t["status"] in ("NEW", "ASKED"):
                res = apply_done_category(t, r.get("sent") or ""); st["results"][res] = st["results"].get(res, 0) + 1
    for t in data["threads"].values():
        f = (t.get("folders") or {}).get(folder)
        if f and f.get("in") and t["thread_id"] not in present: f.update({"in": False, "left_at": stamp})
    data["meta"].setdefault("folder_snapshots", {})[folder] = {"at": stamp, "run": run, "rows": len(rows)}; return st

# ------------------- OWA aria-label parsing (used by run_window.py / extract_bodies.py) -------------------
def strip_state_prefixes(label: str):
    flags, rest, ch = [], label.strip(), True
    while ch and rest:
        ch = False
        for p in STATE_PREFIXES:
            if rest.startswith(p + " ") or rest == p: flags.append(p); rest = rest[len(p):].lstrip(); ch = True; break
    return flags, rest

def resolve_received(day, tm, asof: datetime) -> str:
    t = datetime.strptime(tm.strip().upper(), "%I:%M %p")
    if not day: d = asof.date()
    elif day.lower() == "yesterday": d = (asof - timedelta(days=1)).date()
    else: d = (asof - timedelta(days=(asof.weekday() - WEEKDAY[day[:3].lower()]) % 7)).date()
    return datetime(d.year, d.month, d.day, t.hour, t.minute).strftime("%Y-%m-%d %H:%M:%S")

def split_sender_subject(mid: str):
    mid = mid.strip()
    for rx in (EMAIL_SENDER_RE, LAST_FIRST_RE):
        m = rx.match(mid)
        if m: return m.group("sender").strip(), m.group("subject").strip()
    sm = re.search(r"\b(?:RE|FW|Fwd|Fw)\s*:", mid, re.I)
    if sm and sm.start() > 0: return mid[:sm.start()].strip(), mid[sm.start():].strip()
    tk = mid.split()
    if len(tk) >= 3 and tk[0][0].isupper() and tk[1][0].isupper(): return " ".join(tk[:2]), " ".join(tk[2:])
    p = mid.split(None, 1); return (p[0], p[1]) if len(p) == 2 else ("", mid)

def parse_aria_label(label: str, asof: datetime, folder: str):
    raw = label.strip()
    if not raw or (folder == "Sent" and MEETING_RESPONSE_RE.match(raw)): return None
    flags, rest = strip_state_prefixes(raw); rest = re.sub(r"\s+No items selected\s*$", "", rest, flags=re.I); tm = TIME_TAIL_RE.search(rest)
    if not tm: return None
    sender, subject = split_sender_subject(rest[:tm.start()]); from_me = folder == "Sent"
    if from_me and re.search(BOT_INBOX_REGEX, sender, re.I): return None
    return {"sender": sender, "to": sender if from_me else "", "subject": subject, "sent": resolve_received(tm.group("day"), tm.group("time"), asof),
            "conversation_id": None, "message_id": None, "from_me": from_me, "snippet": "", "_flags": flags}

# ------------------------------- priority & classify -------------------------------
def priority_for_thread(t):
    """(tier, rule_name, clinical). t['priority_override'] wins; FYI/IGNORE = P3; first matching rules.json priority rule wins."""
    pr = load_rules().get("priority") or {}
    if t.get("priority_override") in TIER_ORDER: return t["priority_override"], "override", bool(t.get("clinical"))
    if t["status"] in ("FYI", "IGNORE"): return "P3", "status_" + t["status"].lower(), False
    msgs = [m for m in t["messages"] if not m.get("from_me")] or t["messages"]; subj = t.get("display_subject") or ""
    if SECURITY_ALERT_P1 and t["status"] == "NEW" and re.search(r"\bsecurity alert\b", subj, re.I): return "P1", "security_alert_new", False
    for rule in pr.get("rules") or []:
        for m in msgs:
            for snd in {m.get("sender") or "", m.get("sender_email") or ""}:
                if rule_matches(rule, snd, m.get("subject") or subj): return rule["tier"], rule.get("name", ""), bool(rule.get("clinical"))
    return pr.get("default_tier", "P2"), "default", False

def last_sent(t) -> str: return max((m.get("sent") or "" for m in t["messages"]), default="")
def latest_inbound_sender(t) -> str:
    inb = [m for m in t["messages"] if not m.get("from_me")]
    return (max(inb, key=lambda m: m.get("sent") or "").get("sender") or "(unknown)") if inb else "(no inbound)"
def subj_of(t) -> str: return CLINICAL_REDACTION if priority_for_thread(t)[2] else (t.get("display_subject") or t.get("norm_subject") or "")

def in_window(sent, since, until) -> bool:
    d = parse_sent_dt(sent or ""); return d is not None and (since is None or d >= since) and (until is None or d <= until)

def stale(t, now, days, kind):
    if kind == "waiting":
        ref = parse_sent_dt(t.get("waiting_since") or "") or parse_sent_dt(last_sent(t))
    else:
        ref = (parse_sent_dt(t.get("asked_at") or "") if t["status"] == "ASKED" else None) or parse_sent_dt(last_sent(t))
    ins = [parse_sent_dt(m.get("sent") or "") for m in t["messages"] if not m.get("from_me")]; ins = [x for x in ins if x]
    if kind == "waiting" and ins and ref and max(ins) > ref: return False
    return bool(ref and now - ref >= timedelta(days=days))

def cmd_classify(a) -> int:
    data = load_ledger(); since, until = parse_window_arg(a.since), parse_window_arg(a.until, end=True)
    skip = {c.upper() for c in (a.skip_category or []) + list(load_rules().get("skip_categories") or [])}
    act = [t for t in data["threads"].values() if (t.get("category") or "").upper() not in skip and (a.source == "all" or thread_source(t) == a.source)]
    win = lambda t: [m for m in t["messages"] if in_window(m.get("sent"), since, until)]; windowed = bool(since or until)
    key = lambda t: TIER_ORDER[priority_for_thread(t)[0]]
    new = sorted(sorted([t for t in act if t["status"] == "NEW" and (not windowed or win(t))], key=last_sent, reverse=True), key=key)
    inw = [t for t in act if win(t)] if windowed else act
    cnt = lambda s: sum(t["status"] == s for t in inw)
    asked = sorted(sorted([t for t in act if t["status"] == "ASKED"], key=lambda t: t.get("asked_at") or ""), key=key)
    if a.mark_surfaced:
        def mut(d):
            for t in new:
                x = d["threads"][t["thread_id"]]; tier, rn, clin = priority_for_thread(t); x.setdefault("surfaced_at", now_stamp()); x["priority"], x["priority_rule"] = tier, rn
                if clin: x["clinical"] = True
        update_ledger(mut)
    tiers = (load_rules().get("priority") or {}).get("tiers") or {"P1": "Do today", "P2": "This week", "P3": "Batch/delegate"}
    print(f"[scope: {f'window {a.since}..{a.until or chr(110)+chr(111)+chr(119)}' if windowed else 'whole ledger'}]  [skipped categories: {','.join(sorted(skip)) or '-'}]\nNEW ({len(new)}):")
    cur = None
    for t in new:
        tier = priority_for_thread(t)[0]
        if tier != cur: cur = tier; print(f"  [{tier} {tiers.get(tier, '')}]")
        note = f" [reopened: {t['reopen_note']}]" if t.get("reopened_from") and not priority_for_thread(t)[2] else ""
        print(f"- {tier} | {t['thread_id']} | {last_sent(t)} | {latest_inbound_sender(t)} | {subj_of(t)}{note}")
    print(f"\nFYI ({cnt('FYI')}) / IGNORE ({cnt('IGNORE')}): collapsed")
    if windowed:
        cl = [t for t in inw if t["status"] == "DONE" and t.get("done_reason") == "replied" and any(m.get("from_me") for m in win(t))]
        print(f"\nclosed by your replies ({len(cl)}):"); [print(f"- {t['thread_id']} | {last_sent(t)} | {t.get('display_subject')}") for t in cl]
    if a.mode in ("morning", "weekly"):   # ASKED items re-surface in morning/weekly only, never evening
        print(f"\nstill awaiting your answer ({len(asked)}):")
        for t in asked:
            q = "" if priority_for_thread(t)[2] else t.get("question") or ""
            print(f"- {priority_for_thread(t)[0]} | {t['thread_id']} | asked_at={t.get('asked_at')} | {subj_of(t)}" + (f" | Q: {q}" if q else "") + (f" | options: {t['options']}" if t.get("options") and q else ""))
    if a.mode == "weekly":
        now = datetime.now(); ag = [t for t in act if t["status"] in ("NEW", "ASKED") and stale(t, now, 3, "age")]; ws = [t for t in act if t["status"] == "WAITING" and stale(t, now, 7, "waiting")]
        print(f"\naging NEW/ASKED 3+ days ({len(ag)}):"); [print(f"- {priority_for_thread(t)[0]} | {t['thread_id']} | {t['status']} | {last_sent(t)} | {subj_of(t)}") for t in ag]
        print(f"\nwaiting 7+ days, nudge? ({len(ws)}):"); [print(f"- {t['thread_id']} | {subj_of(t)}") for t in ws]
    fo = sorted([t for t in act if ((t.get("folders") or {}).get(FOCUS_FOLDER) or {}).get("in") and not has_done_category(t["folders"][FOCUS_FOLDER].get("categories")) and t["status"] not in ("DONE", "IGNORE", "FYI")], key=last_sent, reverse=True)
    snap = (data["meta"].get("folder_snapshots") or {}).get(FOCUS_FOLDER) or {}
    print(f"\nFocus folder - open, no done category ({len(fo)}; snapshot {snap.get('at', 'never')}):")
    for t in fo: f = t["folders"][FOCUS_FOLDER]; print(f"- {priority_for_thread(t)[0]} | {t['thread_id']} | {t['status']} | {'flagged' if f.get('flagged') else 'unflagged'} | {subj_of(t)}")
    return 0

# --------------------------------- commands ---------------------------------
def cmd_ingest(a) -> int:
    raw, msgs = parse_ingest(Path(a.file), a.format); snap = sorted({r.get("folder_snapshot") for r in raw if isinstance(r, dict) and r.get("folder_snapshot")})
    def mut(d):
        m2 = msgs
        if snap:  # snapshot rows are list-only (no To/body): only seed threads for unknown conversations, never touch known ones
            known = {r.get("conversation_id") for r in raw if r.get("folder_snapshot") and thread_by_convid(d, r.get("conversation_id") or "")}
            m2 = [m for m in msgs if m.get("conversation_id") not in known]
        st = ingest_messages(d, m2, a.run, a.auto_ignore_newsletters); d["meta"]["last_ingest_run"] = a.run; d["meta"]["last_ingest_stats"] = st
        for f in snap: print(f"folder snapshot {f}:", apply_folder_snapshot(d, f, [r for r in raw if r.get("folder_snapshot") == f], a.run))
        print(f"ingest ok: run={a.run!r} messages={len(msgs)} added={st['added_messages']} dups={st['dup_messages']} new_threads={st['new_threads']} reopened={st['reopened']} total_threads={len(d['threads'])}")
    update_ledger(mut); return 0

def find_thread(d, tid):
    if tid not in d["threads"]: raise SystemExit(f"unknown thread {tid}")
    return d["threads"][tid]

def cmd_set_status(a) -> int:
    s = a.status.upper()
    if s not in STATUSES: raise SystemExit(f"status must be one of {STATUSES}")
    if s == "DONE" and (a.reason or "no_action") not in DONE_REASONS: raise SystemExit(f"DONE reason must be one of {DONE_REASONS}")
    def mut(d):
        th = find_thread(d, a.thread_id); it = {"item_id": f"{th['thread_id']}/{next_decision_letter(th)}", "status": s, "decided_at": now_stamp(), "source": a.source or "triage bot", "notes": a.note or ""}
        if s == "ASKED": it.update(asked_at=a.asked_at or now_stamp()[:10], question=a.question or "", options=a.options or "")
        if s == "DECIDED": it.update(decision=a.decision or "", decided_by=a.by or "owner")
        if s == "ACTING": it.update(owner=a.owner or "", action=a.action or "")
        if s == "WAITING": it.update(waiting_on=a.waiting_on or "", recheck_date=a.recheck or "")
        if s == "DONE": it["done_reason"] = a.reason or "no_action"
        if s == "IGNORE": it["ignore_rule"] = a.rule or "manual"
        th.setdefault("decisions", []).append(it); recompute_thread_status(th); th["status"] = s
        th.update({k: v for k, v in it.items() if k != "item_id"}); print(f"set-status ok: {th['thread_id']} -> {s} ({it['item_id']})")
    update_ledger(mut); return 0

def cmd_report(a) -> int:
    d = load_ledger()
    if a.thread: print(json.dumps(find_thread(d, a.thread), indent=2, ensure_ascii=False)); return 0
    c = {}; [c.__setitem__(t.get("status", "?"), c.get(t.get("status", "?"), 0) + 1) for t in d["threads"].values()]
    print(f"threads={len(d['threads'])} messages_indexed={len(d['message_index'])}\nstatus: " + ", ".join(f"{k}={c[k]}" for k in STATUSES if c.get(k)))
    for s in ("ASKED", "WAITING", "ACTING", "DECIDED"):
        rows = sorted((t for t in d["threads"].values() if t["status"] == s), key=lambda t: t["thread_id"])
        if rows: print(f"\n{s} ({len(rows)}):"); [print(f"- {t['thread_id']} | {t.get('display_subject')} | {t.get('decision') or t.get('waiting_on') or t.get('question') or ''}") for t in rows]
    return 0

def cmd_record_run(a) -> int:
    update_ledger(lambda d: d["runs"].append({"run": a.run, "window_start": a.since, "window_end": a.until, "mode": a.mode, "success": not a.failed,
                                              "recorded_at": now_stamp(), "note": a.note, "folders": [f.strip() for f in a.folders.split(",") if f.strip()]}))
    print(f"record-run ok: {a.run} {a.since}..{a.until} success={not a.failed}"); return 0

def cmd_last_run(a) -> int:
    ok = [r for r in load_ledger().get("runs") or [] if r.get("success") and r.get("window_end") and (not a.folder or a.folder in (r.get("folders") or ["inbox", "sent"]))]
    if not ok: print("no successful run recorded" + (f" covering {a.folder}" if a.folder else "")); return 1
    last = max(ok, key=lambda r: parse_window_arg(r["window_end"]))
    print((parse_window_arg(last["window_end"]) - timedelta(hours=a.overlap_hours)).strftime("%Y-%m-%dT%H:%M") if a.next_since else json.dumps(last)); return 0

def cmd_baseline(a) -> int:
    """First-run helper: close never-surfaced NEW threads older than --before as DONE(baseline_reviewed). Needs owner OK first."""
    before = parse_window_arg(a.before); ids = []
    def mut(d):
        for t in d["threads"].values():
            seen = t.get("surfaced_at") or t.get("asked_at") or any(x.get("status") in ("ASKED", "DECIDED", "ACTING", "WAITING") for x in t.get("decisions") or [])
            ls = parse_sent_dt(last_sent(t))
            if t["status"] == "NEW" and not seen and ls and ls < before:
                add_done(t, "baseline_reviewed", "baseline", a.note); ids.append(t["thread_id"])
    update_ledger(mut); print(f"baseline ok: closed {len(ids)} NEW threads older than {a.before}: {' '.join(ids)}"); return 0

SHEET_COLS = ["thread_id", "status", "display_subject", "norm_subject", "participants", "parent_thread_id", "asked_at", "decision", "decided_by",
              "decided_at", "source", "waiting_on", "recheck_date", "done_reason", "ignore_rule", "owner", "action", "message_count", "last_sent",
              "first_seen_run", "last_updated"]

def cmd_export_sheet(a) -> int:
    """TSV (header + one row per thread) on stdout, for overwriting the 'Ledger' tab of a Google Sheet mirror."""
    w = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n"); w.writerow(SHEET_COLS)
    for t in sorted(load_ledger()["threads"].values(), key=lambda t: t["thread_id"]):
        t = {**t, "participants": "; ".join(t.get("participants") or []), "message_count": len(t["messages"]), "last_sent": last_sent(t)}
        w.writerow([("" if t.get(c) is None else t.get(c)) for c in SHEET_COLS])
    return 0

def build_parser():
    p = argparse.ArgumentParser(description="Email ledger (thread status)"); sub = p.add_subparsers(dest="cmd", required=True)
    def add(name, fn, h, *args):
        sp = sub.add_parser(name, help=h); sp.set_defaults(func=fn)
        for flags, kw in args: sp.add_argument(*flags if isinstance(flags, tuple) else (flags,), **kw)
        return sp
    S = lambda *f, **kw: (f, kw)
    add("ingest", cmd_ingest, "Ingest JSON/TSV rows from the extractor", S("--run", required=True), S("--file", required=True),
        S("--format", choices=["auto", "json", "tsv"], default="auto"), S("--auto-ignore-newsletters", action="store_true"))
    add("classify", cmd_classify, "What to surface", S("--mode", choices=["morning", "evening", "weekly"], default="morning"), S("--since", default=""), S("--until", default=""),
        S("--mark-surfaced", action="store_true"), S("--skip-category", action="append", default=[]), S("--source", choices=["all", "outlook", "gmail"], default="all"))
    add("record-run", cmd_record_run, "Record a triage window", S("--run", required=True), S("--since", required=True), S("--until", required=True), S("--mode", default=""),
        S("--note", default=""), S("--failed", action="store_true"), S("--folders", default="inbox,sent"))
    add("last-run", cmd_last_run, "Last successful run (--next-since = window_end - overlap)", S("--next-since", action="store_true"), S("--overlap-hours", type=float, default=2.0), S("--folder", default=""))
    add("set-status", cmd_set_status, "Set status / add decision item", S("thread_id"), S("status"), S("--reason"), S("--rule"), S("--note", default=""), S("--source", default=""),
        S("--question", default=""), S("--options", default=""), S("--asked-at", default=""), S("--decision", default=""), S("--by", default=""), S("--owner", default=""),
        S("--action", default=""), S("--waiting-on", default=""), S("--recheck", default=""))
    add("report", cmd_report, "Summary or one thread as JSON", S("--thread", default=""))
    add("baseline", cmd_baseline, "Close old never-surfaced NEW threads (needs owner OK)", S("--before", required=True), S("--note", default="baseline reviewed with owner OK"))
    add("export-sheet-values", cmd_export_sheet, "TSV of all threads for the Sheet mirror")
    return p

def main(argv=None) -> int:
    a = build_parser().parse_args(argv); return a.func(a)

if __name__ == "__main__":
    sys.exit(main())
```

### `rules.example.json`
```json
{
  "version": 1,
  "_doc": "Copy to ~/email-ledger/rules.json. Patterns are case-insensitive regexes. A rule matches on sender_domains / sender_patterns / subject_patterns (OR; set require_all:true for AND). keep_new beats ignore/fyi.",
  "question_subject_patterns": ["\\?", "\\baction required\\b", "\\bdeadline\\b", "\\brsvp\\b"],
  "skip_categories": [],
  "keep_new": [
    {"name": "vendor_quote_reply", "sender_domains": ["vendor.example.com"], "subject_patterns": ["\\bquote\\b"], "require_all": true}
  ],
  "ignore": [
    {"name": "revised_schedule", "subject_patterns": ["\\brevised\\s+schedule\\b"]},
    {"name": "marketing_senders", "sender_domains": ["promo.example.com", "news.example.org"]}
  ],
  "fyi": [
    {"name": "department_seminars", "sender_patterns": ["seminars@dept\\.example\\.edu"], "subject_patterns": ["\\bseminar\\b", "\\bgrand rounds\\b"]}
  ],
  "priority": {
    "_doc": "First matching rule wins (P1 before P2 before P3). Unmatched NEW/ASKED = default_tier. FYI/IGNORE = P3. clinical:true redacts the subject in reports (use for patient/customer-sensitive mail).",
    "default_tier": "P2",
    "tiers": {"P1": "Do today", "P2": "This week", "P3": "Batch/delegate"},
    "rules": [
      {"tier": "P1", "name": "sensitive_directed", "clinical": true, "sender_patterns": ["nurse\\.name@example\\.org"], "subject_patterns": ["\\bpatient\\b", "\\blab results?\\b"]},
      {"tier": "P1", "name": "hard_deadlines", "subject_patterns": ["\\bdue (today|tomorrow)\\b", "\\bsubmission deadline\\b", "\\bballot\\b", "\\bcompliance\\b"]},
      {"tier": "P1", "name": "leadership_and_vips", "sender_patterns": ["boss\\.name@example\\.edu", "\\bchair\\b"]},
      {"tier": "P2", "name": "scheduling", "subject_patterns": ["\\bmeeting\\b", "\\binvit(e|ation)\\b", "\\bquote\\b"]},
      {"tier": "P3", "name": "announcements", "subject_patterns": ["\\bannouncement\\b", "\\bnewsletter\\b", "\\bFYI\\b"]}
    ]
  }
}
```

### `ledger_mirror_values.py`
```python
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
```

### `ingest.example.json`
```json
[
  {"sender": "Alex Rivera <alex@example.org>", "to": "you@example.edu; sam@example.org", "subject": "Budget form due Friday?",
   "sent": "2026-11-03 13:18:00", "conversation_id": "", "message_id": "", "from_me": false,
   "snippet": "Could you confirm by end of day Thursday?"}
]
```


---

# Part 2: Activity log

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
