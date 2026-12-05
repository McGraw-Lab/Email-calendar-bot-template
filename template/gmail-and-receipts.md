# Personal Gmail triage (connector, rules-first, token-lean)

**What it does / why it's token-efficient:** a script sorts each day's Gmail envelopes (sender, subject, snippet only) into buckets with deterministic rules, so the model sees only a handful of ambiguous messages and a ~10-line report, about 8-11 connector calls and 2-4k tokens per day instead of reading the inbox.

> **Starting code, not a finished product.** Save it on **your own computer**, run it yourself, and revise it. The rules are generic starters: run a read-only test week first and tune them to your mail.

**Save to:** `~/email-ledger/gmail/gmail_triage.py`, `build_known.py`, and `rules.json` (copy of `rules.gmail.example.json`). Surfaced threads are logged to the ledger (`ledger_core.py`, see the *email-ledger* skill). `parse.py` from the original toolkit is merged into `build_known.py` (`load()`).

## Hard limits
- Use the **Gmail connector only** (no browser). `gmail_triage.py` never calls Gmail itself: the agent fetches envelopes with `search_emails` (always `write_to_file: true`) and executes the label calls the script prints.
- The only changes allowed: **add labels** and **archive** (remove `INBOX`) via `update_email_labels`. Never trash, mark spam, delete, send, forward or draft (a draft only if the owner asks, only into Gmail Drafts).
- Bills (`BILL`), `KEEP-NO-SURFACE` and `AMBIGUOUS` messages are left untouched.
- Never read bodies in the routine. The model reads the script's summaries, not the raw envelope files.
- Keep sensitive information (health, legal, financial detail) out of reports, the ledger and logs: senders in `sensitive_sender_domains` appear only as "a sensitive sender", subject redacted, snippet never stored.
- If `plan` exits 3 (a known person, personal domain, appointment or protected bucket would be archived), apply nothing and report it.
- The **first bulk label/archive pass on a new account needs the owner's explicit OK** (run `plan --dry-run` and show it). After that, daily automatic labeling follows the approved rules.

## Setup
1. Edit CONFIG in `gmail_triage.py` (`BASE`, `OWNER_GMAIL`, `TZ_OFFSET_HOURS`, `TZ_LABEL`) and `build_known.py` (`SELF`, `EXCLUDE_SUBSTR`, `OUT_DEFAULT`).
2. Copy `rules.gmail.example.json` to `BASE/rules.json`; edit `self_addresses`, `personal_domains`, `sensitive_sender_domains`, the bank/bill/travel/junk domain lists, thresholds and the `label_map`. Rule order is significant (first match wins) and the appointment guard (R07b) must stay ahead of every junk rule. The engine special-cases rule ids starting `R04` (card-charge alerts) and `R09` (sign-in dedup).
3. Create the Gmail labels named in `label_map` (connector `create_label`), then save `{"<label name>": "<label id>"}` as `BASE/label-ids.json`.
4. Build `known-senders.json`: fetch `in:sent newer_than:1y` envelopes to `BASE/raw/sent_env_p*.txt`, then `python3 build_known.py 'BASE/raw/sent_env_p*.txt' BASE/known-senders.json`.
5. Optional `trips.json`: `{"trips": [{"name": "...", "start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}]}` from a trips calendar; card charges at or above the threshold inside a trip window (+/- `trip_pad_days`) are filed as travel receipts.

## Files and formats (all under `BASE`)
| File | Role |
|---|---|
| `rules.json` | rules + `label_map` + thresholds + changelog (bump `version` when you edit) |
| `known-senders.json` | `{version, sent_thread_ids[], manual_add[], senders{addr:{name,type person\|vendor,sent_count,last_sent}}}` |
| `label-ids.json` | label name to Gmail label id |
| `state.json` | `last_run_epoch` (start of next window), `last_run_ct`, `last_apply_log` |
| `seen-ids.json` | message ids already handled (dedupes overlapping windows) |
| `raw/env-YYYYMMDD-pN.txt` | envelope pages as saved by the connector. Expected JSON: `{"messages":[{"id","threadId","from","subject","snippet","date" (ISO, e.g. 2026-12-04T18:00:00Z),"labelIds":[...]}],"nextPageToken"}` (text around the JSON is tolerated). If your connector returns another shape, adapt `load_page()` |
| `runs/gmail-DATE.json` | classified records |
| `llm-overrides-DATE.json` | `{"<message id>": {"bucket": "...", "reason": "..."}}` for the ambiguous remainder |
| `apply-plan-DATE.json`, `apply-calls-DATE.json` | the plan and the `update_email_labels` calls |
| `apply-results-DATE.json` | what you executed: `[{"bucket","messageIds":[...],"ok":true,"changed":N,"error":""}]` |
| `apply-log-DATE.json` | results + undo info |

## Buckets and actions (`label_map`)
| Bucket | Meaning | Action |
|---|---|---|
| SURFACE-PERSONAL | real people, personal-domain senders, replies in your threads | label, keep in inbox |
| SURFACE-ACTION | forms, appointments, security/account alerts, problems with orders | label, keep in inbox |
| TRAVEL-RECEIPT / CHARGE-RECEIPT | travel vendors, rideshare, in-trip charges / other card charges at or above the threshold | label, keep |
| READING | research alerts, journal tables of contents | label, archive |
| ARCHIVE-JUNK | promotions, marketing, newsletters | label, archive |
| BILL, KEEP-NO-SURFACE, AMBIGUOUS | bills, ephemeral codes, policy notices, undecided | nothing |

Rule order (first match wins): self-sent, known person, replied thread, personal domain, card charge (threshold, travel/in-trip split), bills, rideshare, travel receipts, **appointment guard**, clinical/industry newsletters, junk domains, security/account, one-time codes, forms/appointments, receipts/shipping (problem words surface it), research reading, own digests, bulk Gmail category (promotions/social/forums), marketing wording, policy notices, default AMBIGUOUS. Fetch **all** inbox mail, including Promotions: the guard and personal-domain rules must see every sender before any junk rule.

## Daily procedure (D = today as YYYYMMDD; run from `BASE`)
1. **Window:** `SINCE=$(python3 -c "import json;print(json.load(open('state.json'))['last_run_epoch'])")`, `NOW=$(date +%s)`. First run: `date -d '26 hours ago' +%s`. Use epoch seconds in queries (`after:$SINCE`), never `after:YYYY/MM/DD` or `newer_than` (Gmail treats dates as UTC midnight).
2. **Fetch envelopes** (the only Gmail reads, ~3-5 calls): `search_emails {query: "in:inbox after:$SINCE", maxResults: 25, write_to_file: true}`; follow `nextPageToken`; copy each result file to `raw/env-$D-pN.txt`.
3. **Classify:** `python3 gmail_triage.py classify --pages "raw/env-$D-p*.txt" --since $SINCE --until $NOW --seen seen-ids.json --out runs/gmail-$D.json`
4. **Ambiguous remainder (usually 0-5):** `python3 gmail_triage.py ambiguous runs/gmail-$D.json --pages "raw/env-$D-p*.txt"`; decide each from header + snippet only, write `llm-overrides-$D.json`, rerun step 3 with `--overrides`. A sender that is ambiguous twice becomes a rule: edit `rules.json`, bump the version, add a changelog line.
5. **Trips** (only if receipts exist and `trips.json` is over 7 days old): refresh from the trips calendar with one list-events call.
6. **Plan + sanity:** `python3 gmail_triage.py plan runs/gmail-$D.json --out apply-plan-$D.json` (`--dry-run` previews; exit 3 = sanity failure).
7. **Batches:** `python3 gmail_triage.py batches apply-plan-$D.json --label-ids label-ids.json --out apply-calls-$D.json`; run each printed `update_email_labels` call (at most 1000 ids; only `INBOX` may be removed) and note `{"modified": N}`.
8. **Record:** write `apply-results-$D.json`, then `python3 gmail_triage.py record apply-plan-$D.json --results apply-results-$D.json --out apply-log-$D.json --seen seen-ids.json --state state.json --run-epoch $NOW` (state advances only if no batch failed). Undo: `python3 gmail_triage.py undo apply-log-$D.json`.
9. **Ledger:** `python3 gmail_triage.py ledger-rows runs/gmail-$D.json --pages "raw/env-$D-p*.txt" --out runs/ledger-ingest-gmail-$D.json`, then `python3 ../ledger_core.py ingest --run "gmail $D" --file runs/ledger-ingest-gmail-$D.json` (G-NNNN threads, category PERSONAL). Work-only views: `classify --skip-category PERSONAL`.
10. **Report** (after work items, at most ~10 lines, no sensitive detail):
```
Personal (Gmail), <since> to <now>: N new, A archived (J junk, R reading)
- Personal: <sender>: <gist / what you need to do>      (max 4 lines)
- Action: <sender>: <what to do, date if any>           (max 4 lines)
- Receipts: T travel (k in-trip), C charges, B bills untouched
```
11. **Weekly (Sunday):** refresh known senders (`search_emails in:sent after:<7d epoch>` to files, `build_known.py`); sample 10 junk-archived subjects for false positives.

## Adaptation notes
- Time zone: report times use `TZ_OFFSET_HOURS` (fixed offset; change it when daylight saving changes). Window math uses epoch seconds.
- Costs more than ~11 calls or ~4k tokens per day means rules are missing: add rules, do not read bodies.
- The scripts only print connector calls (`update_email_labels`) as JSON; map them to your connector's tool names if they differ.

## Code
### `gmail_triage.py`
```python
#!/usr/bin/env python3
"""Deterministic Gmail pre-filter + apply-plan builder (rules-first, token-lean).
This script NEVER calls Gmail. The agent fetches envelopes with the Gmail connector (search_emails, write_to_file=true),
runs this script, then executes the update_email_labels calls it prints. Archive = remove INBOX. Never trash/spam/delete/send.
Subcommands: classify | ambiguous | plan [--dry-run] (exit 3 = sanity failure) | batches | record | undo | ledger-rows
Envelope page format expected (a JSON file, possibly wrapped in text): {"messages":[{"id","threadId","from","subject","snippet",
"date"(ISO),"labelIds":[...]}],"nextPageToken"}; adapt load_page() if your connector returns a different shape."""
import argparse, glob, json, os, re, sys, collections, html
from datetime import datetime, timezone, timedelta

# ============================== CONFIG ==============================
BASE = os.path.expanduser(os.environ.get('GMAIL_TRIAGE_DIR', '~/email-ledger/gmail'))  # CHANGE ME: folder with rules.json, known-senders.json, state files
OWNER_GMAIL = 'you@example.com'  # CHANGE ME: the mailbox being triaged (goes in the ledger 'to' field)
TZ_OFFSET_HOURS = -6             # CHANGE ME: your UTC offset for report times (CST=-6, EST=-5, PST=-8; adjust for DST)
TZ_LABEL = 'CT'                  # CHANGE ME: label printed after times
RULES_FILE = 'rules.json'        # copy rules.gmail.example.json to BASE/rules.json
# =====================================================================
CT = timezone(timedelta(hours=TZ_OFFSET_HOURS))  # window math uses epoch seconds anyway

def load_page(path):
    s = open(path).read()
    i = min([x for x in (s.find('{'), s.find('[')) if x >= 0])
    j = max(s.rfind('}'), s.rfind(']'))
    d = json.loads(s[i:j+1])
    return {'messages': d} if isinstance(d, list) else d

def load_pages(pattern):
    msgs = {}
    for pat in pattern.split(','):
        for f in sorted(glob.glob(pat)):
            for m in load_page(f).get('messages', []):
                if 'from' in m: msgs[m['id']] = m
    return msgs

def addr_of(frm):
    m = re.search(r'<([^>]+)>', frm or '')
    return (m.group(1) if m else (frm or '')).strip().strip('"').lower()

def name_of(frm):
    n = re.sub(r'<[^>]*>', '', frm or '').strip().strip('"').strip()
    return n or addr_of(frm)

def category(m):
    for l in m.get('labelIds', []):
        if l.startswith('CATEGORY_'): return l[9:]
    return 'NONE'

def ct(datestr):
    return datetime.fromisoformat(datestr.replace('Z', '+00:00')).astimezone(CT)

def parse_when(v):
    if not v: return None
    if re.fullmatch(r'\d{9,11}', str(v)): return datetime.fromtimestamp(int(v), timezone.utc)
    d = datetime.fromisoformat(v)
    return d if d.tzinfo else d.replace(tzinfo=CT)

def base_domain(addr):
    parts = addr.split('@')[-1].split('.')
    return '.'.join(parts[-3:]) if len(parts) >= 3 and parts[-2] in ('co', 'com') and len(parts[-1]) == 2 else '.'.join(parts[-2:])

class Engine:
    def __init__(self, rules, known):
        self.r = rules; self.known = known
        self.persons = {a for a, v in known['senders'].items() if v['type'] == 'person'} | set(known.get('manual_add', []))
        self.sent_threads = set(known.get('sent_thread_ids', []))
        self.selfs = set(rules['self_addresses'])
        self.pdom = set(rules['personal_domains'])
        self.bulk = re.compile(rules['bulk_localpart_regex'], re.I)
        self.thr = rules['bank_alert_threshold_usd']
        self.trips = []
        tf = rules.get('trips_file')
        if tf:
            p = tf if os.path.isabs(tf) else os.path.join(BASE, tf)
            if os.path.exists(p):
                pad = timedelta(days=rules.get('trip_pad_days', 1))
                for t in json.load(open(p)).get('trips', []):
                    s = datetime.fromisoformat(t['start']).replace(tzinfo=CT) - pad
                    e = datetime.fromisoformat(t['end']).replace(tzinfo=CT) + timedelta(days=1) + pad
                    self.trips.append((s, e, t['name']))

    def trip_for(self, m):
        d = ct(m['date'])
        for s, e, n in self.trips:
            if s <= d < e: return n
        return None

    def classify(self, m):
        a = addr_of(m['from']); dom = a.split('@')[-1]
        subj = html.unescape(m.get('subject') or ''); snip = html.unescape(m.get('snippet') or '')
        cat = category(m); extra = {}
        if dom in self.r.get('sensitive_sender_domains', []): extra['sensitive'] = True
        for rule in self.r['rules']:
            rid = rule['id']; b = rule['bucket']
            if rid == 'R99-default':
                return b, rid, rule['reason'], extra
            if rule.get('from_is_self') and a not in self.selfs: continue
            if rule.get('known_sender_person') and a not in self.persons: continue
            if rule.get('in_sent_thread') and m['threadId'] not in self.sent_threads: continue
            if rule.get('from_domain_in_personal') and dom not in self.pdom: continue
            if rule.get('exclude_bulk_localpart') and self.bulk.match(a): continue
            if rule.get('exclude_known') and a in self.persons: continue
            if 'category_in' in rule and cat not in rule['category_in']: continue
            if 'exclude_category' in rule and cat in rule['exclude_category']: continue
            dm = rule.get('from_domain_regex'); fm = rule.get('from_regex')
            if dm or fm:
                ok = (dm and re.search(dm, dom, re.I)) or (fm and re.search(fm, a))
                if not ok: continue
            sm = None
            if 'subject_regex' in rule:
                sm = re.search(rule['subject_regex'], subj)
                if not sm: continue
            if 'subject_or_snippet_regex' in rule and not re.search(rule['subject_or_snippet_regex'], subj + ' ' + snip): continue
            reason = rule['reason']
            if rid.startswith('R04') and sm:
                amt = float(sm.group('amt').replace(',', '')); extra['amount_usd'] = amt
                extra['merchant'] = sm.group('merchant').strip()
                if rule.get('travel_merchant_regex') and re.search(rule['travel_merchant_regex'], extra['merchant']):
                    return b, rid, 'Card charge alert, travel merchant (any amount)', extra
                if amt < self.thr: return rule['below_threshold_bucket'], rid, f'Card charge alert below ${self.thr} threshold', extra
                trip = self.trip_for(m)
                if trip:
                    extra['trip'] = trip
                    return rule.get('in_trip_bucket', b), rid, f'Card charge >= ${self.thr} during trip window ({trip})', extra
                if rule.get('charge_bucket'):
                    return rule['charge_bucket'], rid, f'Card charge >= ${self.thr}, not travel, outside trip windows', extra
            if 'escalate_if_snippet_regex' in rule and re.search(rule['escalate_if_snippet_regex'], snip):
                return rule['escalate_bucket'], rid, reason + ' (escalated: severity)', extra
            if 'problem_regex' in rule and re.search(rule['problem_regex'], subj + ' ' + snip):
                return rule['problem_bucket'], rid, 'Receipt/shipping with problem wording', extra
            if 'action_regex' in rule and re.search(rule['action_regex'], subj + ' ' + snip, re.I):
                extra['has_ask'] = True
            return b, rid, reason, extra

def signin_dedup(rules, msgs, out):
    cfg = rules.get('signin_dedup')
    if not cfg: return 0
    alert = re.compile(cfg['alert_regex']); comp = re.compile(cfg['companion_regex'])
    win = cfg['window_minutes'] * 60; n = 0
    by_dom = collections.defaultdict(list)
    for m in msgs.values(): by_dom[base_domain(addr_of(m['from']))].append(m)
    for r in out:
        if r['bucket'] != 'SURFACE-ACTION' or not r['rule'].startswith('R09'): continue
        m = msgs[r['message_id']]
        if not alert.search(html.unescape(m.get('subject') or '')): continue
        t0 = ct(m['date']).timestamp()
        for o in by_dom[base_domain(r['sender'])]:
            if o['id'] == m['id']: continue
            if abs(ct(o['date']).timestamp() - t0) <= win and comp.search(html.unescape(o.get('subject') or '')) and not alert.search(o.get('subject') or ''):
                r.update(bucket=cfg['bucket'], rule=cfg['id'], reason=cfg['reason'] + f" (companion {o['id']})"); n += 1
                break
    return n

def cmd_classify(args):
    rules = json.load(open(args.rules)); known = json.load(open(args.known))
    eng = Engine(rules, known)
    msgs = load_pages(args.pages)
    if args.inbox_ids:
        ids = set()
        for pat in args.inbox_ids.split(','):
            for f in glob.glob(pat): ids |= {m['id'] for m in load_page(f).get('messages', [])}
        missing = ids - set(msgs)
        if missing: print(f'WARNING: {len(missing)} inbox ids have no envelope (fetch them): {sorted(missing)[:20]}', file=sys.stderr)
        msgs = {k: v for k, v in msgs.items() if k in ids}
    since = parse_when(args.since); until = parse_when(args.until)
    overrides = json.load(open(args.overrides)) if args.overrides else {}
    seen = set(json.load(open(args.seen))) if args.seen and os.path.exists(args.seen) else set()
    out = []
    for m in sorted(msgs.values(), key=lambda x: x['date']):
        d = ct(m['date'])
        if since and d < since: continue
        if until and d >= until: continue
        if m['id'] in seen: continue
        b, rid, reason, extra = eng.classify(m)
        src = 'rule'
        if m['id'] in overrides:
            o = overrides[m['id']]; b, reason, src = o['bucket'], o['reason'], 'llm'
            if rid != 'R99-default': src = 'llm-override'
        rec = {'message_id': m['id'], 'thread_id': m['threadId'], 'date_ct': d.strftime('%Y-%m-%d %H:%M ' + TZ_LABEL),
               'sender_name': name_of(m['from']), 'sender': addr_of(m['from']), 'subject': html.unescape(m.get('subject') or ''),
               'gmail_category': category(m), 'in_inbox': 'INBOX' in m.get('labelIds', []), 'bucket': b, 'rule': rid, 'decided_by': src, 'reason': reason}
        rec.update(extra)
        out.append(rec)
    nd = signin_dedup(rules, {r['message_id']: msgs[r['message_id']] for r in out}, out)
    for rec in out:
        if rec.get('sensitive'):
            rec['subject'] = '[redacted: sensitive sender]'; rec['sender_name'] = '[sensitive sender]'
    meta = {'rules_version': rules['version'], 'known_senders_version': known.get('version'), 'threshold_usd': rules['bank_alert_threshold_usd'],
            'since': args.since, 'until': args.until, 'count': len(out), 'signin_dedup_dropped': nd,
            'bucket_counts': dict(collections.Counter(r['bucket'] for r in out)),
            'decided_by': dict(collections.Counter(r['decided_by'] for r in out))}
    json.dump({'meta': meta, 'records': out}, open(args.out, 'w'), indent=1)
    print(json.dumps(meta, indent=1))

def cmd_ambiguous(args):
    d = json.load(open(args.file)); pages = load_pages(args.pages)
    for r in d['records']:
        if r['bucket'] == 'AMBIGUOUS' or (args.all_rule and r['rule'] == args.all_rule):
            sn = '' if r.get('sensitive') else html.unescape(pages.get(r['message_id'], {}).get('snippet', ''))[:110]
            print(r['message_id'], r['date_ct'][5:16], r['gmail_category'][:4], '|', r['sender'], '|', r['subject'][:70], '|', sn)

def sanity(rules, known, recs):
    persons = {a for a, v in known['senders'].items() if v['type'] == 'person'} | set(known.get('manual_add', []))
    pdom = set(rules['personal_domains'])
    appt = re.compile(rules.get('appointment_guard_regex', r'(?i)appointment'))
    fails = []
    for r in recs:
        if not r['archive']: continue
        dom = r['sender'].split('@')[-1]
        if r['sender'] in persons: fails.append(('known_correspondent_archived', r))
        if dom in pdom: fails.append(('personal_domain_archived', r))
        if appt.search(r['subject'] or ''): fails.append(('appointment_archived', r))
        if r['bucket'] in ('SURFACE-PERSONAL', 'SURFACE-ACTION', 'BILL', 'AMBIGUOUS', 'TRAVEL-RECEIPT', 'CHARGE-RECEIPT'):
            fails.append(('protected_bucket_archived', r))
    return [{'check': c, 'message_id': r['message_id'], 'sender': r['sender'], 'subject': r['subject'][:80], 'bucket': r['bucket']} for c, r in fails]

def cmd_plan(args):
    d = json.load(open(args.file)); rules = json.load(open(args.rules)); known = json.load(open(args.known))
    lm = rules['label_map']; recs = []
    for r in d['records']:
        spec = lm.get(r['bucket'], {'add': [], 'archive': False})
        add = list(spec['add']); remove = ['INBOX'] if spec.get('archive') and r.get('in_inbox', True) else []
        recs.append({'message_id': r['message_id'], 'thread_id': r['thread_id'], 'date_ct': r['date_ct'], 'sender': r['sender'],
                     'subject': r['subject'], 'bucket': r['bucket'], 'rule': r['rule'], 'add': add, 'remove': remove, 'archive': bool(remove)})
    fails = sanity(rules, known, recs)
    acts = [x for x in recs if x['add'] or x['remove']]
    summary = {'rules_version': rules['version'], 'source': args.file, 'messages': len(recs), 'actions': len(acts),
               'by_bucket': {b: {'count': n, 'add': lm.get(b, {}).get('add', []), 'archive': lm.get(b, {}).get('archive', False)}
                             for b, n in collections.Counter(x['bucket'] for x in recs).items()},
               'archive_count': sum(x['archive'] for x in recs), 'labels_needed': sorted({l for x in acts for l in x['add']}),
               'sanity': {'passed': not fails, 'failures': fails[:50]}}
    print(json.dumps(summary, indent=1))
    if not args.dry_run:
        json.dump({'summary': summary, 'plan': {x['message_id']: {'add': x['add'], 'remove': x['remove'], 'bucket': x['bucket']} for x in acts},
                   'records': recs}, open(args.out, 'w'), indent=1)
        print('wrote', args.out)
    if fails: print('SANITY CHECK FAILED - do not apply', file=sys.stderr); sys.exit(3)

def batch_groups(plan):
    g = collections.defaultdict(list)
    for mid, a in plan['plan'].items(): g[(tuple(a['add']), tuple(a['remove']), a['bucket'])].append(mid)
    return g

def cmd_batches(args):
    plan = json.load(open(args.plan))
    if not plan['summary']['sanity']['passed']: print('plan failed sanity; refusing'); sys.exit(3)
    ids = json.load(open(args.label_ids)); calls = []
    for (add, rem, bucket), mids in sorted(batch_groups(plan).items()):
        missing = [l for l in add if l not in ids]
        if missing: print('missing label ids:', missing); sys.exit(4)
        for i in range(0, len(mids), 1000):
            calls.append({'bucket': bucket, 'arguments': {'messageIds': mids[i:i+1000], 'addLabelIds': [ids[l] for l in add], 'removeLabelIds': list(rem)}})
    for c in calls:
        assert not set(c['arguments']['removeLabelIds']) - {'INBOX'}, 'only INBOX may be removed'
    print(json.dumps([{'bucket': c['bucket'], 'n': len(c['arguments']['messageIds']), 'add': c['arguments']['addLabelIds'], 'remove': c['arguments']['removeLabelIds']} for c in calls], indent=1))
    if not args.dry_run:
        out = args.out or args.plan.replace('.json', '.calls.json')
        json.dump(calls, open(out, 'w'), indent=1); print('wrote', out)

def cmd_record(args):
    plan = json.load(open(args.plan)); res = json.load(open(args.results))
    # results: list of {"bucket":..,"messageIds":[..],"ok":bool,"changed":N,"error":str}
    per = collections.defaultdict(lambda: {'planned': 0, 'succeeded': 0, 'failed': 0, 'errors': []})
    for (add, rem, bucket), mids in batch_groups(plan).items(): per[bucket]['planned'] += len(mids)
    ok_ids = set(); archived = []; labeled = collections.Counter()
    for r in res:
        b = per[r['bucket']]
        if r.get('ok'):
            b['succeeded'] += len(r['messageIds']); ok_ids |= set(r['messageIds'])
            for mid in r['messageIds']:
                a = plan['plan'][mid]
                for l in a['add']: labeled[l] += 1
                if 'INBOX' in a['remove']: archived.append(mid)
        else:
            b['failed'] += len(r['messageIds']); b['errors'].append(r.get('error'))
    log = {'applied_at_ct': datetime.now(CT).strftime('%Y-%m-%d %H:%M ' + TZ_LABEL), 'plan': args.plan, 'rules_version': plan['summary']['rules_version'],
           'per_bucket': per, 'labeled_per_label': labeled, 'archived_count': len(archived), 'calls': res,
           'undo': {'how': 'update_email_labels messageIds=<archived_ids> addLabelIds=["INBOX"]; then removeLabelIds=[<label id>] per label group (see label_ids)',
                    'archived_ids': sorted(archived),
                    'labels_added': {mid: plan['plan'][mid]['add'] for mid in sorted(ok_ids)}}}
    json.dump(log, open(args.out, 'w'), indent=1, default=dict); print(json.dumps({'per_bucket': per, 'labeled_per_label': labeled, 'archived': len(archived)}, indent=1, default=dict))
    if args.seen:
        seen = set(json.load(open(args.seen))) if os.path.exists(args.seen) else set()
        seen |= ok_ids | {r['message_id'] for r in plan['records'] if not r['add'] and not r['remove']}
        json.dump(sorted(seen)[-20000:], open(args.seen, 'w'))
    if args.state and args.run_epoch:
        st = json.load(open(args.state)) if os.path.exists(args.state) else {}
        if not any(per[b]['failed'] for b in per):
            st['last_run_epoch'] = int(args.run_epoch)
            st['last_run_ct'] = datetime.fromtimestamp(int(args.run_epoch), CT).strftime('%Y-%m-%d %H:%M ' + TZ_LABEL)
        st['last_apply_log'] = args.out
        json.dump(st, open(args.state, 'w'), indent=1)

def cmd_undo(args):
    log = json.load(open(args.log)); ids = log['undo']['archived_ids']
    print(json.dumps({'tool': 'update_email_labels', 'arguments': {'messageIds': ids, 'addLabelIds': ['INBOX']}}, indent=1))
    g = collections.defaultdict(list)
    for mid, labs in log['undo']['labels_added'].items():
        for l in labs: g[l].append(mid)
    for l, mids in g.items(): print(json.dumps({'tool': 'update_email_labels', 'label_name': l, 'arguments': {'messageIds': mids, 'removeLabelIds': ['<id of ' + l + '>']}}))

def cmd_ledger_rows(args):
    """SURFACE-PERSONAL/ACTION records -> ledger_core.py ingest JSON rows (source gmail, category PERSONAL). Sensitive-sender safe:
    sensitive (health) senders become '[sensitive sender]', subject redacted, no snippet."""
    d = json.load(open(args.file)); pages = load_pages(args.pages) if args.pages else {}
    rows = []
    for r in d['records']:
        if r['bucket'] not in ('SURFACE-PERSONAL', 'SURFACE-ACTION'): continue
        m = pages.get(r['message_id'], {}); sens = r.get('sensitive')
        rows.append({'sender': '[sensitive sender]' if sens else (r['sender'] if r['sender_name'] == r['sender'] else f"{r['sender_name']} <{r['sender']}>"),
                     'to': OWNER_GMAIL, 'subject': r['subject'],
                     'sent': ct(m['date']).strftime('%Y-%m-%d %H:%M:%S') if m else r['date_ct'][:16] + ':00',
                     'conversation_id': r['thread_id'], 'message_id': r['message_id'], 'from_me': False,
                     'snippet': '' if sens else re.sub(r'\s+', ' ', html.unescape(m.get('snippet', '')).replace('\u200c', '').replace('\u034f', ''))[:160].strip(),
                     'source': 'gmail', 'category': 'PERSONAL', 'gmail_bucket': r['bucket']})
    json.dump(rows, open(args.out, 'w'), indent=1); print(f'{len(rows)} rows ->', args.out)

if __name__ == '__main__':
    p = argparse.ArgumentParser(); s = p.add_subparsers(dest='cmd')
    R = f'{BASE}/{RULES_FILE}'; K = f'{BASE}/known-senders.json'
    c = s.add_parser('classify'); c.add_argument('--pages', required=True); c.add_argument('--since'); c.add_argument('--until'); c.add_argument('--out', required=True)
    c.add_argument('--rules', default=R); c.add_argument('--known', default=K); c.add_argument('--overrides'); c.add_argument('--inbox-ids')
    c.add_argument('--seen', help='JSON list of already-processed message ids (skipped; updated only by record)')
    a = s.add_parser('ambiguous'); a.add_argument('file'); a.add_argument('--pages', required=True); a.add_argument('--all-rule')
    pl = s.add_parser('plan'); pl.add_argument('file'); pl.add_argument('--out'); pl.add_argument('--dry-run', action='store_true')
    pl.add_argument('--rules', default=R); pl.add_argument('--known', default=K)
    b = s.add_parser('batches'); b.add_argument('plan'); b.add_argument('--label-ids', required=True); b.add_argument('--out'); b.add_argument('--dry-run', action='store_true')
    r = s.add_parser('record'); r.add_argument('plan'); r.add_argument('--results', required=True); r.add_argument('--out', required=True)
    r.add_argument('--seen'); r.add_argument('--state'); r.add_argument('--run-epoch')
    u = s.add_parser('undo'); u.add_argument('log')
    lr = s.add_parser('ledger-rows'); lr.add_argument('file'); lr.add_argument('--pages'); lr.add_argument('--out', required=True)
    args = p.parse_args()
    if not args.cmd: p.print_help(); sys.exit(2)
    if args.cmd == 'plan' and not args.dry_run and not args.out: p.error('plan needs --out unless --dry-run')
    {'classify': cmd_classify, 'ambiguous': cmd_ambiguous, 'plan': cmd_plan, 'batches': cmd_batches, 'record': cmd_record, 'undo': cmd_undo, 'ledger-rows': cmd_ledger_rows}[args.cmd](args)
```

### `build_known.py`
```python
#!/usr/bin/env python3
"""Build known-senders.json from saved in:sent envelope pages (search_emails write_to_file output).
Usage: build_known.py '<glob of sent envelope pages>' [out.json]. Run weekly; merge manually into manual_add if needed."""
import sys, glob, json, re, os

# ============================== CONFIG ==============================
SELF = {'you@example.com', 'you@example.edu'}                  # CHANGE ME: all your own addresses (never listed as known senders)
EXCLUDE_SUBSTR = ('tasks.example-tool.com', 'slack.com')       # CHANGE ME: automation inboxes whose addresses you 'send' to
OUT_DEFAULT = os.path.expanduser('~/email-ledger/gmail/known-senders.json')  # CHANGE ME
# =====================================================================
EM = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
ROLE = re.compile(r'^(support|hello|help|remittance|noreply|no-reply|info|team|billing|contact|orders?)@')

def load(f):  # tolerant: envelope file may be wrapped in text
    s = open(f).read(); return json.loads(s[s.index('{'):s.rindex('}') + 1])

def main(pattern, out_path):
    sent = []
    for f in sorted(glob.glob(pattern)): sent += load(f)['messages']
    known = {}
    for m in sent:
        for part in re.split(r',\s*(?=(?:[^"]*"[^"]*")*[^"]*$)', m['to']):
            for a in EM.findall(part):
                a = a.lower()
                if a in SELF or any(x in a for x in EXCLUDE_SUBSTR): continue
                nm = re.sub(r'<[^>]*>', '', part).replace(a, '').strip().strip('"').strip() or None
                k = known.setdefault(a, {'name': nm, 'type': 'vendor' if ROLE.match(a) else 'person', 'sent_count': 0, 'last_sent': ''})
                k['sent_count'] += 1; k['last_sent'] = max(k['last_sent'], m['date'][:10])
    out = {'version': 1, 'built': sent[0]['date'][:10] if sent else None, 'window': 'in:sent newer_than:1y',
           'method': 'To: addresses of sent mail (connector envelope omits Cc). Role addresses (support@, noreply@...) are typed vendor, not a personal signal. '
                     'sent_thread_ids = threads you wrote in (reply signal). manual_add = people to treat as known without having emailed them.',
           'sent_messages_scanned': len(sent), 'sent_thread_ids': sorted({m['threadId'] for m in sent}), 'manual_add': [], 'senders': dict(sorted(known.items()))}
    json.dump(out, open(out_path, 'w'), indent=1); return out

if __name__ == '__main__':
    if len(sys.argv) < 2: sys.exit(__doc__)
    o = main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else OUT_DEFAULT)
    for a, v in o['senders'].items(): print(a, v['type'], v['sent_count'], v['name'])
```

### `rules.gmail.example.json`
```json
{
 "version": "1.0.0",
 "changelog": [{"version": "1.0.0", "note": "Starter rules. Tune on a 7-day read-only test run before enabling label/archive; bump version when you add rules."}],
 "account": "you@example.com",
 "timezone": "America/Chicago",
 "self_addresses": ["you@example.com", "you@example.edu"],
 "fetch": {"envelope_query": "in:inbox after:{SINCE_EPOCH}", "page_size": 25, "dedupe_by": "message id against seen-ids.json"},
 "bank_alert_threshold_usd": 25,
 "personal_domains": ["gmail.com", "googlemail.com", "icloud.com", "me.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "aol.com", "proton.me"],
 "bulk_localpart_regex": "^(no-?reply|noreply|do-?not-?reply|notifications?|news(letter)?|marketing|promo(tions)?|offers|deals|info|hello|updates?|alerts?|mailer|digest|team|contact|support|community|reply)([-.+_].*)?@",
 "sensitive_sender_domains": ["clinic.example.org", "patientportal.example.com"],
 "sensitive_note": "Mail from these domains is health/sensitive: reports show 'a sensitive sender', subject redacted, snippet never quoted.",
 "trips_file": "trips.json",
 "trip_pad_days": 1,
 "label_map": {"SURFACE-PERSONAL": {"add": ["Assistant/Personal"], "archive": false}, "SURFACE-ACTION": {"add": ["Assistant/Action"], "archive": false}, "TRAVEL-RECEIPT": {"add": ["Travel/Receipts"], "archive": false}, "CHARGE-RECEIPT": {"add": ["Receipts/Charges"], "archive": false}, "READING": {"add": ["Reading"], "archive": true}, "ARCHIVE-JUNK": {"add": ["Assistant/Junk-archived"], "archive": true}, "BILL": {"add": [], "archive": false, "note": "leave untouched"}, "KEEP-NO-SURFACE": {"add": [], "archive": false}, "AMBIGUOUS": {"add": [], "archive": false, "note": "never act on undecided mail"}},
 "signin_dedup": {"id": "R09d-signin-dedup", "window_minutes": 30, "alert_regex": "(?i)(new sign-?in|new login|sign-?in alert|new device)", "companion_regex": "(?i)(order|welcome|receipt|confirm|your purchase)", "bucket": "KEEP-NO-SURFACE", "reason": "Sign-in alert paired with an order/welcome email from the same service within 30 min (self-initiated)"},
 "appointment_guard_regex": "(?i)(appointment|reservation|reschedul|check-?in (time|for)|your visit)",
 "rules": [
  {"id": "R00b-self-other", "bucket": "SURFACE-PERSONAL", "from_is_self": true, "reason": "Mail you sent from another of your addresses"},
  {"id": "R01-known-person", "bucket": "SURFACE-PERSONAL", "known_sender_person": true, "action_regex": "\\?|please|can you|could you|let me know|deadline|due |rsvp|sign|confirm", "reason": "Sender is a known correspondent (you emailed them in the last year)"},
  {"id": "R02-replied-thread", "bucket": "SURFACE-PERSONAL", "in_sent_thread": true, "exclude_bulk_localpart": true, "reason": "Reply in a thread you wrote in"},
  {"id": "R03-personal-domain", "bucket": "SURFACE-PERSONAL", "from_domain_in_personal": true, "exclude_bulk_localpart": true, "reason": "Personal-domain sender, not a bulk local-part"},
  {"id": "R04-bank-charge", "bucket": "TRAVEL-RECEIPT", "from_domain_regex": "(^|\\.)(chase\\.com|americanexpress\\.com|capitalone\\.com|citi\\.com|discover\\.com|bankofamerica\\.com)$", "subject_regex": "(?i)you made an? \\$(?P<amt>[\\d,]+\\.\\d{2}) transaction with (?P<merchant>.+)$", "below_threshold_bucket": "KEEP-NO-SURFACE", "travel_merchant_regex": "(?i)(lyft|uber|taxi|united|delta|southwest|airline|hotel|hilton|marriott|hyatt|airbnb|expedia|amtrak|hertz|avis|parking)", "charge_bucket": "CHARGE-RECEIPT", "in_trip_bucket": "TRAVEL-RECEIPT", "reason": "Card charge alert (rule id MUST start with R04: the engine special-cases it)"},
  {"id": "R05-bills", "bucket": "BILL", "from_domain_regex": "(^|\\.)(utility\\.example\\.com|bank\\.example\\.com|insurer\\.example\\.com)$", "reason": "Bill / autopay / statement (left untouched)"},
  {"id": "R06-rideshare-receipt", "bucket": "TRAVEL-RECEIPT", "from_domain_regex": "(^|\\.)(lyftmail\\.com|lyft\\.com|uber\\.com)$", "subject_regex": "(?i)(your ride with|trip with|ride receipt|receipt)", "reason": "Rideshare receipt"},
  {"id": "R07-travel-receipt", "bucket": "TRAVEL-RECEIPT", "from_domain_regex": "(^|\\.)(united\\.com|delta\\.com|aa\\.com|southwest\\.com|marriott\\.com|hilton\\.com|hyatt\\.com|airbnb\\.com|expedia\\.com|amtrak\\.com)$", "subject_regex": "(?i)(etic?ket|receipt|booking confirmation|itinerary|folio|your (stay|reservation|rental)|invoice)", "reason": "Travel booking/receipt"},
  {"id": "R07b-appointment-guard", "bucket": "SURFACE-ACTION", "subject_regex": "(?i)(appointment (confirmation|confirmed|reminder|scheduled)|reservation (booked|confirmed|reminder)|your reservation)", "reason": "Appointment/reservation logistics (guard runs BEFORE every junk rule)"},
  {"id": "R08-junk-domain", "bucket": "ARCHIVE-JUNK", "from_domain_regex": "((promo|deals|shop)\\.example\\.com|annoying-newsletter\\.example\\.org)$", "exclude_known": true, "reason": "Approved junk sender domains"},
  {"id": "R09-security-action", "bucket": "SURFACE-ACTION", "subject_regex": "(?i)(security alert|new sign-?in|password (was )?(reset|changed)|suspicious|payment (failed|declined)|account (locked|suspended)|action required)", "reason": "Account/security alert to check"},
  {"id": "R10-otp-ephemeral", "bucket": "KEEP-NO-SURFACE", "subject_regex": "(?i)(verification code|one[- ]time|login code|magic link|verify your email|welcome to)", "reason": "Self-initiated code/link; ephemeral"},
  {"id": "R11-forms-appointments", "bucket": "SURFACE-ACTION", "subject_regex": "(?i)(document request|please (sign|complete|review)|signature (requested|needed)|e-?sign|registration (due|deadline)|rsvp|deadline|open enrollment|taxes due)", "exclude_category": ["PROMOTIONS", "SOCIAL"], "reason": "Form/logistics needing input"},
  {"id": "R12-receipts-shipping", "bucket": "KEEP-NO-SURFACE", "subject_regex": "(?i)(receipt|order (#|confirmed|confirmation)|your order|shipped|out for delivery|delivered|tracking)", "problem_regex": "(?i)(delay|problem|issue|failed|unable|cancel+ed|refund|missing|damaged|declined)", "problem_bucket": "SURFACE-ACTION", "exclude_category": ["PROMOTIONS", "SOCIAL"], "reason": "Receipt/shipping notice (surface only with problem wording)"},
  {"id": "R13a-research-reading", "bucket": "READING", "from_domain_regex": "(pubmed|ncbi\\.nlm\\.nih\\.gov|biorxiv\\.org|arxiv\\.org|nature\\.com|science\\.org)$", "from_regex": "(?i)(scholaralerts-noreply@google\\.com)", "reason": "Research alert / journal TOC (label Reading, archive)"},
  {"id": "R15-bulk-category", "bucket": "ARCHIVE-JUNK", "category_in": ["PROMOTIONS", "SOCIAL", "FORUMS"], "reason": "Gmail Promotions/Social/Forums category"},
  {"id": "R16-marketing-heuristic", "bucket": "ARCHIVE-JUNK", "exclude_known": true, "subject_or_snippet_regex": "(?i)(\\d+% off|\\bsale\\b|free shipping|promo code|limited time|last chance|shop now|newsletter|webinar|special offer|discount|subscribe)", "reason": "Marketing/newsletter wording"},
  {"id": "R17-policy-notices", "bucket": "KEEP-NO-SURFACE", "subject_regex": "(?i)(privacy policy|terms of (use|service)|policy update|updated our terms)", "reason": "Policy/terms notice"},
  {"id": "R99-default", "bucket": "AMBIGUOUS", "reason": "No deterministic rule matched; the LLM judges on header+snippet only"}
 ]
}
```


---

# Part 2: Travel receipt intake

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
