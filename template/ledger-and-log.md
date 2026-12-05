# Email ledger and activity log

**What it does / why it's token-efficient:** one metadata record per thread, so each run surfaces only new, reopened, or unanswered items.

`ledger_core.py` is compacted (locals shortened; strings hoisted below CONFIG). Edit CONFIG first.

**Save to** `~/email-ledger/ledger_core.py` and `ledger_mirror_values.py`. One writer; `ledger.json` + `backups/`; never delete the lock file.

CONFIG: `OWNER_EMAIL`, `OWNER_NAME_PATTERNS`, `OWN_ADDRESSES`, `BOT_INBOX_REGEX`, `FOCUS_FOLDER`, `DONE_CATEGORY`. `rules.json`: `ignore`/`fyi`/`keep_new` plus `priority` (P1 Do today / P2 This week / P3 Batch; optional `clinical`).

Threads `T-NNNN` or `G-NNNN`. Statuses: NEW > ASKED > ACTING > WAITING > DECIDED > DONE (`replied|no_action|delegated|filed|baseline_reviewed|done_category`) > FYI > IGNORE. Your reply closes as DONE/replied. Reopen only if a new message is to you or asks something.

Commands: `ingest`, `classify --mode morning|evening|weekly`, `set-status` (DONE needs `--reason`), `record-run`, `last-run --next-since`, `report`, `export-sheet-values`. Morning/weekly re-ask ASKED.

Mirror: run `ledger_mirror_values.py`, clear `Ledger!A:U`, write `values` at `Ledger!A1`.

## Activity log (spec only — script not packed)

**What it does / why it's token-efficient:** one short row per action, so work isn't redone from chat history.

JSONL + Sheet `Log!A:M` (entry_id, timestamp, bot, action, project, summary, artifact_title, artifact_link, other_location, status, needs_owner, related_entry, notes). Helper (not packed): `add`, `pending`, `mark-synced`. No secrets. Placeholders: `LOG_PATH`, `SHEET_ID`, `SHEET_RANGE`, `DRIVE_ROOT_FOLDER_ID`.

## Code

### `ledger_core.py`
```python
#!/usr/bin/env python3
from __future__ import annotations
import argparse,csv,fcntl,hashlib,json,os,re,shutil,sys,tempfile
from datetime import datetime,timedelta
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
_AS='last_sent'
_AR='message_count'
_AQ='surfaced_at'
_AP='folder_snapshots'
_AO='added_messages'
_AN='dup_messages'
_AM='new_threads'
_AL='reopened_from'
_AK='parent_thread_id'
_AJ='recheck_date'
_AI='next_gmail_thread_num'
_AH='next_thread_num'
_AG='%Y-%m-%dT%H:%M'
_AF='question_subject_patterns'
_AE='baseline_reviewed'
_AD='weekly'
_AC='morning'
_AB='waiting'
_AA='clinical'
_A9='priority'
_A8='last_updated'
_A7='first_seen_run'
_A6='options'
_A5='question'
_A4='gmail'
_A3='subject_participant_index'
_A2='done_category'
_A1='replied'
_A0='window_end'
_z='in'
_y='categories'
_x='sender_email'
_w='waiting_on'
_v='cc'
_u='no_action'
_t='norm_subject'
_s='done_reason'
_r='decided_by'
_q='decision'
_p='conversation_index'
_o='message_index'
_n='%Y-%m-%d %H:%M:%S'
_m='category'
_l='ignore_rule'
_k='owner'
_j='decided_at'
_i='asked_at'
_h='meta'
_g='flagged'
_f='snippet'
_e='display_subject'
_d='item_id'
_c='folders'
_b='message_id'
_a='participants'
_Z='id'
_Y=' '
_X='FYI'
_W='ACTING'
_V='DECIDED'
_U='source'
_T='decisions'
_S='outlook'
_R='to'
_Q='WAITING'
_P='ASKED'
_O='DONE'
_N='sender'
_M=False
_L='subject'
_K='from_me'
_J='IGNORE'
_I='conversation_id'
_H='NEW'
_G='sent'
_F='messages'
_E=True
_D='threads'
_C=None
_B='thread_id'
_A='status'
LEDGER_JSON=LEDGER_DIR/'ledger.json'
RULES_JSON=LEDGER_DIR/'rules.json'
BACKUP_DIR=LEDGER_DIR/'backups'
BACKUP_KEEP=30
STATUSES=_H,_P,_V,_W,_Q,_O,_X,_J
OPENNESS={_H:60,_P:50,_W:40,_Q:30,_V:20,_O:10,_X:5,_J:0}
DONE_REASONS=_A1,_u,'delegated','filed',_AE,_A2
CLOSED=frozenset({_O,_J,_X,_V,_Q,_W})
TIER_ORDER={'P1':0,'P2':1,'P3':2}
OWNER_RES=[re.compile(A,re.I)for A in OWNER_NAME_PATTERNS]
PREFIX_RE=re.compile('^(?:RE|FW|Fwd|Fw)\\s*:\\s*',re.I)
QUESTION_RE=re.compile('(\\?|\\bplease\\b|\\bcould you\\b|\\bcan you\\b|\\bwould you\\b|\\bneed you to\\b|\\baction required\\b|\\brsvp\\b|\\blet me know\\b|\\bconfirm\\b|\\bkindly\\b|\\brequest(?:ing)?\\b|\\bdo you\\b|\\bare you able\\b|\\breminder\\b|\\bdeadline\\b)',re.I)
NEWSLETTER_SENDER_RE=re.compile('(newsletter|no-?reply@|noreply@|digest)',re.I)
NEWSLETTER_SUBJECT_RE=re.compile('(newsletter|webinar|open house|register by|save \\$|% off|price drop)',re.I)
FOLLOWUP_RE=re.compile("\\?|\\blet me know\\b|\\bplease (send|share|confirm|let|advise|review|reply)\\b|\\bi['\\u2019]ll\\b|\\bi will\\b|\\bfollow(ing)? up\\b|\\bget back to you\\b|\\bcan you\\b|\\bcould you\\b|\\bwaiting (on|for)\\b|\\bkeep me posted\\b",re.I)
STATE_PREFIXES=['Has attachments','External sender','Unread','Replied','Forwarded','Important','Flagged','Meeting']
MEETING_RESPONSE_RE=re.compile('^Meeting\\s+(accepted|declined|tentative)\\b',re.I)
TIME_TAIL_RE=re.compile('\\s+(?:(?P<day>Yesterday|Mon|Tue|Wed|Thu|Fri|Sat|Sun)\\s+)?(?P<time>\\d{1,2}:\\d{2}\\s*(?:AM|PM))\\s*$',re.I)
EMAIL_SENDER_RE=re.compile('^(?P<sender>\\S+@\\S+(?:\\s+via\\s+\\S+)?)\\s+(?P<subject>.+)$')
LAST_FIRST_RE=re.compile("^(?P<sender>[A-Za-z][A-Za-z'-]+(?:\\s+(?:de|da|del|van|von|la|le|di)\\s+[A-Za-z][A-Za-z'-]+)?,\\s*[A-Z][A-Za-z'-]+(?:\\s*\\([^)]+\\))?(?:\\s*;\\s*[A-Za-z][A-Za-z' -]+,\\s*[A-Z][A-Za-z'-]+)*)\\s+(?P<subject>.+)$")
WEEKDAY={'mon':0,'tue':1,'wed':2,'thu':3,'fri':4,'sat':5,'sun':6}
def now_stamp():return datetime.now().strftime(_n)
def normalize_subject(s):
	s=(s or'').strip().replace('–','-').replace('—','-')
	while PREFIX_RE.match(s):s=PREFIX_RE.sub('',s,1).strip()
	return re.sub('\\s+',_Y,s).casefold()
def is_owner(v):return bool(v)and any(A.search(v.strip())for A in OWNER_RES)
def normalize_participant(p):
	p=(p or'').strip()
	if not p:return''
	if is_owner(p):return OWNER_EMAIL
	A=re.search('[\\w.+-]+@[\\w.-]+',p);return A.group(0).casefold()if A else re.sub('\\s+',_Y,p).casefold()
def split_recipients(f):
	A=(f or'').strip()
	if not A:return[]
	B=re.split('\\s*;\\s*',A)if';'in A else re.split('\\s*,\\s*',A)if'@'in A else[A];return[A for A in(normalize_participant(A)for A in B)if A]
def to_owner(f):return any(A==OWNER_EMAIL or is_owner(A)for A in split_recipients(f))or OWNER_EMAIL in(f or'').casefold()or is_owner(f or'')
def addressed_to_owner(m):A,B=(m.get(_R)or'').strip(),(m.get(_v)or'').strip();return to_owner(A)or to_owner(B)or not A and not B and not m.get(_K)
def is_self_forward(m):
	B=' \uf61f\t'
	if not re.match('^\\s*(fw|fwd)\\s*:',m.get(_L)or'',re.I):return _M
	A=[A.strip(B)for A in re.split('[;\\n]',';'.join(A for A in(m.get(_R)or'',m.get(_v)or'')if A))if A.strip(B)];return bool(A)and all(re.search(BOT_INBOX_REGEX,A,re.I)or is_owner(A)or A.lower()in OWN_ADDRESSES for A in A)
_RULES=_C
def load_rules(force=_M):
	global _RULES
	if _RULES is _C or force:_RULES=json.loads(RULES_JSON.read_text())if RULES_JSON.exists()else{'ignore':[],'fyi':[],'keep_new':[],_AF:[]}
	return _RULES
def _pats(ps):return[re.compile(A,re.I)for A in ps or[]]
def sender_domain(s):A=re.search('@([\\w.-]+)',s or'');return A.group(1).casefold()if A else''
def rule_matches(rule,sender,subject):
	K='subject_patterns';J='sender_patterns';G=sender;A=rule;B=sender_domain(G);C=[A.casefold()for A in A.get('sender_domains')or[]];D=bool(C and B and any(B==A or B.endswith('.'+A)for A in C));E=any(A.search(G or'')for A in _pats(A.get(J)));F=any(A.search(subject or'')for A in _pats(A.get(K)));H=bool(C or A.get(J));I=bool(A.get(K))
	if H and I:return(D or E)and F if A.get('require_all')else D or E or F
	return D or E if H else F if I else _M
def standing_rule(sender,subject):
	A=subject;B=sender;C=load_rules()
	if any(rule_matches(C,B,A)for C in C.get('keep_new')or[]):return
	for(D,F)in(('ignore',_J),('fyi',_X)):
		for E in C.get(D)or[]:
			if rule_matches(E,B,A):return F,E.get('name')or D
def looks_like_newsletter(sender,subject):return bool(NEWSLETTER_SENDER_RE.search(sender or'')or NEWSLETTER_SUBJECT_RE.search(subject or''))
def looks_like_question(subject,snippet=''):A=f"{subject or""} {snippet or""}";return bool(QUESTION_RE.search(A))or any(B.search(A)for B in _pats(load_rules().get(_AF)))
def normalize_sent(s):
	s=(s or'').strip().replace('T',_Y)
	for(A,B)in((_n,19),('%Y-%m-%d %H:%M',16)):
		try:return datetime.strptime(s[:B],A).strftime(_n)
		except ValueError:0
	return s
def parse_sent_dt(s):
	try:return datetime.strptime(normalize_sent(s)[:19],_n)
	except ValueError:return
def parse_window_arg(v,end=_M):
	if not v:return
	v=v.strip().replace(_Y,'T')
	for B in('%Y-%m-%dT%H:%M:%S',_AG):
		try:return datetime.strptime(v,B)
		except ValueError:0
	A=datetime.strptime(v,'%Y-%m-%d');return A+timedelta(days=1)-timedelta(seconds=1)if end else A
def sha(raw):return hashlib.sha256(raw.encode()).hexdigest()[:24]
def participant_key(norm,parts):return sha(norm+'||'+'|'.join(sorted({A for A in parts if A})))
def empty_ledger():return{'version':2,_AH:1,_AI:1,_D:{},_o:{},_p:{},_A3:{},'runs':[],_h:{'created':now_stamp(),'updated':now_stamp()}}
class LedgerLock:
	def __enter__(A):LEDGER_DIR.mkdir(parents=_E,exist_ok=_E);A._fh=open(str(LEDGER_JSON)+'.lock','a+');fcntl.flock(A._fh.fileno(),fcntl.LOCK_EX);return A
	def __exit__(A,*B):fcntl.flock(A._fh.fileno(),fcntl.LOCK_UN);A._fh.close()
	def load(A):return json.loads(LEDGER_JSON.read_text())if LEDGER_JSON.exists()else empty_ledger()
	def save(E,data):
		data.setdefault(_h,{})['updated']=now_stamp()
		if LEDGER_JSON.exists():
			BACKUP_DIR.mkdir(exist_ok=_E);shutil.copy2(LEDGER_JSON,BACKUP_DIR/f"ledger.{datetime.now():%Y%m%d-%H%M%S-%f}.json")
			for A in sorted(BACKUP_DIR.glob('ledger.*.json'))[:-BACKUP_KEEP]:A.unlink()
		B,C=tempfile.mkstemp(prefix='ledger.',suffix='.tmp',dir=str(LEDGER_DIR))
		with open(B,'w')as D:json.dump(data,D,indent=2,ensure_ascii=_M)
		Path(C).replace(LEDGER_JSON)
def load_ledger():
	with LedgerLock()as A:return A.load()
def update_ledger(mut):
	with LedgerLock()as B:A=B.load();mut(A);B.save(A);return A
PREFIX_COUNTER={_S:('T',_AH),_A4:('G',_AI)}
def alloc_thread_id(data,source=_S):C,A=PREFIX_COUNTER.get(source,PREFIX_COUNTER[_S]);B=int(data.get(A,1));data[A]=B+1;return f"{C}-{B:04d}"
def thread_source(th):return th.get('mailbox')or _S
def next_msg_index(th):A=[int(A[_Z].rsplit('.',1)[1])for A in th.get(_F)or[]if'.'in A.get(_Z,'')];return(max(A)if A else len(th.get(_F)or[]))+1
def next_decision_letter(th):B={A.get(_d,'').rsplit('/',1)[-1]for A in th.get(_T)or[]};return next(chr(97+A)for A in range(26)if chr(97+A)not in B)
def recompute_thread_status(th):
	C=th.get(_T)or[]
	if not C:return
	A=max(C,key=lambda d:OPENNESS.get(d.get(_A,_O),0));th[_A]=A[_A]
	for B in(_i,_q,_r,_j,_U,_k,'action',_w,_AJ,_s,_l,_A5,_A6):
		if A.get(B)is not _C:th[B]=A[B]
def find_thread_for_message(data,msg):
	C=msg;A=data;D=C.get(_U)or _S;F=(C.get(_I)or'').strip()
	if F and F in A[_p]:
		B=A[_p][F]
		if thread_source(A[_D].get(B,{}))==D:return B
	if D!=_S:return
	G=normalize_subject(C.get(_L)or'')
	if not G:return
	H=set(split_recipients(C.get(_R)or''));I=normalize_participant(C.get(_N)or'')
	if I:H.add(I)
	B=A[_A3].get(participant_key(G,H))
	if B and thread_source(A[_D].get(B,{}))==D:return B
	E=[A for A in A[_D].values()if A.get(_t)==G and thread_source(A)==D]
	if E:
		J=sorted(((len(H&set(A.get(_a)or[])),A[_B])for A in E),reverse=_E)
		if J[0][0]>0 or len(E)==1:return J[0][1]
		return sorted(A[_B]for A in E)[0]
def ensure_thread(data,msg,run):
	D=data;B=msg;F=set(split_recipients(B.get(_R)or''));H=normalize_participant(B.get(_N)or'')
	if H:F.add(H)
	E=(B.get(_I)or'').strip();C=find_thread_for_message(D,B)
	if C:
		A=D[_D][C];A[_a]=sorted(set(A.get(_a)or[])|F)
		if E:A[_I]=E;D[_p][E]=C
	else:
		G=B.get(_U)or _S;C=alloc_thread_id(D,G);I=normalize_subject(B.get(_L)or'');A={_B:C,_I:E or _C,_t:I,_e:(B.get(_L)or'').strip(),_a:sorted(F),_AK:_C,_A:_H,_F:[],_T:[],_A7:run}
		if G!=_S:A['mailbox']=G;A[_m]=B.get(_m)or'PERSONAL'
		D[_D][C]=A
		if E:D[_p][E]=C
	D[_A3][participant_key(A[_t],A[_a])]=C;A[_A8]=now_stamp();return A
def msg_keys(msg):A=msg;B=['mid:'+A[_b]]if(A.get(_b)or'').strip()else[];return B+['fb:'+sha(f"{normalize_participant(A.get(_N)or"")}|{normalize_subject(A.get(_L)or"")}|{normalize_sent(A.get(_G)or"")}")]
def add_message(data,th,msg,run):
	B=data;A=msg;D=msg_keys(A)
	for C in D:
		if C in B[_o]:
			for H in B[_D].values():
				for E in H.get(_F)or[]:
					if E[_Z]==B[_o][C]:return E,_M
	F=f"{th[_B]}.{next_msg_index(th)}";G={_Z:F,_N:(A.get(_N)or'').strip(),_R:(A.get(_R)or'').strip(),_L:(A.get(_L)or'').strip(),_G:normalize_sent(A.get(_G)or''),_I:(A.get(_I)or'').strip()or _C,_b:(A.get(_b)or'').strip()or _C,_K:bool(A.get(_K))or is_owner(A.get(_N)or''),_f:(A.get(_f)or'').strip(),_A7:run};th[_F].append(G)
	for C in D:B[_o][C]=F
	th[_A8]=now_stamp();return G,_E
def set_bucket(th,bucket,rule):D='fyi_rule';C=rule;A=bucket;B=th;B[_A]=A;B[_l if A==_J else D]=C;B.pop(D if A==_J else _l,_C);E={_d:f"{B[_B]}/{next_decision_letter(B)}",_A:A,_j:now_stamp(),_U:'standing rule',_q:f"{A}:{C}",_r:'system',_l if A==_J else D:C};B.setdefault(_T,[]).append(E)
def add_done(th,reason,source,decision,when=_C,by='system'):
	B=source;C=reason;A=th
	for D in A.get(_T)or[]:
		if D.get(_A)in(_H,_P,_V,_W,_Q):D.update(status=_O,done_reason=C,closed_by=B)
	A.setdefault(_T,[]).append({_d:f"{A[_B]}/{next_decision_letter(A)}",_A:_O,_s:C,_j:when or now_stamp(),_U:B,_q:decision,_r:by});A.update(status=_O,done_reason=C,source=B,decided_at=when or now_stamp())
def apply_rules(th,msg,auto_newsletters):
	B=msg;A=th;D=B.get(_L)or A.get(_e)or'';E=f"{B.get(_N)or""} {B.get(_x)or""}".strip()
	if A[_A]not in(_P,_V,_W,_Q,_O):
		C=standing_rule(E,D)
		if C and A[_A]in(_H,_J,_X)and(A[_A]==_H or A[_A]==C[0]):set_bucket(A,*C)
		elif not C and auto_newsletters and A[_A]==_H and looks_like_newsletter(E,D):set_bucket(A,_J,'newsletter')
	if B.get(_K):
		if re.search(BOT_INBOX_REGEX,B.get(_R)or'',re.I)or is_self_forward(B):return
		if D.strip().lower().startswith(('accepted:','declined:','tentative:')):
			if A[_A]==_H and len(A[_F])<=1:add_done(A,_u,'auto: meeting response','Meeting response in Sent',B.get(_G))
		elif A[_A]!=_J:add_done(A,_A1,'auto: owner sent reply','Owner replied',B.get(_G),by=_k)
		return
	C=standing_rule(E,D)
	if C:set_bucket(A,*C);return
	if A[_A]in CLOSED:
		F,G=addressed_to_owner(B),looks_like_question(D,B.get(_f)or'')
		if F or G:A.update(reopened_from=A[_A],reopened_at=now_stamp(),reopen_message_id=B[_Z],status=_H,reopen_note=f"Reopened from {A[_AL]}: inbound {B[_Z]} ({"to owner"if F else"question/request"})")
def normalize_row(m):
	F='gmail:';m=dict(m);D=(m.get(_U)or _S).strip().lower()
	if D==_A4:
		for E in(_I,_b):
			C=(m.get(E)or'').strip()
			if C and not C.startswith(F):m[E]=F+C
		m.setdefault(_m,'PERSONAL')
	B=m.get(_K,_M);B=B.strip().lower()in('1','true','yes','y')if isinstance(B,str)else bool(B);A=lambda k:(m.get(k)or'').strip();return{_N:A(_N),_R:A(_R),_v:A(_v),_x:A(_x),_L:A(_L),_G:normalize_sent(m.get(_G)or''),_I:A(_I)or _C,_b:A(_b)or _C,_K:B,_f:A(_f),_U:D,_m:A(_m).upper()or _C}
def parse_ingest(path,fmt):
	B=fmt;C=path
	if B=='auto':B='json'if C.suffix.lower()=='.json'else'tsv'
	if B=='json':A=json.loads(C.read_text());A=A[_F]if isinstance(A,dict)else A
	else:A=list(csv.DictReader(C.open(),delimiter='\t'))
	return A,[normalize_row(A)for A in A]
def ingest_messages(data,msgs,run,auto_newsletters=_M):
	D=data;B=dict(added_messages=0,dup_messages=0,new_threads=0,reopened=0);E=set(D[_D])
	for C in msgs:
		if not C.get(_L)and not C.get(_N):continue
		A=ensure_thread(D,C,run)
		if A[_B]not in E:B[_AM]+=1;E.add(A[_B])
		G=A[_A];F,H=add_message(D,A,C,run)
		if not H:B[_AN]+=1;continue
		B[_AO]+=1;apply_rules(A,{**C,_Z:F[_Z],_K:F[_K]},auto_newsletters)
		if G in CLOSED and A[_A]==_H:B['reopened']+=1
	return B
def thread_by_convid(data,cid):A=cid;return next((B for B in data[_D].values()if A and(B.get(_I)==A or any(B.get(_I)==A for B in B.get(_F)or[]))),_C)
def has_done_category(cats):return any((A or'').strip().casefold()==DONE_CATEGORY.casefold()for A in cats or[])
def apply_done_category(t,row_sent):
	D='auto: done category';B=parse_sent_dt(row_sent or'')
	if B and any(not A.get(_K)and(parse_sent_dt(A.get(_G)or'')or B)>B for A in t[_F]):return'skipped_newer_inbound'
	if t[_A]in(_J,_X):return'unchanged_'+t[_A].lower()
	A=sorted((A for A in t[_F]if A.get(_K)and not is_self_forward(A)),key=lambda m:m.get(_G)or'')
	if A and FOLLOWUP_RE.search(A[-1].get(_f)or A[-1].get(_L)or''):
		for C in t.get(_T)or[]:
			if C.get(_A)in(_H,_P,_V,_W):C.update(status=_O,done_reason=_A2)
		t.setdefault(_T,[]).append({_d:f"{t[_B]}/{next_decision_letter(t)}",_A:_Q,_w:"reply to owner's last message",_j:now_stamp(),_U:D,_r:_k});t.update(status=_Q,waiting_since=A[-1].get(_G));return _Q
	add_done(t,_A2,D,'Done category'+(''if A else', no reply'),by=_k);return'DONE(done_category)'
def apply_folder_snapshot(data,folder,rows,run):
	P='first_seen';O='done_rows';N='rows';I='results';F=rows;G=data;D=folder;E=now_stamp();J=set();B={N:len(F),O:0,_g:0,I:{}}
	for C in F:
		A=thread_by_convid(G,C.get(_I)or'')
		if not A:continue
		J.add(A[_B]);K=(A.get(_c)or{}).get(D)or{};L=list(C.get(_y)or[]);A.setdefault(_c,{})[D]={_z:_E,_g:bool(C.get(_g)),_y:L,'seen_at':E,'run':run,P:K.get(P)or E};B[_g]+=bool(C.get(_g))
		if has_done_category(L):
			B[O]+=1
			if not has_done_category(K.get(_y))or A[_A]in(_H,_P):M=apply_done_category(A,C.get(_G)or'');B[I][M]=B[I].get(M,0)+1
	for A in G[_D].values():
		H=(A.get(_c)or{}).get(D)
		if H and H.get(_z)and A[_B]not in J:H.update({_z:_M,'left_at':E})
	G[_h].setdefault(_AP,{})[D]={'at':E,'run':run,N:len(F)};return B
def strip_state_prefixes(label):
	D,A,C=[],label.strip(),_E
	while C and A:
		C=_M
		for B in STATE_PREFIXES:
			if A.startswith(B+_Y)or A==B:D.append(B);A=A[len(B):].lstrip();C=_E;break
	return D,A
def resolve_received(day,tm,asof):
	C=day;B=asof;D=datetime.strptime(tm.strip().upper(),'%I:%M %p')
	if not C:A=B.date()
	elif C.lower()=='yesterday':A=(B-timedelta(days=1)).date()
	else:A=(B-timedelta(days=(B.weekday()-WEEKDAY[C[:3].lower()])%7)).date()
	return datetime(A.year,A.month,A.day,D.hour,D.minute).strftime(_n)
def split_sender_subject(mid):
	A=mid;A=A.strip()
	for F in(EMAIL_SENDER_RE,LAST_FIRST_RE):
		D=F.match(A)
		if D:return D.group(_N).strip(),D.group(_L).strip()
	C=re.search('\\b(?:RE|FW|Fwd|Fw)\\s*:',A,re.I)
	if C and C.start()>0:return A[:C.start()].strip(),A[C.start():].strip()
	B=A.split()
	if len(B)>=3 and B[0][0].isupper()and B[1][0].isupper():return _Y.join(B[:2]),_Y.join(B[2:])
	E=A.split(_C,1);return(E[0],E[1])if len(E)==2 else('',A)
def parse_aria_label(label,asof,folder):
	G='Sent';F=folder;C=label.strip()
	if not C or F==G and MEETING_RESPONSE_RE.match(C):return
	H,A=strip_state_prefixes(C);A=re.sub('\\s+No items selected\\s*$','',A,flags=re.I);B=TIME_TAIL_RE.search(A)
	if not B:return
	D,I=split_sender_subject(A[:B.start()]);E=F==G
	if E and re.search(BOT_INBOX_REGEX,D,re.I):return
	return{_N:D,_R:D if E else'',_L:I,_G:resolve_received(B.group('day'),B.group('time'),asof),_I:_C,_b:_C,_K:E,_f:'','_flags':H}
def priority_for_thread(t):
	E='priority_override';C=load_rules().get(_A9)or{}
	if t.get(E)in TIER_ORDER:return t[E],'override',bool(t.get(_AA))
	if t[_A]in(_X,_J):return'P3','status_'+t[_A].lower(),_M
	F=[A for A in t[_F]if not A.get(_K)]or t[_F];D=t.get(_e)or''
	if SECURITY_ALERT_P1 and t[_A]==_H and re.search('\\bsecurity alert\\b',D,re.I):return'P1','security_alert_new',_M
	for A in C.get('rules')or[]:
		for B in F:
			for G in{B.get(_N)or'',B.get(_x)or''}:
				if rule_matches(A,G,B.get(_L)or D):return A['tier'],A.get('name',''),bool(A.get(_AA))
	return C.get('default_tier','P2'),'default',_M
def last_sent(t):return max((A.get(_G)or''for A in t[_F]),default='')
def latest_inbound_sender(t):A=[A for A in t[_F]if not A.get(_K)];return max(A,key=lambda m:m.get(_G)or'').get(_N)or'(unknown)'if A else'(no inbound)'
def subj_of(t):return CLINICAL_REDACTION if priority_for_thread(t)[2]else t.get(_e)or t.get(_t)or''
def in_window(sent,since,until):B=until;C=since;A=parse_sent_dt(sent or'');return A is not _C and(C is _C or A>=C)and(B is _C or A<=B)
def stale(t,now,days,kind):
	if kind==_AB:A=parse_sent_dt(t.get('waiting_since')or'')or parse_sent_dt(last_sent(t))
	else:A=(parse_sent_dt(t.get(_i)or'')if t[_A]==_P else _C)or parse_sent_dt(last_sent(t))
	B=[parse_sent_dt(A.get(_G)or'')for A in t[_F]if not A.get(_K)];B=[A for A in B if A]
	if kind==_AB and B and A and max(B)>A:return _M
	return bool(A and now-A>=timedelta(days=days))
def cmd_classify(a):
	H=load_ledger();I,J=parse_window_arg(a.since),parse_window_arg(a.until,end=_E);K={A.upper()for A in(a.skip_category or[])+list(load_rules().get('skip_categories')or[])};B=[A for A in H[_D].values()if(A.get(_m)or'').upper()not in K and(a.source=='all'or thread_source(A)==a.source)];E=lambda t:[A for A in t[_F]if in_window(A.get(_G),I,J)];D=bool(I or J);L=lambda t:TIER_ORDER[priority_for_thread(t)[0]];F=sorted(sorted([A for A in B if A[_A]==_H and(not D or E(A))],key=last_sent,reverse=_E),key=L);M=[A for A in B if E(A)]if D else B;N=lambda s:sum(A[_A]==s for A in M);O=sorted(sorted([A for A in B if A[_A]==_P],key=lambda t:t.get(_i)or''),key=L)
	if a.mark_surfaced:
		def V(d):
			for B in F:
				A=d[_D][B[_B]];C,D,E=priority_for_thread(B);A.setdefault(_AQ,now_stamp());A[_A9],A['priority_rule']=C,D
				if E:A[_AA]=_E
		update_ledger(V)
	W=(load_rules().get(_A9)or{}).get('tiers')or{'P1':'Do today','P2':'This week','P3':'Batch/delegate'};print(f"[scope: {f"window {a.since}..{a.until or chr(110)+chr(111)+chr(119)}"if D else"whole ledger"}]  [skipped categories: {",".join(sorted(K))or"-"}]\nNEW ({len(F)}):");P=_C
	for A in F:
		C=priority_for_thread(A)[0]
		if C!=P:P=C;print(f"  [{C} {W.get(C,"")}]")
		X=f" [reopened: {A["reopen_note"]}]"if A.get(_AL)and not priority_for_thread(A)[2]else'';print(f"- {C} | {A[_B]} | {last_sent(A)} | {latest_inbound_sender(A)} | {subj_of(A)}{X}")
	print(f"\nFYI ({N(_X)}) / IGNORE ({N(_J)}): collapsed")
	if D:Q=[A for A in M if A[_A]==_O and A.get(_s)==_A1 and any(A.get(_K)for A in E(A))];print(f"\nclosed by your replies ({len(Q)}):");[print(f"- {A[_B]} | {last_sent(A)} | {A.get(_e)}")for A in Q]
	if a.mode in(_AC,_AD):
		print(f"\nstill awaiting your answer ({len(O)}):")
		for A in O:G=''if priority_for_thread(A)[2]else A.get(_A5)or'';print(f"- {priority_for_thread(A)[0]} | {A[_B]} | asked_at={A.get(_i)} | {subj_of(A)}"+(f" | Q: {G}"if G else'')+(f" | options: {A[_A6]}"if A.get(_A6)and G else''))
	if a.mode==_AD:R=datetime.now();S=[A for A in B if A[_A]in(_H,_P)and stale(A,R,3,'age')];T=[A for A in B if A[_A]==_Q and stale(A,R,7,_AB)];print(f"\naging NEW/ASKED 3+ days ({len(S)}):");[print(f"- {priority_for_thread(A)[0]} | {A[_B]} | {A[_A]} | {last_sent(A)} | {subj_of(A)}")for A in S];print(f"\nwaiting 7+ days, nudge? ({len(T)}):");[print(f"- {A[_B]} | {subj_of(A)}")for A in T]
	U=sorted([A for A in B if((A.get(_c)or{}).get(FOCUS_FOLDER)or{}).get(_z)and not has_done_category(A[_c][FOCUS_FOLDER].get(_y))and A[_A]not in(_O,_J,_X)],key=last_sent,reverse=_E);Y=(H[_h].get(_AP)or{}).get(FOCUS_FOLDER)or{};print(f"\nFocus folder - open, no done category ({len(U)}; snapshot {Y.get("at","never")}):")
	for A in U:Z=A[_c][FOCUS_FOLDER];print(f"- {priority_for_thread(A)[0]} | {A[_B]} | {A[_A]} | {_g if Z.get(_g)else"unflagged"} | {subj_of(A)}")
	return 0
def cmd_ingest(a):
	B='folder_snapshot';C,D=parse_ingest(Path(a.file),a.format);F=sorted({A.get(B)for A in C if isinstance(A,dict)and A.get(B)})
	def A(d):
		G=D
		if F:H={A.get(_I)for A in C if A.get(B)and thread_by_convid(d,A.get(_I)or'')};G=[A for A in D if A.get(_I)not in H]
		A=ingest_messages(d,G,a.run,a.auto_ignore_newsletters);d[_h]['last_ingest_run']=a.run;d[_h]['last_ingest_stats']=A
		for E in F:print(f"folder snapshot {E}:",apply_folder_snapshot(d,E,[A for A in C if A.get(B)==E],a.run))
		print(f"ingest ok: run={a.run!r} messages={len(D)} added={A[_AO]} dups={A[_AN]} new_threads={A[_AM]} reopened={A["reopened"]} total_threads={len(d[_D])}")
	update_ledger(A);return 0
def find_thread(d,tid):
	A=tid
	if A not in d[_D]:raise SystemExit(f"unknown thread {A}")
	return d[_D][A]
def cmd_set_status(a):
	A=a.status.upper()
	if A not in STATUSES:raise SystemExit(f"status must be one of {STATUSES}")
	if A==_O and(a.reason or _u)not in DONE_REASONS:raise SystemExit(f"DONE reason must be one of {DONE_REASONS}")
	def B(d):
		C=find_thread(d,a.thread_id);B={_d:f"{C[_B]}/{next_decision_letter(C)}",_A:A,_j:now_stamp(),_U:a.source or'triage bot','notes':a.note or''}
		if A==_P:B.update(asked_at=a.asked_at or now_stamp()[:10],question=a.question or'',options=a.options or'')
		if A==_V:B.update(decision=a.decision or'',decided_by=a.by or _k)
		if A==_W:B.update(owner=a.owner or'',action=a.action or'')
		if A==_Q:B.update(waiting_on=a.waiting_on or'',recheck_date=a.recheck or'')
		if A==_O:B[_s]=a.reason or _u
		if A==_J:B[_l]=a.rule or'manual'
		C.setdefault(_T,[]).append(B);recompute_thread_status(C);C[_A]=A;C.update({A:B for(A,B)in B.items()if A!=_d});print(f"set-status ok: {C[_B]} -> {A} ({B[_d]})")
	update_ledger(B);return 0
def cmd_report(a):
	A=load_ledger()
	if a.thread:print(json.dumps(find_thread(A,a.thread),indent=2,ensure_ascii=_M));return 0
	B={};[B.__setitem__(A.get(_A,'?'),B.get(A.get(_A,'?'),0)+1)for A in A[_D].values()];print(f"threads={len(A[_D])} messages_indexed={len(A[_o])}\nstatus: "+', '.join(f"{A}={B[A]}"for A in STATUSES if B.get(A)))
	for D in(_P,_Q,_W,_V):
		C=sorted((A for A in A[_D].values()if A[_A]==D),key=lambda t:t[_B])
		if C:print(f"\n{D} ({len(C)}):");[print(f"- {A[_B]} | {A.get(_e)} | {A.get(_q)or A.get(_w)or A.get(_A5)or""}")for A in C]
	return 0
def cmd_record_run(a):update_ledger(lambda d:d['runs'].append({'run':a.run,'window_start':a.since,_A0:a.until,'mode':a.mode,'success':not a.failed,'recorded_at':now_stamp(),'note':a.note,_c:[A.strip()for A in a.folders.split(',')if A.strip()]}));print(f"record-run ok: {a.run} {a.since}..{a.until} success={not a.failed}");return 0
def cmd_last_run(a):
	A=[A for A in load_ledger().get('runs')or[]if A.get('success')and A.get(_A0)and(not a.folder or a.folder in(A.get(_c)or['inbox',_G]))]
	if not A:print('no successful run recorded'+(f" covering {a.folder}"if a.folder else''));return 1
	B=max(A,key=lambda r:parse_window_arg(r[_A0]));print((parse_window_arg(B[_A0])-timedelta(hours=a.overlap_hours)).strftime(_AG)if a.next_since else json.dumps(B));return 0
def cmd_baseline(a):
	D=parse_window_arg(a.before);B=[]
	def A(d):
		for A in d[_D].values():
			E=A.get(_AQ)or A.get(_i)or any(A.get(_A)in(_P,_V,_W,_Q)for A in A.get(_T)or[]);C=parse_sent_dt(last_sent(A))
			if A[_A]==_H and not E and C and C<D:add_done(A,_AE,'baseline',a.note);B.append(A[_B])
	update_ledger(A);print(f"baseline ok: closed {len(B)} NEW threads older than {a.before}: {_Y.join(B)}");return 0
SHEET_COLS=[_B,_A,_e,_t,_a,_AK,_i,_q,_r,_j,_U,_w,_AJ,_s,_l,_k,'action',_AR,_AS,_A7,_A8]
def cmd_export_sheet(a):
	B=csv.writer(sys.stdout,delimiter='\t',lineterminator='\n');B.writerow(SHEET_COLS)
	for A in sorted(load_ledger()[_D].values(),key=lambda t:t[_B]):A={**A,_a:'; '.join(A.get(_a)or[]),_AR:len(A[_F]),_AS:last_sent(A)};B.writerow([''if A.get(B)is _C else A.get(B)for B in SHEET_COLS])
	return 0
def build_parser():
	J='--source';I='--until';H='--since';G='--mode';F='--run';D='--note';C='store_true';E=argparse.ArgumentParser(description='Email ledger (thread status)');K=E.add_subparsers(dest='cmd',required=_E)
	def B(name,fn,h,*C):
		A=K.add_parser(name,help=h);A.set_defaults(func=fn)
		for(B,D)in C:A.add_argument(*(B if isinstance(B,tuple)else(B,)),**D)
		return A
	A=lambda*A,**B:(A,B);B('ingest',cmd_ingest,'Ingest JSON/TSV rows from the extractor',A(F,required=_E),A('--file',required=_E),A('--format',choices=['auto','json','tsv'],default='auto'),A('--auto-ignore-newsletters',action=C));B('classify',cmd_classify,'What to surface',A(G,choices=[_AC,'evening',_AD],default=_AC),A(H,default=''),A(I,default=''),A('--mark-surfaced',action=C),A('--skip-category',action='append',default=[]),A(J,choices=['all',_S,_A4],default='all'));B('record-run',cmd_record_run,'Record a triage window',A(F,required=_E),A(H,required=_E),A(I,required=_E),A(G,default=''),A(D,default=''),A('--failed',action=C),A('--folders',default='inbox,sent'));B('last-run',cmd_last_run,'Last successful run (--next-since = window_end - overlap)',A('--next-since',action=C),A('--overlap-hours',type=float,default=2.),A('--folder',default=''));B('set-status',cmd_set_status,'Set status / add decision item',A(_B),A(_A),A('--reason'),A('--rule'),A(D,default=''),A(J,default=''),A('--question',default=''),A('--options',default=''),A('--asked-at',default=''),A('--decision',default=''),A('--by',default=''),A('--owner',default=''),A('--action',default=''),A('--waiting-on',default=''),A('--recheck',default=''));B('report',cmd_report,'Summary or one thread as JSON',A('--thread',default=''));B('baseline',cmd_baseline,'Close old never-surfaced NEW threads (needs owner OK)',A('--before',required=_E),A(D,default='baseline reviewed with owner OK'));B('export-sheet-values',cmd_export_sheet,'TSV of all threads for the Sheet mirror');return E
def main(argv=_C):A=build_parser().parse_args(argv);return A.func(A)
if __name__=='__main__':sys.exit(main())
```
### `ledger_mirror_values.py`
```python
#!/usr/bin/env python3
import csv,io,json,os,subprocess,sys
# ============================== CONFIG ==============================
SHEET_ID = "YOUR_SHEET_ID"      # CHANGE ME: the Google Sheet id (the long string in its URL)
TAB = "Ledger"                  # CHANGE ME if you name the tab differently
LEDGER_CORE = os.path.expanduser("~/email-ledger/ledger_core.py")   # CHANGE ME
# =====================================================================
tsv=subprocess.run([sys.executable,LEDGER_CORE,'export-sheet-values'],capture_output=True,text=True,check=True).stdout
rows=list(csv.reader(io.StringIO(tsv),delimiter='\t'))
print(json.dumps({'spreadsheetId':SHEET_ID,'range':f"{TAB}!A1",'clear_range':f"{TAB}!A:U",'rows':len(rows)-1,'values':rows}))
```
