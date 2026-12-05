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
