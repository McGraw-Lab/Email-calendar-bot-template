# Personal Gmail triage and travel receipts

**What it does / why it's token-efficient:** rules sort each day's envelopes (sender/subject/snippet), so the model sees a few ambiguous messages and a ~10-line report (~8-11 calls, 2-4k tokens).

Test rules read-only first. **Save to** `~/email-ledger/gmail/`. Never calls Gmail: fetch envelopes with `search_emails` (`write_to_file: true`) and run the printed `update_email_labels` calls.

Only add labels and archive (remove `INBOX`). Never trash, spam, delete, or send. Leave BILL, KEEP-NO-SURFACE, and AMBIGUOUS untouched. If `plan` exits 3, apply nothing. First bulk pass needs OK.

Edit CONFIG. Write `rules.json` (ordered rules; appointment guard before junk; `R04`/`R09` are special-cased). Create labels; `label-ids.json`; `build_known.py` from `in:sent`. Envelope JSON: `{messages:[{id,threadId,from,subject,snippet,date,labelIds}]}`.

Daily: window from `state.json` `last_run_epoch` as epoch seconds; `classify`, resolve AMBIGUOUS, `plan`, `batches`, apply, `record`, `ledger-rows` + ingest (G-NNNN, PERSONAL). Sunday: refresh known senders.

## Travel receipt intake (spec only — script not packed)

**What it does / why it's token-efficient:** scans already-fetched metadata (no mail calls) into deduped `intake.jsonl` lines.

CLI: `--gmail-run` / `--gmail-pages` / `--outlook-list` (`date | sender | subject | message_id`). Dedupes on `(source, message_id)`. CONFIG: timezone, path, vendor domain regexes. Nightly after Gmail classify; Sunday one Outlook vendor search; monthly `label:travel-receipts` safety net.

## Code

### `gmail_triage.py`
```python
#!/usr/bin/env python3
import argparse,glob,json,os,re,sys,collections,html
from datetime import datetime,timezone,timedelta
# ============================== CONFIG ==============================
BASE = os.path.expanduser(os.environ.get('GMAIL_TRIAGE_DIR', '~/email-ledger/gmail'))  # CHANGE ME: folder with rules.json, known-senders.json, state files
OWNER_GMAIL = 'you@example.com'  # CHANGE ME: the mailbox being triaged (goes in the ledger 'to' field)
TZ_OFFSET_HOURS = -6             # CHANGE ME: your UTC offset for report times (CST=-6, EST=-5, PST=-8; adjust for DST)
TZ_LABEL = 'CT'                  # CHANGE ME: label printed after times
RULES_FILE = 'rules.json'        # copy rules.gmail.example.json to BASE/rules.json
# =====================================================================
_A5='ledger-rows'
_A4='store_true'
_A3='--dry-run'
_A2='ambiguous'
_A1='labels_added'
_A0='archived_ids'
_z='sanity'
_y='source'
_x='SURFACE-PERSONAL'
_w='AMBIGUOUS'
_v='[sensitive sender]'
_u='in_inbox'
_t='gmail_category'
_s='threadId'
_r='R99-default'
_q='bank_alert_threshold_usd'
_p='personal_domains'
_o='manual_add'
_n='person'
_m='senders'
_l='labelIds'
_k='file'
_j='--pages'
_i='addLabelIds'
_h='summary'
_g=False
_f='version'
_e='%Y-%m-%d %H:%M '
_d='SURFACE-ACTION'
_c='removeLabelIds'
_b='rules_version'
_a='sender_name'
_Z='thread_id'
_Y='sensitive'
_X='snippet'
_W='messages'
_V='--out'
_U='undo'
_T='INBOX'
_S='date_ct'
_R='reason'
_Q='from'
_P='records'
_O='rule'
_N='date'
_M='arguments'
_L='archive'
_K='w'
_J='messageIds'
_I='remove'
_H='plan'
_G=True
_F='id'
_E='sender'
_D='add'
_C='message_id'
_B='subject'
_A='bucket'
CT=timezone(timedelta(hours=TZ_OFFSET_HOURS))
def load_page(path):A=open(path).read();C=min([A for A in(A.find('{'),A.find('['))if A>=0]);D=max(A.rfind('}'),A.rfind(']'));B=json.loads(A[C:D+1]);return{_W:B}if isinstance(B,list)else B
def load_pages(pattern):
	B={}
	for C in pattern.split(','):
		for D in sorted(glob.glob(C)):
			for A in load_page(D).get(_W,[]):
				if _Q in A:B[A[_F]]=A
	return B
def addr_of(frm):A=re.search('<([^>]+)>',frm or'');return(A.group(1)if A else frm or'').strip().strip('"').lower()
def name_of(frm):A=re.sub('<[^>]*>','',frm or'').strip().strip('"').strip();return A or addr_of(frm)
def category(m):
	for A in m.get(_l,[]):
		if A.startswith('CATEGORY_'):return A[9:]
	return'NONE'
def ct(datestr):return datetime.fromisoformat(datestr.replace('Z','+00:00')).astimezone(CT)
def parse_when(v):
	if not v:return
	if re.fullmatch('\\d{9,11}',str(v)):return datetime.fromtimestamp(int(v),timezone.utc)
	A=datetime.fromisoformat(v);return A if A.tzinfo else A.replace(tzinfo=CT)
def base_domain(addr):B='.';A=addr.split('@')[-1].split(B);return B.join(A[-3:])if len(A)>=3 and A[-2]in('co','com')and len(A[-1])==2 else B.join(A[-2:])
class Engine:
	def __init__(A,rules,known):
		C=known;B=rules;A.r=B;A.known=C;A.persons={A for(A,B)in C[_m].items()if B['type']==_n}|set(C.get(_o,[]));A.sent_threads=set(C.get('sent_thread_ids',[]));A.selfs=set(B['self_addresses']);A.pdom=set(B[_p]);A.bulk=re.compile(B['bulk_localpart_regex'],re.I);A.thr=B[_q];A.trips=[];D=B.get('trips_file')
		if D:
			F=D if os.path.isabs(D)else os.path.join(BASE,D)
			if os.path.exists(F):
				G=timedelta(days=B.get('trip_pad_days',1))
				for E in json.load(open(F)).get('trips',[]):H=datetime.fromisoformat(E['start']).replace(tzinfo=CT)-G;I=datetime.fromisoformat(E['end']).replace(tzinfo=CT)+timedelta(days=1)+G;A.trips.append((H,I,E['name']))
	def trip_for(A,m):
		B=ct(m[_N])
		for(C,D,E)in A.trips:
			if C<=B<D:return E
	def classify(C,m):
		Z='action_regex';Y='problem_regex';X='escalate_if_snippet_regex';W='charge_bucket';V='travel_merchant_regex';U='subject_or_snippet_regex';T='subject_regex';S='exclude_category';R='category_in';N='merchant';E=addr_of(m[_Q]);J=E.split('@')[-1];G=html.unescape(m.get(_B)or'');H=html.unescape(m.get(_X)or'');O=category(m);B={}
		if J in C.r.get('sensitive_sender_domains',[]):B[_Y]=_G
		for A in C.r['rules']:
			D=A[_F];I=A[_A]
			if D==_r:return I,D,A[_R],B
			if A.get('from_is_self')and E not in C.selfs:continue
			if A.get('known_sender_person')and E not in C.persons:continue
			if A.get('in_sent_thread')and m[_s]not in C.sent_threads:continue
			if A.get('from_domain_in_personal')and J not in C.pdom:continue
			if A.get('exclude_bulk_localpart')and C.bulk.match(E):continue
			if A.get('exclude_known')and E in C.persons:continue
			if R in A and O not in A[R]:continue
			if S in A and O in A[S]:continue
			K=A.get('from_domain_regex');L=A.get('from_regex')
			if K or L:
				a=K and re.search(K,J,re.I)or L and re.search(L,E)
				if not a:continue
			F=None
			if T in A:
				F=re.search(A[T],G)
				if not F:continue
			if U in A and not re.search(A[U],G+' '+H):continue
			P=A[_R]
			if D.startswith('R04')and F:
				Q=float(F.group('amt').replace(',',''));B['amount_usd']=Q;B[N]=F.group(N).strip()
				if A.get(V)and re.search(A[V],B[N]):return I,D,'Card charge alert, travel merchant (any amount)',B
				if Q<C.thr:return A['below_threshold_bucket'],D,f"Card charge alert below ${C.thr} threshold",B
				M=C.trip_for(m)
				if M:B['trip']=M;return A.get('in_trip_bucket',I),D,f"Card charge >= ${C.thr} during trip window ({M})",B
				if A.get(W):return A[W],D,f"Card charge >= ${C.thr}, not travel, outside trip windows",B
			if X in A and re.search(A[X],H):return A['escalate_bucket'],D,P+' (escalated: severity)',B
			if Y in A and re.search(A[Y],G+' '+H):return A['problem_bucket'],D,'Receipt/shipping with problem wording',B
			if Z in A and re.search(A[Z],G+' '+H,re.I):B['has_ask']=_G
			return I,D,P,B
def signin_dedup(rules,msgs,out):
	A=rules.get('signin_dedup')
	if not A:return 0
	E=re.compile(A['alert_regex']);H=re.compile(A['companion_regex']);I=A['window_minutes']*60;F=0;G=collections.defaultdict(list)
	for B in msgs.values():G[base_domain(addr_of(B[_Q]))].append(B)
	for C in out:
		if C[_A]!=_d or not C[_O].startswith('R09'):continue
		B=msgs[C[_C]]
		if not E.search(html.unescape(B.get(_B)or'')):continue
		J=ct(B[_N]).timestamp()
		for D in G[base_domain(C[_E])]:
			if D[_F]==B[_F]:continue
			if abs(ct(D[_N]).timestamp()-J)<=I and H.search(html.unescape(D.get(_B)or''))and not E.search(D.get(_B)or''):C.update(bucket=A[_A],rule=A[_F],reason=A[_R]+f" (companion {D[_F]})");F+=1;break
	return F
def cmd_classify(args):
	K='decided_by';A=args;F=json.load(open(A.rules));L=json.load(open(A.known));U=Engine(F,L);E=load_pages(A.pages)
	if A.inbox_ids:
		G=set()
		for V in A.inbox_ids.split(','):
			for W in glob.glob(V):G|={A[_F]for A in load_page(W).get(_W,[])}
		H=G-set(E)
		if H:print(f"WARNING: {len(H)} inbox ids have no envelope (fetch them): {sorted(H)[:20]}",file=sys.stderr)
		E={A:B for(A,B)in E.items()if A in G}
	M=parse_when(A.since);N=parse_when(A.until);O=json.load(open(A.overrides))if A.overrides else{};X=set(json.load(open(A.seen)))if A.seen and os.path.exists(A.seen)else set();C=[]
	for B in sorted(E.values(),key=lambda x:x[_N]):
		I=ct(B[_N])
		if M and I<M:continue
		if N and I>=N:continue
		if B[_F]in X:continue
		P,Q,R,Y=U.classify(B);J=_O
		if B[_F]in O:
			S=O[B[_F]];P,R,J=S[_A],S[_R],'llm'
			if Q!=_r:J='llm-override'
		D={_C:B[_F],_Z:B[_s],_S:I.strftime(_e+TZ_LABEL),_a:name_of(B[_Q]),_E:addr_of(B[_Q]),_B:html.unescape(B.get(_B)or''),_t:category(B),_u:_T in B.get(_l,[]),_A:P,_O:Q,K:J,_R:R};D.update(Y);C.append(D)
	Z=signin_dedup(F,{A[_C]:E[A[_C]]for A in C},C)
	for D in C:
		if D.get(_Y):D[_B]='[redacted: sensitive sender]';D[_a]=_v
	T={_b:F[_f],'known_senders_version':L.get(_f),'threshold_usd':F[_q],'since':A.since,'until':A.until,'count':len(C),'signin_dedup_dropped':Z,'bucket_counts':dict(collections.Counter(A[_A]for A in C)),K:dict(collections.Counter(A[K]for A in C))};json.dump({'meta':T,_P:C},open(A.out,_K),indent=1);print(json.dumps(T,indent=1))
def cmd_ambiguous(args):
	C='|';B=args;D=json.load(open(B.file));E=load_pages(B.pages)
	for A in D[_P]:
		if A[_A]==_w or B.all_rule and A[_O]==B.all_rule:F=''if A.get(_Y)else html.unescape(E.get(A[_C],{}).get(_X,''))[:110];print(A[_C],A[_S][5:16],A[_t][:4],C,A[_E],C,A[_B][:70],C,F)
def sanity(rules,known,recs):
	C=known;D=rules;E={A for(A,B)in C[_m].items()if B['type']==_n}|set(C.get(_o,[]));F=set(D[_p]);G=re.compile(D.get('appointment_guard_regex','(?i)appointment'));B=[]
	for A in recs:
		if not A[_L]:continue
		H=A[_E].split('@')[-1]
		if A[_E]in E:B.append(('known_correspondent_archived',A))
		if H in F:B.append(('personal_domain_archived',A))
		if G.search(A[_B]or''):B.append(('appointment_archived',A))
		if A[_A]in(_x,_d,'BILL',_w,'TRAVEL-RECEIPT','CHARGE-RECEIPT'):B.append(('protected_bucket_archived',A))
	return[{'check':B,_C:A[_C],_E:A[_E],_B:A[_B][:80],_A:A[_A]}for(B,A)in B]
def cmd_plan(args):
	B=args;K=json.load(open(B.file));D=json.load(open(B.rules));L=json.load(open(B.known));E=D['label_map'];C=[]
	for A in K[_P]:H=E.get(A[_A],{_D:[],_L:_g});M=list(H[_D]);I=[_T]if H.get(_L)and A.get(_u,_G)else[];C.append({_C:A[_C],_Z:A[_Z],_S:A[_S],_E:A[_E],_B:A[_B],_A:A[_A],_O:A[_O],_D:M,_I:I,_L:bool(I)})
	F=sanity(D,L,C);G=[A for A in C if A[_D]or A[_I]];J={_b:D[_f],_y:B.file,_W:len(C),'actions':len(G),'by_bucket':{A:{'count':B,_D:E.get(A,{}).get(_D,[]),_L:E.get(A,{}).get(_L,_g)}for(A,B)in collections.Counter(A[_A]for A in C).items()},'archive_count':sum(A[_L]for A in C),'labels_needed':sorted({B for A in G for B in A[_D]}),_z:{'passed':not F,'failures':F[:50]}};print(json.dumps(J,indent=1))
	if not B.dry_run:json.dump({_h:J,_H:{A[_C]:{_D:A[_D],_I:A[_I],_A:A[_A]}for A in G},_P:C},open(B.out,_K),indent=1);print('wrote',B.out)
	if F:print('SANITY CHECK FAILED - do not apply',file=sys.stderr);sys.exit(3)
def batch_groups(plan):
	B=collections.defaultdict(list)
	for(C,A)in plan[_H].items():B[tuple(A[_D]),tuple(A[_I]),A[_A]].append(C)
	return B
def cmd_batches(args):
	A=args;C=json.load(open(A.plan))
	if not C[_h][_z]['passed']:print('plan failed sanity; refusing');sys.exit(3)
	D=json.load(open(A.label_ids));B=[]
	for((E,J,K),F)in sorted(batch_groups(C).items()):
		G=[A for A in E if A not in D]
		if G:print('missing label ids:',G);sys.exit(4)
		for H in range(0,len(F),1000):B.append({_A:K,_M:{_J:F[H:H+1000],_i:[D[A]for A in E],_c:list(J)}})
	for L in B:assert not set(L[_M][_c])-{_T},'only INBOX may be removed'
	print(json.dumps([{_A:A[_A],'n':len(A[_M][_J]),_D:A[_M][_i],_I:A[_M][_c]}for A in B],indent=1))
	if not A.dry_run:I=A.out or A.plan.replace('.json','.calls.json');json.dump(B,open(I,_K),indent=1);print('wrote',I)
def cmd_record(args):
	S='labeled_per_label';R='per_bucket';Q='errors';P='succeeded';O='planned';J='failed';A=args;D=json.load(open(A.plan));K=json.load(open(A.results));C=collections.defaultdict(lambda:{O:0,P:0,J:0,Q:[]})
	for((X,Y,T),U)in batch_groups(D).items():C[T][O]+=len(U)
	G=set();E=[];H=collections.Counter()
	for B in K:
		I=C[B[_A]]
		if B.get('ok'):
			I[P]+=len(B[_J]);G|=set(B[_J])
			for L in B[_J]:
				M=D[_H][L]
				for V in M[_D]:H[V]+=1
				if _T in M[_I]:E.append(L)
		else:I[J]+=len(B[_J]);I[Q].append(B.get('error'))
	W={'applied_at_ct':datetime.now(CT).strftime(_e+TZ_LABEL),_H:A.plan,_b:D[_h][_b],R:C,S:H,'archived_count':len(E),'calls':K,_U:{'how':'update_email_labels messageIds=<archived_ids> addLabelIds=["INBOX"]; then removeLabelIds=[<label id>] per label group (see label_ids)',_A0:sorted(E),_A1:{A:D[_H][A][_D]for A in sorted(G)}}};json.dump(W,open(A.out,_K),indent=1,default=dict);print(json.dumps({R:C,S:H,'archived':len(E)},indent=1,default=dict))
	if A.seen:N=set(json.load(open(A.seen)))if os.path.exists(A.seen)else set();N|=G|{A[_C]for A in D[_P]if not A[_D]and not A[_I]};json.dump(sorted(N)[-20000:],open(A.seen,_K))
	if A.state and A.run_epoch:
		F=json.load(open(A.state))if os.path.exists(A.state)else{}
		if not any(C[A][J]for A in C):F['last_run_epoch']=int(A.run_epoch);F['last_run_ct']=datetime.fromtimestamp(int(A.run_epoch),CT).strftime(_e+TZ_LABEL)
		F['last_apply_log']=A.out;json.dump(F,open(A.state,_K),indent=1)
def cmd_undo(args):
	E='update_email_labels';D='tool';B=json.load(open(args.log));F=B[_U][_A0];print(json.dumps({D:E,_M:{_J:F,_i:[_T]}},indent=1));C=collections.defaultdict(list)
	for(G,H)in B[_U][_A1].items():
		for A in H:C[A].append(G)
	for(A,I)in C.items():print(json.dumps({D:E,'label_name':A,_M:{_J:I,_c:['<id of '+A+'>']}}))
def cmd_ledger_rows(args):
	B=args;F=json.load(open(B.file));G=load_pages(B.pages)if B.pages else{};C=[]
	for A in F[_P]:
		if A[_A]not in(_x,_d):continue
		D=G.get(A[_C],{});E=A.get(_Y);C.append({_E:_v if E else A[_E]if A[_a]==A[_E]else f"{A[_a]} <{A[_E]}>",'to':OWNER_GMAIL,_B:A[_B],'sent':ct(D[_N]).strftime('%Y-%m-%d %H:%M:%S')if D else A[_S][:16]+':00','conversation_id':A[_Z],_C:A[_C],'from_me':_g,_X:''if E else re.sub('\\s+',' ',html.unescape(D.get(_X,'')).replace('\u200c','').replace('͏',''))[:160].strip(),_y:'gmail','category':'PERSONAL','gmail_bucket':A[_A]})
	json.dump(C,open(B.out,_K),indent=1);print(f"{len(C)} rows ->",B.out)
if __name__=='__main__':
	p=argparse.ArgumentParser();s=p.add_subparsers(dest='cmd');R=f"{BASE}/{RULES_FILE}";K=f"{BASE}/known-senders.json";c=s.add_parser('classify');c.add_argument(_j,required=_G);c.add_argument('--since');c.add_argument('--until');c.add_argument(_V,required=_G);c.add_argument('--rules',default=R);c.add_argument('--known',default=K);c.add_argument('--overrides');c.add_argument('--inbox-ids');c.add_argument('--seen',help='JSON list of already-processed message ids (skipped; updated only by record)');a=s.add_parser(_A2);a.add_argument(_k);a.add_argument(_j,required=_G);a.add_argument('--all-rule');pl=s.add_parser(_H);pl.add_argument(_k);pl.add_argument(_V);pl.add_argument(_A3,action=_A4);pl.add_argument('--rules',default=R);pl.add_argument('--known',default=K);b=s.add_parser('batches');b.add_argument(_H);b.add_argument('--label-ids',required=_G);b.add_argument(_V);b.add_argument(_A3,action=_A4);r=s.add_parser('record');r.add_argument(_H);r.add_argument('--results',required=_G);r.add_argument(_V,required=_G);r.add_argument('--seen');r.add_argument('--state');r.add_argument('--run-epoch');u=s.add_parser(_U);u.add_argument('log');lr=s.add_parser(_A5);lr.add_argument(_k);lr.add_argument(_j);lr.add_argument(_V,required=_G);args=p.parse_args()
	if not args.cmd:p.print_help();sys.exit(2)
	if args.cmd==_H and not args.dry_run and not args.out:p.error('plan needs --out unless --dry-run')
	{'classify':cmd_classify,_A2:cmd_ambiguous,_H:cmd_plan,'batches':cmd_batches,'record':cmd_record,_U:cmd_undo,_A5:cmd_ledger_rows}[args.cmd](args)
```
### `build_known.py`
```python
#!/usr/bin/env python3
import sys,glob,json,re,os
# ============================== CONFIG ==============================
SELF = {'you@example.com', 'you@example.edu'}                  # CHANGE ME: all your own addresses (never listed as known senders)
EXCLUDE_SUBSTR = ('tasks.example-tool.com', 'slack.com')       # CHANGE ME: automation inboxes whose addresses you 'send' to
OUT_DEFAULT = os.path.expanduser('~/email-ledger/gmail/known-senders.json')  # CHANGE ME
# =====================================================================
EM=re.compile('[\\w.+-]+@[\\w-]+(?:\\.[\\w-]+)+')
ROLE=re.compile('^(support|hello|help|remittance|noreply|no-reply|info|team|billing|contact|orders?)@')
def load(f):A=open(f).read();return json.loads(A[A.index('{'):A.rindex('}')+1])
def main(pattern,out_path):
	B=[]
	for H in sorted(glob.glob(pattern)):B+=load(H)['messages']
	D={}
	for E in B:
		for F in re.split(',\\s*(?=(?:[^"]*"[^"]*")*[^"]*$)',E['to']):
			for A in EM.findall(F):
				A=A.lower()
				if A in SELF or any(B in A for B in EXCLUDE_SUBSTR):continue
				I=re.sub('<[^>]*>','',F).replace(A,'').strip().strip('"').strip()or None;C=D.setdefault(A,{'name':I,'type':'vendor'if ROLE.match(A)else'person','sent_count':0,'last_sent':''});C['sent_count']+=1;C['last_sent']=max(C['last_sent'],E['date'][:10])
	G={'version':1,'built':B[0]['date'][:10]if B else None,'window':'in:sent newer_than:1y','method':'To: of sent mail; role addresses typed vendor; sent_thread_ids=threads you wrote in; manual_add=extra known people','sent_messages_scanned':len(B),'sent_thread_ids':sorted({A['threadId']for A in B}),'manual_add':[],'senders':dict(sorted(D.items()))};json.dump(G,open(out_path,'w'),indent=1);return G
if __name__=='__main__':
	if len(sys.argv)<2:sys.exit('Usage: build_known.py <sent-envelope-glob> [out.json]')
	o=main(sys.argv[1],sys.argv[2]if len(sys.argv)>2 else OUT_DEFAULT)
	for(a,v)in o['senders'].items():print(a,v['type'],v['sent_count'],v['name'])
```
