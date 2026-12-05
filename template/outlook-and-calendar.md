# Outlook Web triage and calendar

**What it does / why it's token-efficient:** a debug-port script reads Inbox/Sent/focus from Outlook Web as text (300-char snippets); the ledger lists only new work (~0 model tokens until the report).

Starting code: save, run, and revise on your machine. This never signs in.

**Save to** `~/email-ledger/body-extract/` (`owa_cdp_extract.py`, `extract_bodies.py`, `run_window.py`); they import `ledger_core.py`.

Read-only. One actor on the Outlook tab. On sign-in, MFA, or "Request Too Long", stop. Turn auto mark-as-read OFF.

Setup: venv + `pip install playwright`. Start Chromium yourself with `--remote-debugging-port=9222` and a dedicated `--user-data-dir` (localhost only; never expose the port). Edit `# CHANGE ME`. Verify with `identify`, `list`, one `read`.

Workflow: window = last good run to now (2 h overlap). `run_window.py --folder sent|inbox|focus`, then `ledger_core.py ingest` (Sent first), `classify --mode morning --mark-surfaced`, `record-run`. Report P1/P2/P3, focus, morning re-asks, and counts.

## Calendar holds and OOO

**What it does / why it's token-efficient:** one work calendar, color, and first body line for every hold, plus a short OOO checklist.

Holds go on `WORK_CALENDAR` (not personal unless asked) with `HOLD_CATEGORY` (default Purple), no attendees. Body starts `Added by <ASSISTANT_NAME>`, then the full source email if any. No create/accept/invite/send-updates without OK.

OOO: draft dates, covering person, and text; set automatic replies only after OK. Stop on sign-in or MFA. Record dates. No OOO script shipped.

## Code

### `owa_cdp_extract.py`
```python
#!/usr/bin/env python3
import argparse,json,re,sys,time,urllib.request
from pathlib import Path
# ============================== CONFIG ==============================
# Regex for YOUR Outlook Web mail URL (the tab must be signed in already; this script never signs in).
OWA_RE = re.compile(r"^https://outlook\.(office|office365|live|cloud)\.(com|microsoft)/mail")  # CHANGE ME if your OWA host differs
CDP_HOST = "127.0.0.1"  # CHANGE ME only if Chromium runs elsewhere (keep it local: the CDP port is full browser control)
DEFAULT_OUT = "tmp/raw.json"  # CHANGE ME (raw captures hold full bodies: keep them in a private temp dir)
# =====================================================================
ROW='[role="option"]'
PANE_BODY='[aria-label="Message body"], [role="document"]'
MEETING_BODY='[role="main"] [data-testid*="Meeting" i], [role="main"] [aria-label*="meeting" i] [dir]'
SEL={'subject':'[role="main"] [role="heading"]','from':'[role="main"] [aria-label^="From"], [role="main"] span[title*="@"]','to':'[role="main"] [aria-label^="To"]','cc':'[role="main"] [aria-label^="Cc"]','sent':'[role="main"] [data-testid="SentReceivedSavedTime"]','attachments':'[role="main"] [aria-label*="attachment" i] [title]'}
def identify(ports):
	for A in ports:
		try:D=json.load(urllib.request.urlopen(f"http://{CDP_HOST}:{A}/json/list",timeout=3))
		except Exception as E:print(f"{A}\tERROR {E}");continue
		for B in D:
			if B.get('type')=='page':C=B.get('url','');print(f"{A}\t{"OWA"if OWA_RE.match(C)else"-"}\t{B.get("title","")[:60]}\t{C.split("?")[0][:80]}")
def is_unread(label):A=label;return bool(A)and A.lstrip().lower().startswith('unread')
def txt(page,sel,many=False):
	A=page.locator(sel)
	try:
		if many:return[A for A in(A.nth(B).get_attribute('title')for B in range(min(A.count(),20)))if A]
		return A.first.inner_text(timeout=1500).strip()if A.count()else''
	except Exception:return''
def find_owa(browser):
	A=[A for B in browser.contexts for A in B.pages if OWA_RE.match(A.url)]
	if len(A)!=1:sys.exit(f"expected exactly 1 OWA tab, found {len(A)}; aborting")
	return A[0]
def main():
	C=argparse.ArgumentParser();C.add_argument('mode',choices=['identify','list','read']);C.add_argument('--port',type=int,action='append',required=True,help='Chromium --remote-debugging-port (your CDP port)');C.add_argument('-n',type=int,default=5);C.add_argument('--max-reads',type=int,default=0,help='stop after this many clicked rows (0 = no cap)');C.add_argument('--allow-unread',action='store_true');C.add_argument('--out',default=DEFAULT_OUT);C.add_argument('--restore-selection',action='store_true',help='re-click the row that was selected before the run (by data-convid); no keystrokes');C.add_argument('--max-body',type=int,default=4000);B=C.parse_args()
	if B.mode=='identify':return identify(B.port)
	if len(B.port)!=1:sys.exit('list/read need exactly one --port')
	from playwright.sync_api import sync_playwright as P
	with P()as Q:
		R=Q.chromium.connect_over_cdp(f"http://{CDP_HOST}:{B.port[0]}");E=find_owa(R);I=E.locator(ROW);K=min(I.count(),B.n)
		if B.mode=='list':
			for F in range(K):D=I.nth(F);print(json.dumps({'i':F,'label':D.get_attribute('aria-label'),'convid':D.get_attribute('data-convid'),'itemid':D.get_attribute('data-item-id')or D.get_attribute('id')}))
			return
		G=[];L=E.locator(ROW+'[aria-selected="true"]');M=L.first.get_attribute('data-convid')if L.count()else None
		for F in range(K):
			D=I.nth(F);N=D.get_attribute('aria-label')or'';A={'i':F,'label':N,'was_unread':is_unread(N),'convid':D.get_attribute('data-convid')}
			if A['was_unread']and not B.allow_unread:A['skipped']='unread';G.append(A);continue
			if B.max_reads and sum(1 for A in G if'ms'in A)>=B.max_reads:break
			S=time.monotonic();D.click(button='left',modifiers=[],timeout=3000);E.locator(PANE_BODY).first.wait_for(timeout=8000);A.update({A:txt(E,B,A=='attachments')for(A,B)in SEL.items()});H=''
			for T in range(10):
				H=txt(E,PANE_BODY)
				if H:break
				H=txt(E,MEETING_BODY)
				if H:A['body_source']='meeting';break
				time.sleep(.3)
			A['body']=H[:B.max_body]
			for O in('to','cc'):A[O]=re.sub('^(To|Cc):\\s*','',A[O]).replace('\n',' ').strip()
			A['ms']=int((time.monotonic()-S)*1000);A['label_after']=I.nth(F).get_attribute('aria-label')or'';A['unread_after']=is_unread(A['label_after']);A['restored_unread']=not A['was_unread']or A['unread_after']
			if A['was_unread']and not A['unread_after']:print(f"WARN row {F} was unread and is now read; needs manual Mark as unread",file=sys.stderr)
			G.append(A)
		if B.restore_selection:
			if M:
				J=E.locator(f'{ROW}[data-convid="{M}"]')
				if J.count()and not is_unread(J.first.get_attribute('aria-label')or''):J.first.click(button='left',timeout=3000);print('selection restored',file=sys.stderr)
				else:print('WARN previous selection not restorable (gone or unread)',file=sys.stderr)
			else:print('NOTE nothing was selected before; deselect needs Esc (keystroke) - left selected',file=sys.stderr)
		Path(B.out).parent.mkdir(parents=True,exist_ok=True);json.dump(G,open(B.out,'w'),indent=2);print(f"wrote {len(G)} records -> {B.out}")
if __name__=='__main__':main()
```
### `extract_bodies.py`
```python
#!/usr/bin/env python3
import argparse,json,os,re,sys
from datetime import datetime
# ============================== CONFIG ==============================
LEDGER_DIR = os.path.expanduser(os.environ.get("LEDGER_DIR", "~/email-ledger"))  # CHANGE ME: folder holding ledger_core.py
OWNER_DISPLAY_NAME = "Doe, Jane"          # CHANGE ME: your name exactly as OWA shows it in the From/To lists
OWNER_EMAILS = ("you@example.edu",)       # CHANGE ME: all your addresses, lower-case
REDACT = [re.compile(r"\bMRN[:#\s]*\d{5,}\b", re.I),            # CHANGE ME: add patterns that must never reach the ledger
          re.compile(r"\b\d{1,2}/\d{1,2}/(19|20)\d{2}\b")]       # (record numbers, dates of birth, ...)
# =====================================================================
sys.path.insert(0,LEDGER_DIR)
import ledger_core as ledger
QUOTE=re.compile('^\\s*(From:\\s|-{2,}\\s*Original Message|_{5,}\\s*$|On .{3,200}wrote:\\s*$|>)',re.I|re.M)
PANE_SENT=re.compile('(\\d{1,2}/\\d{1,2}/\\d{4})\\s+(\\d{1,2}:\\d{2})\\s*([AP]M)',re.I)
def strip_quoted(body):A=body;B=QUOTE.search(A or'');return A[:B.start()]if B else A or''
def clean(body,n):
	A=re.sub('\\s+',' ',strip_quoted(body)).strip()
	for B in REDACT:A=B.sub('[redacted]',A)
	return A[:n]
def pane_sent(s):
	A=PANE_SENT.search(s or'')
	if not A:return
	return datetime.strptime(' '.join(A.groups()).upper(),'%m/%d/%Y %I:%M %p').strftime('%Y-%m-%d %H:%M:00')
def tidy(s):s=re.sub('^\\s*(To|Cc|From):\\s*','',s or'',flags=re.I);return re.sub('\\s*;\\s*','; ',re.sub('\\s+',' ',s)).strip(' ;')
EMAIL_RE=re.compile('[\\w.+-]+@[\\w-]+(?:\\.[\\w-]+)+')
def split_from(frm):A=frm;A=(A or'').split(';')[0].strip();B=EMAIL_RE.search(A);C=B.group(0)if B else'';D=re.sub('<[^>]*>|\\(.*?\\)','',A).replace(C,'').strip(' ,<>"\'')if A else'';return D,C
def convert(rec,asof,folder,chars=300):
	D=folder;A=rec
	if A.get('skipped'):return None,None
	B=ledger.parse_aria_label(A.get('label',''),asof,'Sent'if D=='sent'else'Inbox');C=re.search('(\\d{1,2})/(\\d{1,2})/(\\d{4})\\s*$',(A.get('label')or'').strip());E=pane_sent(A.get('sent'))or(f"{int(C[3]):04d}-{int(C[1]):02d}-{int(C[2]):02d} 00:00:00"if C else None)
	if not B and E and A.get('subject'):K,R=ledger.strip_state_prefixes(A.get('label',''));B={'sender':'','to':'','subject':A['subject'],'sent':E,'_sent_date_only':not pane_sent(A.get('sent')),'conversation_id':None,'message_id':None,'from_me':False,'_flags':K}
	if not B:return None,('unparsed','label/pane')
	B=dict(B);L=tidy(A.get('from'));M,N=split_from(L);F=D=='sent'or N.lower()in OWNER_EMAILS or ledger.is_owner(M);B['from_me']=F;O,G,P=tidy(A.get('from')),tidy(A.get('to')),tidy(A.get('cc'));H,I=split_from(O);J=(B.get('sender')or'').strip()
	if F:B['sender']=OWNER_DISPLAY_NAME if D=='sent'else H or J or OWNER_DISPLAY_NAME;B['to']=G or B.get('to','')or''
	else:B['sender']=H or J or I;B['to']=G
	B['cc']=P;B['sender_email']=I;B['sent']=pane_sent(A.get('sent'))or B['sent']
	if A.get('subject'):B['subject']=A['subject'].strip()
	B['conversation_id']=A.get('convid')or None;B['snippet']=clean(A.get('body',''),chars);Q=('NOT_RESTORED_UNREAD',A.get('label','')[:60])if A.get('was_unread')and not A.get('restored_unread')else None;return B,Q
def main():
	A=argparse.ArgumentParser();A.add_argument('raw');A.add_argument('out');A.add_argument('--asof',required=True);A.add_argument('--folder',choices=['inbox','sent'],required=True);A.add_argument('--chars',type=int,default=300);B=A.parse_args();G=datetime.strptime(B.asof,'%Y-%m-%d');D,E=[],[]
	for H in json.load(open(B.raw)):
		F,C=convert(H,G,B.folder,B.chars)
		if F:D.append(F)
		if C:E.append(C)
	json.dump(D,open(B.out,'w'),indent=2)
	for C in E:print('WARN',*C,file=sys.stderr)
	print(f"{len(D)} rows -> {B.out}; {len(E)} warnings")
if __name__=='__main__':main()
```
### `run_window.py`
```python
#!/usr/bin/env python3
import argparse,re,atexit,copy,fcntl,json,os,shutil,sys,tempfile,time
from datetime import datetime,timedelta
from pathlib import Path
HERE=Path(__file__).resolve().parent
# ============================== CONFIG ==============================
LEDGER_DIR = os.path.expanduser(os.environ.get("LEDGER_DIR", "~/email-ledger"))  # CHANGE ME: folder holding ledger_core.py
OWA_MAIL_BASE = "https://outlook.office.com/mail"   # CHANGE ME: your Outlook Web mail URL (no trailing slash)
CDP_PORT = 9222                                      # CHANGE ME: Chromium --remote-debugging-port (or pass --port)
FOCUS_FOLDER_DISPLAY = "@focus"                      # CHANGE ME: left-pane folder name of your 'must process' folder (lower-case)
DONE_CATEGORY_NAME = "done"                          # CHANGE ME: Outlook category meaning 'nothing pending' (must match ledger_core.DONE_CATEGORY)
# =====================================================================
sys.path.insert(0,str(HERE))
sys.path.insert(0,LEDGER_DIR)
import ledger_core as ledger,extract_bodies as eb
from owa_cdp_extract import CDP_HOST,OWA_RE,ROW,PANE_BODY,MEETING_BODY,SEL,txt,is_unread,find_owa
LOCK=HERE/'run_window.lock'
FOLDER_URL={'inbox':OWA_MAIL_BASE+'/inbox','sent':OWA_MAIL_BASE+'/sentitems'}
CAT_PREFIX='Search for all messages with the category '
DT_TITLE_RE=re.compile('^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\\s+(\\d{1,2})/(\\d{1,2})/(\\d{4})\\s+(\\d{1,2}):(\\d{2})\\s*([AP]M)$')
EMAIL_TITLE_RE=re.compile('^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$')
class Abort(Exception):0
def open_folder(page,name):A=page;A.locator(f'[role="treeitem"][data-folder-name="{name}"]').first.click(button='left',timeout=5000);A.locator(ROW).first.wait_for(timeout=20000);time.sleep(1.2);guard(A)
def parse_list_row(label,titles,buttons):
	D=buttons;C=label;A=titles;G=[A[len(CAT_PREFIX):]for A in A if A.startswith(CAT_PREFIX)];H=next((A for A in A if EMAIL_TITLE_RE.match(A)),'');E=''
	for I in A:
		F=DT_TITLE_RE.match(I.strip())
		if F:J,K,L,B,M,N=F.groups();B=int(B)%12+(12 if N=='PM'else 0);E=f"{int(L):04d}-{int(J):02d}-{int(K):02d} {B:02d}:{M}:00";break
	O='Unflag this message'in D or bool(re.search('\\bFlagged\\b',C));return{'categories':G,'sender_email':H,'sent':E,'flagged':O,'unread':'Mark as read'in D,'replied':bool(re.match('^(?:\\w+\\s)*?Replied\\b',C))}
def read_focus(page,max_scrolls,asof):
	B=page;open_folder(B,FOCUS_FOLDER_DISPLAY);I,C,F=[],set(),0
	for Q in range(max_scrolls):
		J=B.locator(ROW);L=len(C)
		for M in range(J.count()):
			D=J.nth(M)
			try:E=D.get_attribute('data-convid',timeout=1000);K=D.get_attribute('aria-label',timeout=1000)or''
			except Exception:continue
			if not E or E in C:continue
			C.add(E);N=[A.get_attribute('title')or''for A in D.locator('[title]').all()];O=[A.get_attribute('aria-label')or A.get_attribute('title')or''for A in D.locator('button').all()];A=parse_list_row(K,N,O);G=ledger.parse_aria_label(K,asof,'Inbox')or{};I.append({'sender':G.get('sender')or A['sender_email'],'sender_email':A['sender_email'],'to':'','subject':G.get('subject')or'','sent':A['sent']or G.get('sent')or'','conversation_id':E,'message_id':None,'from_me':False,'snippet':'','flagged':A['flagged'],'categories':A['categories'],'unread':A['unread'],'replied':A['replied'],'folder_snapshot':'focus'})
		F=F+1 if len(C)==L else 0
		if F>=3:break
		P=B.locator(ROW).count();H=B.locator(ROW).nth(P//2).bounding_box();B.mouse.move(H['x']+H['width']/2,H['y']+5);B.mouse.wheel(0,600);time.sleep(.7)
	return I
def lock():
	A=open(LOCK,'w')
	try:fcntl.flock(A,fcntl.LOCK_EX|fcntl.LOCK_NB)
	except BlockingIOError:sys.exit('another run_window holder is active; exiting')
	A.write(f"{os.getpid()} {datetime.now().isoformat(timespec="seconds")}\n");A.flush();return A
def guard(page):
	A=page
	if not OWA_RE.match(A.url):raise Abort('left Outlook (sign-in/redirect?)')
	if'Request Too Long'in(A.title()or''):raise Abort('Request Too Long')
	B=A.locator('[role="dialog"], [role="alertdialog"]')
	for D in range(min(B.count(),5)):
		C=(B.nth(D).inner_text(timeout=1000)or'').lower()
		if any(A in C for A in('read receipt','sign in','verify your identity','duo')):raise Abort('blocking dialog: '+next(A for A in('read receipt','sign in','verify your identity','duo')if A in C))
def read_row(page,row,max_body):
	A=page;B={};D=time.monotonic();row.click(button='left',timeout=3000);A.locator(PANE_BODY).first.wait_for(timeout=8000);guard(A);B.update({B:txt(A,C,B=='attachments')for(B,C)in SEL.items()});C=''
	for E in range(10):
		C=txt(A,PANE_BODY)
		if C:break
		C=txt(A,MEETING_BODY)
		if C:B['body_source']='meeting';break
		time.sleep(.3)
	B['body']=C[:max_body];B['ms']=int((time.monotonic()-D)*1000);return B
def main():
	C=argparse.ArgumentParser();C.add_argument('--since',default='');C.add_argument('--until');C.add_argument('--folder',choices=['inbox','sent','focus'],default='inbox');C.add_argument('--out',required=True);C.add_argument('--port',type=int,default=CDP_PORT);C.add_argument('--allow-unread',action='store_true');C.add_argument('--keep-bodies',action='store_true');C.add_argument('--max-reads',type=int,default=200);C.add_argument('--max-scrolls',type=int,default=60);C.add_argument('--chars',type=int,default=300);A=C.parse_args()
	if A.folder=='focus':return main_focus(A)
	if not A.since:C.error('--since is required for inbox/sent')
	m=lock();f=time.monotonic();g=datetime.now().isoformat(timespec='seconds');L=ledger.parse_window_arg(A.since);O=ledger.parse_window_arg(A.until,end=True)if A.until and A.until!='now'else datetime.now();P=L.replace(hour=0,minute=0,second=0);X=datetime.now();Q=Path(tempfile.mkdtemp(prefix='owa-bodies-',dir=HERE))
	if not A.keep_bodies:atexit.register(shutil.rmtree,Q,True)
	M,R,B=[],set(),{'started':g,'folder':A.folder,'since':A.since,'until':A.until,'read':0,'skipped_unread':0,'out_of_window':0,'errors':[]};from playwright.sync_api import sync_playwright as h
	try:
		with h()as i:
			F=find_owa(i.chromium.connect_over_cdp(f"http://{CDP_HOST}:{A.port}"));F.goto(FOLDER_URL[A.folder]);F.locator(ROW).first.wait_for(timeout=20000);guard(F);S=False;Y=set()
			for n in range(A.max_scrolls):
				T=F.locator(ROW);Z=[]
				for a in range(T.count()):
					try:Z.append((T.nth(a).get_attribute('data-convid',timeout=1000),T.nth(a).get_attribute('aria-label',timeout=1000)or''))
					except Exception:0
				for(G,H)in Z:
					U=F.locator(f'{ROW}[data-convid="{G}"]').first
					if not G or G in R:continue
					D=ledger.parse_aria_label(H,X,'Sent'if A.folder=='sent'else'Inbox')
					if not D:
						N=re.search('(\\d{1,2})/(\\d{1,2})/(\\d{4})\\s*$',H.strip())
						if not N:
							if H not in Y:Y.add(H);B['unparsed']=B.get('unparsed',0)+1
							continue
						D={'sent':f"{int(N[3]):04d}-{int(N[1]):02d}-{int(N[2]):02d} 00:00"}
					I=datetime.strptime(D['sent'][:16],'%Y-%m-%d %H:%M');R.add(G)
					if os.environ.get('RW_DEBUG'):print('dbg',D['sent'],H.split()[-3:-2]if False else'',file=sys.stderr)
					j=I.hour==0 and I.minute==0
					if I<(P if j else L):
						if I<P:S=True
						B['out_of_window']+=1;continue
					if I>O:B['out_of_window']+=1;continue
					E={'label':H,'convid':G,'was_unread':is_unread(H)}
					if E['was_unread']and not A.allow_unread:E['skipped']='unread';B['skipped_unread']+=1;M.append(E);continue
					if B['read']>=A.max_reads:S=True;break
					try:E.update(read_row(F,U,20000))
					except Abort:raise
					except Exception as J:B['errors_row']=B.get('errors_row',0)+1;R.discard(G);continue
					k=F.locator(f'{ROW}[data-convid="{G}"]').first.get_attribute('aria-label')or'';E['unread_after']=is_unread(k);E['restored_unread']=E['unread_after']==E['was_unread'];M.append(E);B['read']+=1
					if E['unread_after']!=E['was_unread']:raise Abort(f"read state changed on a row (was_unread={E["was_unread"]}); auto-mark-as-read may be ON")
				if S:break
				b=F.locator(ROW).count()
				if not b:break
				V=F.locator(ROW).nth(b//2).bounding_box();F.mouse.move(V['x']+V['width']/2,V['y']+5);F.mouse.wheel(0,600);time.sleep(.8)
	except Abort as J:B['errors'].append(str(J))
	except Exception as J:B['errors'].append(f"{type(J).__name__}: {str(J).splitlines()[0][:120]}")
	(Q/'raw.json').write_text(json.dumps(M,indent=2));K,c=[],[]
	for U in M:
		D,d=eb.convert(U,X,A.folder,A.chars)
		if D:K.append(D)
		if d:c.append(list(d))
	W=[]
	for D in K:
		e=ledger.parse_sent_dt(D.get('sent')or'')
		if e is None:W.append(D);continue
		l=P if D.get('_sent_date_only')else L
		if l<=e<=O:W.append(D)
		else:B['out_of_window']+=1
	K=W;B['window']={'since':L.isoformat(timespec='minutes'),'until':O.isoformat(timespec='minutes')};B['ledger_ingest']='NOT performed by this script; run ledger_core.py ingest on --out (its printed counts are authoritative)';Path(A.out).write_text(json.dumps(K,indent=2));B.update({'rows_in_window_written':len(K),'warnings':c,'seconds':round(time.monotonic()-f,1),'bodies_kept':str(Q)if A.keep_bodies else None});print(json.dumps(B,indent=2));sys.exit(1 if B['errors']else 0)
def main_focus(a):
	H=lock();E=time.monotonic();B={'started':datetime.now().isoformat(timespec='seconds'),'folder':'focus','errors':[]};A=[];from playwright.sync_api import sync_playwright as F
	try:
		with F()as G:
			D=find_owa(G.chromium.connect_over_cdp(f"http://{CDP_HOST}:{a.port}"));guard(D)
			try:A=read_focus(D,a.max_scrolls,datetime.now())
			finally:
				try:open_folder(D,'inbox');B['returned_to']='inbox'
				except Exception as C:B['errors'].append(f"return to inbox failed: {str(C).splitlines()[0][:100]}")
	except Abort as C:B['errors'].append(str(C))
	except Exception as C:B['errors'].append(f"{type(C).__name__}: {str(C).splitlines()[0][:120]}")
	Path(a.out).write_text(json.dumps(A,indent=2));B.update({'rows':len(A),'flagged':sum(A['flagged']for A in A),'done_category':sum(any(A.casefold()==DONE_CATEGORY_NAME.casefold()for A in A['categories'])for A in A),'with_categories':sum(bool(A['categories'])for A in A),'category_counts':{B:sum(B in A['categories']for A in A)for B in sorted({B for A in A for B in A['categories']})},'missing_sent':sum(not A['sent']for A in A),'ledger_ingest':'NOT performed; run ledger_core.py ingest on --out','seconds':round(time.monotonic()-E,1)});print(json.dumps(B,indent=2));sys.exit(1 if B['errors']or not A else 0)
if __name__=='__main__':main()
```
