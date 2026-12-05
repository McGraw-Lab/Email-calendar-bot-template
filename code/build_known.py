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
