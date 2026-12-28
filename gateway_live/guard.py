#!/usr/bin/env python3
"""Fake-only v2. One dedicated loopback backend per vendor/account, no direct path."""
import email.utils, math
import contextlib, datetime, fcntl, http.client, json, os, re, sqlite3, sys, threading, time, uuid
from pathlib import Path
import meter
from gate import Backend, HOST, TTL, TZ, LocalServer, Handler, check, digest, identity, parse, plan, positive


MODEL_ROUTES = ('/v1/chat/completions','/v1/messages')


def day(now):
    return datetime.datetime.fromtimestamp(now,TZ).date().isoformat()


def price(p, i, o):
    # micro currency per million tokens, rounded UP independently
    return sum((positive(p[k])*n+999999)//1000000 for k,n in [('in',i),('out',o)])


def usage_cost(p,u,cap,path=None):
    if not isinstance(u,dict): return None
    a,b=('prompt_tokens','completion_tokens') if 'prompt_tokens' in u else ('input_tokens','output_tokens')
    for k,limit in [('prompt_tokens',p['context']),('input_tokens',p['context']),('completion_tokens',cap),('output_tokens',cap),('total_tokens',p['context']+cap)]:
        if type(u.get(k)) is int: check(u[k]<=limit)
    if path and (path=='/v1/messages') != (a=='input_tokens'): return None
    if 'total_tokens' in u and type(u['total_tokens']) is not int: return None
    if set(u)-{a,b,'total_tokens'}: return None
    i,o=u.get(a),u.get(b)
    if type(i)!=int or type(o)!=int or i<=0 or o<0 or u.get('total_tokens',i+o)!=i+o: return None
    check(i<=p['context'] and o<=cap)
    if 'tiers' in p: p=next(t for t in p['tiers'] if i<=t['through'])
    return price(p,i,o)


def retry_at(header,now):
    if header.isdecimal(): return math.ceil(now)+max(60,int(header))
    when=email.utils.parsedate_to_datetime(header)
    check(when.tzinfo is not None)
    return math.ceil(max(now+60,when.timestamp()))


class Book:
    def __init__(self,path,create=False):
        path=Path(path).absolute()
        if create:
            import tempfile
            # Publish only a closed, validated database; never replace an existing ledger.
            with tempfile.TemporaryDirectory(dir=path.parent) as stage:
                temp=Path(stage)/'book'; temp.touch(mode=0o600)
                self._open(temp,True); self.close()
                os.link(temp,path)
        self._open(path,False)

    def _open(self,path,create):
        self.db=self.file=None
        try: self._initialize(path,create)
        except BaseException:
            if self.db is not None: self.db.close()
            if self.file is not None: self.file.close()
            raise

    def _initialize(self,path,create):
        check(path.is_file() and not path.is_symlink() and not path.stat().st_mode&0o077)
        self.file=os.fdopen(os.open(str(path)+'.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),'rb+')
        try: fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError: self.file.close(); raise
        self.db=sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,check_same_thread=False,isolation_level='IMMEDIATE')
        self.db.execute('PRAGMA synchronous=FULL')
        if create:
            self.db.executescript('''CREATE TABLE control(id INTEGER PRIMARY KEY, stopped INTEGER, rev INTEGER, last_day TEXT, reason TEXT);
            INSERT INTO control VALUES(1,1,0,'','boot');
            CREATE TABLE currencies(vendor TEXT PRIMARY KEY, currency TEXT);
            CREATE TABLE cooldown(account TEXT PRIMARY KEY, until_s INTEGER);
            CREATE TABLE cost(id TEXT PRIMARY KEY, day TEXT, app TEXT, vendor TEXT, account TEXT, pool TEXT, upper INTEGER, amount INTEGER, phase TEXT);
            CREATE INDEX daily ON cost(day,pool,app); CREATE INDEX wallet ON cost(account);
            CREATE TABLE consent(name TEXT PRIMARY KEY, version INTEGER, fingerprint TEXT, active INTEGER);''')
        check(self.db.execute('pragma quick_check').fetchall()==[('ok',)])
        with self.db as db:
            db.execute('CREATE TABLE IF NOT EXISTS snapshots(account TEXT PRIMARY KEY, balance INTEGER, covered INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS pins(fp TEXT PRIMARY KEY, name TEXT, account TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS barrier(id INTEGER PRIMARY KEY, generation INTEGER NOT NULL)')
            db.execute('INSERT OR IGNORE INTO barrier VALUES(1,0)')
            db.execute('UPDATE barrier SET generation=generation+1')
            check(db.execute('UPDATE control SET stopped=1 WHERE id=1').rowcount==1)
            db.execute("UPDATE cost SET phase='estimated' WHERE phase='held'")

    def close(self):
        self.db.close(); self.file.close()

    def state(self):
        return self.db.execute('SELECT stopped,rev,last_day,reason FROM control WHERE id=1').fetchone()

    def debit(self,account):
        spent=self.db.execute('SELECT coalesce(sum(amount),0) FROM cost WHERE account=?',(account,)).fetchone()[0]
        prior=self.db.execute('SELECT covered FROM snapshots WHERE account=?',(account,)).fetchone()
        return spent-(prior[0] if prior else 0)

    def snapshot(self,account,balance,settled_before):
        # Never offset held, estimated, or concurrent settlements. Unexplained drops stay outstanding.
        old=self.db.execute('SELECT balance,covered FROM snapshots WHERE account=?',(account,)).fetchone()
        previous,covered=old or (balance,0)
        drop=previous-balance
        if 0<drop<=settled_before-covered: covered+=drop
        self.db.execute('INSERT OR REPLACE INTO snapshots VALUES(?,?,?)',(account,balance,covered))

    def reserve(self,now,app,vendor,w,upper):
        d=day(now); positive(upper)
        with self.db as db:
            db.execute('BEGIN IMMEDIATE')
            paused,_,last,_=self.state(); check(not paused and d>=last)
            db.execute('UPDATE control SET last_day=?',(d,))
            if db.execute('SELECT 1 FROM cooldown WHERE account=? AND until_s>?',(w['account'],now)).fetchone(): return None,'cooldown'
            total,mine=db.execute('SELECT coalesce(sum(amount),0),coalesce(sum(CASE WHEN app=? THEN amount END),0) FROM cost WHERE day=? AND pool=?',(app,d,w['pool'])).fetchone()
            if mine+upper>w['tool'] or total+upper>w['total']: return None,'daily_limit'
            if 'vendor_limit' in w:
                held=db.execute("SELECT coalesce(sum(amount),0) FROM cost WHERE day=? AND vendor=?",(d,vendor)).fetchone()[0]
                if held+upper>w['vendor_limit']: return None,'daily_limit'
            spent=self.debit(w['account'])
            if spent+upper+w['floor']>w['balance']: return None,'floor'
            rid=uuid.uuid4().hex
            db.execute("INSERT INTO cost VALUES(?,?,?,?,?,?,?,?,'held')",(rid,d,app,vendor,w['account'],w['pool'],upper,upper))
            return rid,None

    def settle(self,rid,actual=None,cool=0):
        with self.db as db:
            if cool:
                db.execute('INSERT OR REPLACE INTO cooldown SELECT account,max(?,coalesce((SELECT until_s FROM cooldown WHERE account=cost.account),0)) FROM cost WHERE id=?',(cool,rid))
            check(db.execute("UPDATE cost SET amount=coalesce(?,upper),phase=? WHERE id=? AND phase='held' AND (? IS NULL OR ? BETWEEN 0 AND upper)",(actual,'estimated' if actual is None else 'actual',rid,actual,actual)).rowcount==1)

    def report(self,now):
        rows=self.db.execute('''SELECT pool,vendor,app,sum(CASE WHEN phase='held' THEN amount ELSE 0 END),
            sum(CASE WHEN phase='actual' THEN amount ELSE 0 END),sum(CASE WHEN phase='estimated' THEN amount ELSE 0 END)
            FROM cost WHERE day=? GROUP BY 1,2,3 ORDER BY 1,2,3''',(day(now),))
        return dict(day=day(now),today=[dict(zip(('pool','vendor','app','held','actual','estimated'),r)) for r in rows],
                    pending=self.db.execute("SELECT count(*) FROM cost WHERE phase='held'").fetchone()[0])



def distribution(vendor, rows, at):
    # Only named cash-balance APIs omit identity. Group identical balances once for weights,
    # never use the grouping as a billing or cooldown identity.
    if any(r.get('account_unknown') for r in rows):
        check(vendor in ('deepseek','moonshot'))
        check(all(r.get('account_unknown') is True and r.get('account')=='unknown'
                  and r.get('verified_account') is None for r in rows))
        rows=[dict(r,account='cash_'+str(positive(r['available_micro'])),pool_permitted=True) for r in rows]
    return plan(rows,at)


class Guard:
    def __init__(self,boot,book):
        self.model_server=None
        self.book=book; self.lock=threading.RLock(); self.slots=threading.BoundedSemaphore(32)
        self.backends={identity(k):Backend(v) for k,v in boot['vendors'].items()}
        check(self.backends and len({b.port for b in self.backends.values()})==len(self.backends))
        self.auth=boot['management_sha256']; check(re.fullmatch('[a-f0-9]{64}',self.auth))
        self.owner_auth=boot['owner_sha256']; check(re.fullmatch('[a-f0-9]{64}',self.owner_auth) and self.owner_auth!=self.auth)
        self.until=0; self.tools={}; self.wallet={}; self.broken=False; self.policy=None

    def generation(self):
        return self.book.db.execute('SELECT generation FROM barrier WHERE id=1').fetchone()[0]

    def live(self):
        return not self.broken and self.until>time.monotonic() and self.start<=time.time()<self.end

    def note(self,reason):
        with self.book.db as db: db.execute('UPDATE control SET reason=?',(reason,))

    def stop(self,why):
        self.until=0; self.tools={}; self.wallet={}
        try:
            with self.book.db as db:
                db.execute('UPDATE barrier SET generation=generation+1')
                db.execute('UPDATE control SET stopped=1,reason=?',(why,))
            clean=True
            for backend in self.backends.values():
                try: backend.sync({})
                except Exception: clean=False
            if not clean: self.broken=True
        except Exception:
            self.broken=True
            raise

    def model_listener(self):
        # Only the bound model socket and supported route names cross the control channel.
        server=self.model_server
        if server is None or not server.listening or server.RequestHandlerClass is not Model or server.gate is not self:
            return None
        try:
            host,port=server.socket.getsockname()
        except OSError:
            return None
        if host!=HOST: return None
        return dict(host=host,port=port,routes={
            v:[path for path in MODEL_ROUTES if path in b.channels] for v,b in self.backends.items()})

    def status(self):
        now=time.time(); stopped,rev,_,reason=self.book.state(); live=self.live() and not stopped
        counts={}
        for v,b in self.backends.items():
            w=self.wallet.get(v)
            cool=self.book.db.execute('SELECT until_s FROM cooldown WHERE account=?',(w['account'],)).fetchone() if w else None
            counts[v]=dict(active=len(b.owned) if live and w and (not cool or cool[0]<=now) else 0,
                           retry_at=cool[0] if cool and cool[0]>now else None)
        totals={}
        for v,w in self.wallet.items():
            totals[w['pool']]={'tool_limit':w['tool'],'total_limit':w['total']}
        return dict(generation=self.generation(),limits=totals,state='fault'  if self.broken else 'stopped' if stopped else 'ready' if live else 'closed',
                    rev=rev,vendors=counts,model_listener=self.model_listener(),last_failure=reason,**self.book.report(now))

    def command(self,d,owner=False):
        try: return self._command(d,owner)
        except Exception:
            self.stop('control_fault'); raise

    def _command(self,d,owner):
        if d['op']=='revoke':
            # A deletion or credential change is a barrier, never an implicit regrant.
            self.until=0
            with self.book.db as db:
                name=identity(d['vendor'])+':'+identity(d['id'])
                db.execute("INSERT INTO consent VALUES(?,?,'',0) ON CONFLICT(name) DO UPDATE SET active=0,version=max(version,excluded.version)",(name,positive(d['version'])))
                db.execute('UPDATE control SET rev=max(rev,?)',(positive(d['rev']),))
            self.stop('revoked'); return self.status()
        if d['op']=='stop':
            self.stop('manual'); return self.status()
        check(not self.broken)
        if self.until and not self.live(): self.stop('expired'); raise ValueError
        paused,rev,_,_=self.book.state(); stamp=positive(d['at_ms'])/1000
        opening=d['op']=='open'
        check('resume' not in d and positive(d['rev'])>rev and positive(d.get('generation'))==self.generation())
        if opening:
            check(owner and paused and not self.book.db.execute("SELECT 1 FROM cost WHERE phase='held'").fetchone())
        else: check(not owner and d['op']=='sync' and not paused and self.live())
        policy=dict(tools=d['tools'],vendors={v:{k:x for k,x in obj.items() if k!='rows'} for v,obj in d['vendors'].items()},
                    usd_tool=d.get('usd_tool',2000000),usd_total=d.get('usd_total',5000000))
        self.until=0; self.start=stamp; self.end=stamp+TTL
        now=time.time(); check(stamp<=now<self.end)
        mono=time.monotonic(); tools={}; wallet={}; wanted={}; approvals={}
        with self.book.db as db:
            db.execute('UPDATE control SET stopped=1,rev=?',(d['rev'],))
        for t in d['tools']:
            k=t['sha256']; app=identity(t['app'])
            check(re.fullmatch('[a-f0-9]{64}',k) and k not in tools and k not in (self.auth,self.owner_auth) and app not in tools.values())
            tools[k]=app
        check(tools and set(d['vendors'])==set(self.backends))
        for v,b in self.backends.items():
            item=d['vendors'][v]; rows=item['rows']; eligible=[]
            check(len(rows)==len({identity(r['id']) for r in rows}))
            active=[r for r in rows if r.get('suspended') is not True]
            allowed=distribution(v,active,int(now*1000)); check(len(allowed)==len(active))
            for r in rows:
                name=v+':'+identity(r['id']); ver=positive(r['version']); account=identity(r['account'])
                if account=='unknown':
                    check(v in ('deepseek','moonshot') and r.get('account_unknown') is True and r.get('verified_account') is None)
                else: check(r.get('verified_account')==account and not r.get('account_unknown'))
                suspended=r.get('suspended') is True
                fp=r['fingerprint'] if suspended else digest(r['secret'])
                check(re.fullmatch('[0-9a-f]{64}',fp) and name not in approvals)
                with self.book.db as db:
                    db.execute('INSERT OR IGNORE INTO pins VALUES(?,?,?)',(fp,name,account))
                    check(db.execute('SELECT name,account FROM pins WHERE fp=?',(fp,)).fetchone()==(name,account))
                old=self.book.db.execute('SELECT version,fingerprint,active FROM consent WHERE name=?',(name,)).fetchone()
                if type(r.get('approved_version'))!=int or r['approved_version']!=ver or (old and not (ver>old[0] or old==(ver,fp,1))): continue
                approvals[name]=(ver,fp)
                if suspended: continue
                eligible.append(r)
                self.end=min(self.end,r['checked_ms']/1000+300,positive(r['expires_ms'])/1000)
            floor=positive(item['floor'])
            if eligible and eligible[0]['account']=='unknown':
                eligible=[r for r in eligible if r['available_micro']>floor]
            wanted[v]=distribution(v,eligible,int(now*1000)); models=b.inspect()
            if not eligible: continue
            acct,={identity(r['account']) for r in eligible}
            currency=item['currency']; check(currency in ('USD','CNY'))
            with self.book.db as db:
                db.execute('INSERT OR IGNORE INTO currencies VALUES(?,?)',(v,currency))
                check(db.execute('SELECT currency FROM currencies WHERE vendor=?',(v,)).fetchone()==(currency,))
            if v=='deepseek' and currency=='CNY':
                self.end=min(self.end,positive(item['price_until_ms'])/1000)
                check(time.time()<self.end)
            usd=currency=='USD'; prices=item['prices']; check(prices and set(prices)<=models)
            prices={k:meter.rate(v) for k,v in prices.items()}
            for p in prices.values():
                positive(price(p,p['context'],1024))
            wallet[v]=dict(secrets=tuple(x[0] for x in wanted[v].values()),account=v+':'+acct,pool='USD' if usd else 'CNY:'+v,prices=prices,
                floor=floor,balance=min(r['available_micro'] for r in eligible),
                tool=positive(d.get('usd_tool',2000000) if usd else item['cny_tool']),
                total=positive(d.get('usd_total',5000000) if usd else item['cny_total']))
        policy['approvals']=approvals
        check((wallet or not opening) and len(approvals)==sum(len(x['rows']) for x in d['vendors'].values()))
        if not opening: check(policy==self.policy)
        self.policy=policy
        with self.book.db as db:
            db.execute('UPDATE consent SET active=0')
            for name,(ver,fp) in approvals.items(): db.execute('INSERT OR REPLACE INTO consent VALUES(?,?,?,1)',(name,ver,fp))
        for v,b in self.backends.items():
            b.sync(wanted[v]); check(set(wallet.get(v,{}).get('prices',{}))<=b.inspect())
        self.until=mono+self.end-now; check(self.live()); self.tools=tools; self.wallet=wallet
        with self.book.db as db: db.execute('UPDATE control SET stopped=0')
        return self.status()

    def watch(self,done):
        while not done.wait(.2):
            with self.lock:
                if self.until and not self.live():
                    try: self.stop('expired')
                    except Exception: pass

    def begin(self,token,v,path,data,c):
        if self.broken or not self.live() or v not in self.wallet: return 503
        app=self.tools.get(digest(token))
        if not app: return 401
        b=self.backends[v]; w=self.wallet[v]; p=w['prices'].get(data['model'])
        if not p or path not in b.channels:
            self.note('unpriced_or_route'); return 403
        cap=data.get('max_tokens',data.get('max_output_tokens'))
        upper=price(p,p['context'],cap)
        now=time.time()
        if not self.start<=now<self.end or time.monotonic()>=self.until: return 503
        rid,why=self.book.reserve(now,app,v,w,upper)
        if not rid:
            self.note(why); return 429
        c.secrets=w['secrets']; c.charge=(rid,p,cap); key=b.channels[path]['key']
        headers={'Content-Type':'application/json'}
        if path=='/v1/messages': headers.update({'x-api-key':key,'anthropic-version':'2023-06-01'})
        else: headers['Authorization']='Bearer '+key
        payload=json.dumps(data,allow_nan=False)
        if not self.live():
            # Lease elapsed during the ledger transaction; no bytes have been sent.
            with self.book.db as db:
                check(db.execute("DELETE FROM cost WHERE id=? AND phase='held'",(rid,)).rowcount==1)
            c.charge=None
            return 503
        c.request('POST',path,payload,headers)
        return 0


class Model(Handler):
    def do_POST(self):
        gate=self.server.gate
        parts=self.path.split('/',2)
        if len(parts)!=3 or parts[1] not in gate.backends: return self.reject(404)
        vendor=parts[1]; self.path='/'+parts[2]
        if self.path not in MODEL_ROUTES:
            return self.reject(404)
        if not gate.slots.acquire(False):
            return self.reject(429)
        sent = False
        try:
            try:
                check(not self.headers.get('Transfer-Encoding') and not self.headers.get('Content-Encoding'))
                length, = self.headers.get_all('Content-Length')
                check(length.isdigit() and 0 < int(length) <= 65536)
                tokens = self.headers.get_all('Authorization',[])
                if self.path=='/v1/messages' and not tokens:
                    token, = self.headers.get_all('x-api-key')
                else:
                    auth, = tokens
                    check(auth.startswith('Bearer ') and not self.headers.get_all('x-api-key'))
                    token = auth[7:]
                check(token.isascii() and token)
                raw = self.rfile.read(int(length))
                check(len(raw)==int(length))
                body = parse(raw)
                check(isinstance(body.get('model'),str) and type(body.get('stream',False)) is bool)
                field = 'input' if self.path=='/v1/responses' else 'messages'
                cap = 'max_output_tokens' if field=='input' else 'max_tokens'
                check(set(body)<={'model',field,'stream',cap} and field in body and positive(body[cap])<=1024)
                if field=='input':
                    check(isinstance(body['input'],str))
                    body['store'] = False
                else:
                    messages = body['messages']
                    check(isinstance(messages,list) and 1 <= len(messages) <= 128)
                    for msg in messages:
                        check(set(msg)=={'role','content'} and msg['role'] in ('user','assistant','system'))
                        check(isinstance(msg['content'],str))
            except Exception:
                return self.reject(400)
            c=http.client.HTTPConnection(HOST,gate.backends[vendor].port,timeout=3)
            with contextlib.closing(c):
                with gate.lock: denied=gate.begin(token,vendor,self.path,body,c)
                if denied: return self.reject(denied)
                r=c.getresponse(); rid,p,cap=c.charge
                meter.clean(r.getheaders(),meter.patterns(c.secrets))
                if r.status!=200:
                    with gate.lock:
                        if r.status==429:
                            retry=r.getheader('Retry-After','60')
                            gate.book.settle(rid,None,retry_at(retry,time.time()))
                            c.charge=None; gate.note('upstream_429')
                        else:
                            gate.book.settle(rid); c.charge=None
                            if r.status in (401,402,403):
                                with gate.book.db as db: db.execute('UPDATE consent SET active=0 WHERE instr(name,?)=1',(vendor+':',))
                            gate.stop('upstream_'+str(r.status))
                    return self.reject(429 if r.status==429 else 502)
                if body.get('stream'):
                    check(r.getheader('Content-Type','').startswith('text/event-stream'))
                    self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.end_headers(); sent=True
                    def emit(buf):
                        self.wfile.write(buf); self.wfile.flush()
                    usage,terminal=meter.stream(r,self.path,body['model'],emit,lambda u:usage_cost(p,u,cap,self.path),c.secrets)
                    check(r.length in (None,0))
                else:
                    length=r.length
                    buf=r.read(4194305); check(len(buf)<=4194304 and (length is None or length==len(buf)))
                    usage=meter.envelope(buf,self.path,body['model'],c.secrets)
                actual=usage_cost(p,usage,cap,self.path)
                with gate.lock:
                    gate.book.settle(rid,actual); c.charge=None
                if sent: emit(terminal)
                else:
                    self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers(); sent=True
                    self.wfile.write(buf)
        except Exception:
            with gate.lock:
                if 'c' in locals() and getattr(c,'charge',None) and 'r' not in locals():
                    gate.broken=True  # the backend may still have an undispatched request
                gate.stop('stream_cut' if sent else 'transport_or_meter')
            if not sent: self.reject(503)
        finally:
            gate.slots.release()
            if 'c' in locals() and getattr(c,'charge',None):
                with gate.lock: gate.book.settle(c.charge[0])


class Admin(Handler):
    def do_GET(self):
        self.handle_op(False)

    def do_POST(self):
        self.handle_op(True)

    def handle_op(self,write):
        g=self.server.gate
        auth=self.headers.get_all('Authorization',[])
        if len(auth)!=1 or not auth[0].startswith('Bearer ') or not auth[0].isascii(): return self.reject(401)
        secret=digest(auth[0][7:]); owner=secret==g.owner_auth
        if secret!=g.auth and not (owner and write): return self.reject(401)
        if self.path!=('/event' if write else '/status'): return self.reject(404)
        try:
            if write:
                length,=self.headers.get_all('Content-Length'); check(0<int(length)<=262144 and not self.headers.get('Transfer-Encoding'))
                d=parse(self.rfile.read(int(length)))
            with g.lock:
                try: out=g.command(d,owner=owner) if write else g.status()
                except Exception:
                    g.until=0
                    raise
        except Exception:
            with g.lock:
                try: g.stop('control_fault')
                except Exception: pass
            return self.reject(503)
        raw=json.dumps(out).encode(); self.send_response(200); self.send_header('Content-Type','application/json'); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(raw)


class Quiet(LocalServer):
    listening=False

    def server_activate(self):
        super().server_activate()
        self.listening=True  # Darwin may not support getsockopt(SO_ACCEPTCONN).

    def server_close(self):
        self.listening=False
        super().server_close()

    def handle_error(self,*args): pass


def main():
    os.umask(0o077); boot=parse(sys.stdin.buffer.readline()); check(boot['mode']=='lab')
    book=Book(sys.argv[1],boot.get('create_ledger') is True); g=Guard(boot,book); done=threading.Event()
    with Quiet((HOST,0),Model) as m, Quiet((HOST,0),Admin) as a:
        g.model_server=m
        for s in (m,a):
            s.gate=g; threading.Thread(target=s.serve_forever,daemon=True).start()
        threading.Thread(target=g.watch,args=(done,),daemon=True).start()
        print(json.dumps(dict(model=m.server_port,management=a.server_port)),flush=True)
        # A failed purge poisons this process; only a fresh stopped instance can recover.
        def parent():
            try:
                while os.read(0,4096): pass
            finally: done.set()
        threading.Thread(target=parent,daemon=True).start()
        try:
            while not done.wait(.1):
                if g.broken: raise SystemExit(1)
        finally:
            done.set()
            with g.lock:
                g.stop('shutdown')
            m.shutdown(); a.shutdown()


if __name__=='__main__': main()
