"""Production policy. Only the authenticated vault may grant a lease, never a model client."""
import collections
import unicodedata
from copy import deepcopy
import concurrent.futures
import contextlib
import datetime
import email.utils
import hashlib
import math
import re
import secrets
import threading
import time

import gateway_api as gw
import report, channels, bedrock
import v5_state as vs
from quota.integration import quota_view
from gate import check, digest
from guard import Book, day, price

from daily import Catalog, PARALLEL, Refused, quote
TARGETS = {'Anthropic':('api.anthropic.com','/v1'),'Perplexity':('api.perplexity.ai','/orchestrator/v1'),'deepseek':('api.deepseek.com','/v1'), 'router':('openrouter.ai','/api/v1'),
           'OpenAI':('api.openai.com','/v1'), 'Groq':('api.groq.com','/openai/v1'),
           'Gemini':('generativelanguage.googleapis.com','/v1beta/openai')}
POLICY = {v:dict(currency='USD') for v in set(vs.OFFICIAL.values())-{'bedrock','FOFA'}}
POLICY['bedrock']=dict(currency='USD')
TARGETS['bedrock']=(bedrock.HOST,'/openai/v1')
POLICY['deepseek'] = dict(currency='CNY', cny_tool=2000000, cny_total=5000000)
FLOOR = 100000
LIMIT_MAX = 100000000


def effective(ctrl):
    pools=gw.limits(POLICY)
    for name,limits in ctrl.get('daily_limits',{}).items():
        check(name in pools and set(limits)=={'tool_limit','total_limit'})
        a,b=limits['tool_limit'],limits['total_limit']
        check(type(a)==type(b)==int and 0<a<=b<=LIMIT_MAX)
        pools[name]=dict(limits)
    return pools


def identity(row):
    if not vs.keyed(row) or not vs.testable(row) or row.get('directory_entry'):
        return None
    host = vs.site(row)
    vendor = vs.official(host)
    if vendor=='bedrock' or vendor not in POLICY or row.get('key_type','auto') not in ('official','auto') or vs.relay(row):
        return None
    if row.get('balance_mode') in ('dashboard','panel','relay') or row.get('panel') or (row.get('quota_v5') or {}).get('kind') in ('subscription','plan'):
        return None
    prefix = TARGETS.get(vendor,(host,vs.PREFIXES.get(host,'/v1')))[1]
    prefixes=('', '/v1',prefix) if vendor in TARGETS else ('',*vs.prefixes(host))
    if '/coding/' in row['base_url'] or host.startswith('coding.') or row['base_url'].rstrip('/') not in {'https://'+host+p for p in prefixes}:
        return None
    meta = ' '.join(str(row.get(k,'')) for k in ('provider','source','tags','label','gateway_origin','service','note'))
    if re.search(r'cc[\s_-]*switch|codex|claude[ -]?(max|pro|login)|会员|中转|relay|new-api|one-api|aws|oauth|订阅',meta,re.I):
        return None
    if any(row.get(k) for k in ('shared','subscription','balance_token','balance_user','cc_switch','refresh_token','relay','access_token')):
        return None
    if not re.fullmatch(r'[!-~]{16,512}',row['key']) or row['key'].startswith(('ya29.','ASIA','AKIA','sk-ant-oat','eyJ')):
        return None
    return vendor


def suspect(row):
    text=' '.join(str(row.get(k,'')) for k in ('label','name','note','tags','source','provider','service'))
    text=re.sub(r'[\s_\-\u200b-\u200f]+','',unicodedata.normalize('NFKC',text).casefold())
    return bool(re.search('拼车|拼車|共用|公用|朋友的|借来|借來|车队|車隊|包月|shared|共享|合租',text))


def proofs(row,vendor,now):
    # Vault Perplexity probes have no Orchestrator provenance.
    found={}
    if vendor=='Perplexity': return found
    for ok,at,_,model,_ in report.attempts(row):
        when=report.when(at)
        if not model or not when.tzinfo: continue
        ts=when.timestamp()
        if row.get('gateway_rotated_at',0)<ts<=now and ts>found.get(model,[0])[0]:
            found[model]=[ts,'ok' if ok else 'failed',None,0]
    return found


def decision(row,ctrl,now,*,before_refresh=False,trusted=False):
    vendor = identity(row)
    if not vendor:
        return None,'仅限官方 API 钥匙；共享、会员及未通过严格测试的中转站不收。'
    fp = digest(row['key'])
    excluded = ctrl.get('excluded',[])
    if fp in excluded or row['id'] in excluded:
        return None,'已手动拿掉，不会自动放回。'
    if not (gw.flags(row)[1] or gw.consent(row) in ctrl.get('included',[])):
        if not trusted: return None,'待确认：请老板核实来源和使用权后再放进来。'
        if ctrl.get('auto_official',True) is not True: return None,'自动放入已关闭。'
    if any(row.get(k) for k in ('paused','revoked','disabled')):
        return None,'已暂停或作废。'
    q = vs.metrics(row)
    view = quota_view(row,now)
    verdict = report.verdict(dict(row,quota=q,quota_view=view),datetime.datetime.fromtimestamp(now,gw.TZ))
    if verdict['state']!='good' or (vendor=='router' and view.get('access_state')=='free_only'):
        return None,'状态不是「能用」，暂不派发。'
    balance = None
    if vendor in ('deepseek','router'):
        if before_refresh:
            return True,''
        amount=gw.micros(q.get('remaining'))
        checked=report.when(q.get('checked_at'))
        if checked and checked.tzinfo and now-checked.timestamp()>=300: return None,"余额已过期，开闸复核后再派发。"
        if (q.get('state')!='available' or q.get('unit')!=POLICY[vendor]['currency'] or q.get('stale')
                or q.get('unlimited') or not amount or amount<0 or q.get('platform_available') is False
                or view.get('unconfirmed') or view.get('estimated') or not checked or not checked.tzinfo
                or not 0<=now-checked.timestamp()<300 or checked.timestamp()<=row.get('gateway_rotated_at',0)):
            return None,'余额不足或需要重新核实。'
        if vendor=='router':
            spend=view.get('spendable') or {}
            usable=gw.micros(spend.get('value'))
            if spend.get('unit')!='USD' or not usable or usable<0:
                return None,'没有可用的付费模型额度。'
            amount=min(amount,usable)
        balance={'micro':amount}
    acct = q.get('account')
    if not isinstance(acct,str) or not re.fullmatch('[0-9a-f]{12,64}',acct):
        acct = fp
    wallet = digest(vendor+':'+acct)
    expires = report.expiry(row,q) or float('inf')
    if balance:
        expires = min(expires,report.when(q['checked_at']).timestamp()+300)
    return dict(fp=fp,verified=proofs(row,vendor,now),key=row['key'],account=wallet,vendor=vendor,expires=expires,
                money=balance['micro'] if balance else None,id=row['id'],
                proof=verdict.get('at') or '',binding=gw.binding(row),models=tuple(row.get('models') or ()),unknown=acct==fp),''


def retry(header,now):
    try:
        if header.isdecimal(): return min(253402300799,math.ceil(now)+max(1,int(header[:12])))
        when = email.utils.parsedate_to_datetime(header)
        if when.tzinfo: return math.ceil(max(now+1,when.timestamp()))
    except (ValueError,OverflowError,AttributeError,TypeError,IndexError): pass
    return math.ceil(now+60)


class Session(gw.LabSession):
    def __init__(self,api,book,addresses):
        super().__init__(api,addresses[0][1],secrets.token_hex(24),POLICY,
                         owner_token=secrets.token_hex(24),wire=api.send)
        self.book, self.addresses = book, addresses
        self.rows, self.tools, self.tickets = {}, {}, {}
        self.catalog=Catalog(book.db)
        self.channels=channels.Channels(book.db)
        self.limits=effective({})
        self.lane = threading.local()
        self.score = collections.Counter()
        self.busy = collections.Counter()
        self.slots = threading.BoundedSemaphore(32)
        self.until = 0
        self.last = ''
        self.proc = None
        self.embedded = False
        self.refreshing={}; self.cutoffs={}; self.workers=threading.BoundedSemaphore(4)
        with book.db as db:
            db.execute('CREATE TABLE IF NOT EXISTS rejected(fp TEXT PRIMARY KEY, code INTEGER, proof TEXT)')

            db.execute('CREATE TABLE IF NOT EXISTS account_pin(ticket TEXT PRIMARY KEY, approved TEXT)')
        # Seed exactly once per installation ledger. No notes or secret values persisted.
        with api.store.locked() as fd, book.db as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS confirmed(id TEXT PRIMARY KEY,fp TEXT,initial_risk INTEGER)')
            if not db.execute("SELECT 1 FROM confirmed WHERE id='' ").fetchone():
                _,state=api.store.load(fd); vs.upgrade(state)
                for r in state['items'].values():
                    created=report.when(r.get('created_at'))
                    if not created or not created.tzinfo or created>=datetime.datetime(2026,12,26,tzinfo=gw.TZ): continue
                    if decision(r,{},time.time(),before_refresh=True,trusted=True)[0]:
                        db.execute('INSERT INTO confirmed VALUES(?,?,?)',(r['id'],digest(r['key']),int(suspect(r))))
                db.execute("INSERT INTO confirmed VALUES('','',0)")
            self.authorized={i:(fp,risk) for i,fp,risk in db.execute('SELECT * FROM confirmed') if i}

    def owner_added(self,r):
        if not identity(r) or suspect(r): return
        with self.lock:
            fp=digest(r['key'])
            with self.book.db as db:
                db.execute('INSERT OR REPLACE INTO confirmed VALUES(?,?,0)',(r['id'],fp))
            self.authorized[r['id']]=(fp,0)

    def trusted(self,r):
        fp,risk=self.authorized.get(r['id'],(None,0))
        return bool(fp and r.get('key') and digest(r['key'])==fp and (risk or not suspect(r)))

    def decide(self,r,ctrl,now,*,verified=False,**kwargs):
        # Never mutate the vault on read. Pin the first verified account to this approval.
        base=gw.consent(r,unresolved=True); current=gw.consent(r)
        included=ctrl.get('included',[]); trusted=self.trusted(r)
        if base in included or trusted or current in included:
            ticket=ctrl.get('approvals',{}).get(base,base)
            with self.lock:
                pin=self.book.db.execute('SELECT approved FROM account_pin WHERE ticket=?',(ticket,)).fetchone()
                if pin and current!=pin[0] and (gw.account(r) or verified):
                    return None,'待确认：这把换过账号，要重新勾。'
                if verified and not pin and gw.account(r):
                    with self.book.db as db: db.execute('INSERT INTO account_pin VALUES(?,?)',(ticket,current))
            if base in included and base!=current: ctrl=dict(ctrl,included=[*included,current])
        return decision(r,ctrl,now,trusted=trusted,**kwargs)

    def generation(self):
        return self.book.db.execute('SELECT generation FROM barrier WHERE id=1').fetchone()[0]

    def live(self):
        return (self.running.is_set() and time.monotonic()<self.until
                and (self.embedded or (self.proc is not None and self.proc.poll() is None))
                and not self.done.is_set())

    def stop(self):
        with self.lock:
            self.refreshing.clear()
            self.until=0
            self.running.clear()
            self.rows.clear(); self.tools.clear(); self.tickets.clear()
            try:
                with self.book.db as db:
                    db.execute('UPDATE barrier SET generation=generation+1')
                    db.execute('UPDATE control SET stopped=1')
                return True
            except Exception: return False

    def request(self,event=None):
        with self.lock:
            check(event is None)
            if self.running.is_set() and not self.live():
                self.last='授权到期或转发进程退出，请检查后手动重开。'; self.stop()
            now=time.time()
            active=collections.Counter(r['vendor'] for r in self.rows.values() if r['expires']>now and not self.cool(r,now))
            return dict(self.book.report(now),generation=self.generation(),state='ready' if self.live() else 'stopped',
                        limits=self.limits,vendors={v:dict(active=active[v]) for v in self.policy},last_failure='')

    def control(self,api,fd,vid,state,action,body,generation):
        ctrl=state.get('gateway_control',{})
        auto=ctrl.get('auto_official',True) is True
        if body is None and action in ('status','channels'):
            with self.lock:
                self.limits=effective(ctrl)
                status=gw.public_status(state,self)
                status['bedrock']=bedrock.status(state,self.book.db,day(time.time()))
                warnings=self.catalog.warnings(time.time())
                available=self.listing(None)
                summary=self.channels.summary(self)
                if action=='channels':
                    return dict(version=gw.form(state,self.generation()),models=available,channel_summary=summary)
                status['route_health']=self.channels.health(self,time.time())
                compact,counters=self.channels.compact(summary)
                status.update(channel_totals=counters,models_total=len(available),channels_url='/v5/gateway/channels')
                summary=compact
                available={k:v for k,v in available.items() if k in compact or k in ('auto','auto-best')}
            status.update(auto_official=auto,limits_editable=True,limit_max=LIMIT_MAX,price_warnings=warnings,
                          price_expired=all(any(x['expired'] and x['vendor']==v for x in warnings) for v in TARGETS),
                          addresses=[dict(vendor='auto',protocol='openai',url='http://%s:%d/v1'%a) for a in self.addresses],
                          models=available,channel_summary=summary,blocked_models=channels.BLOCKED)
            if self.last: status['last_failure']=self.last
            return dict(status,version=gw.form(state,self.generation()))
        if body is None and action=='candidates':
            # Overlay only the live grant's measurement, never a stale grant or another key.
            with self.lock:
                now=time.time(); items=state['items'].copy(); active=set(); opened=self.live()
                if opened:
                    for grant in self.rows.values():
                        ident=grant['id']; old=items.get(ident)
                        if (not old or now>=grant['expires'] or gw.binding(old)!=grant['binding']
                            or old.get('quota_v5')!=grant['source_quota']): continue
                        active.add(ident)
                        if 'fresh_quota' in grant: items[ident]=dict(old,quota_v5=grant['fresh_quota'])
                rejected=dict(self.book.db.execute('SELECT fp,code FROM rejected'))
                hints=self.hints(now)
            view=dict(state,items=items); groups=gw.candidates(view,now); entries=gw.entries(view)
            for g in groups:
                for x in g['items']:
                    r=entries[x['id']]
                    row,reason=self.decide(r,ctrl,now)
                    excluded=r['id'] in ctrl.get('excluded',[]) or (identity(r) and digest(r['key']) in ctrl.get('excluded',[]))
                    can,_=decision(r,dict(ctrl,auto_official=True,excluded=[]),now,before_refresh=True,trusted=True)
                    if row and row['fp'] in rejected:
                        reason='余额不足，等待新的正常检查。' if rejected[row['fp']]==402 else '钥匙无效或被拒绝，已停用。'
                        row=can=None
                    if row and opened and row['vendor'] in TARGETS and row['id'] not in active:
                        row=None; reason='总闸尚未确认有效授权或最新余额，暂停派发。'
                    if row:
                        x.update(hints.get(row['id'],{}))
                        with self.lock: x['channel_summary']=self.channels.summary(self,[row])
                    x.update(gateway=bool(row),owned=bool(row) or x['owned'],excluded=bool(excluded),eligible=bool(can),
                             reason=reason or ('' if row['vendor'] in TARGETS else '已纳入，暂无可靠价表。'),gateway_reason='',can_refresh=False)
            return dict(version=gw.form(state,generation),groups=groups,auto_official=auto)
        if action=='bedrock/check': return bedrock.control(self,api,fd,vid,state,body,generation)
        if action not in ('auto','batch','limits'): return None
        if not isinstance(body,dict) or body.get('version')!=gw.form(state,generation): gw.deny(409,'请刷新后重选。')
        ctrl=state.setdefault('gateway_control',{})
        if action=='limits':
            if set(body)!={'version','pool','tool_limit','total_limit'} or body['pool'] not in ('USD','CNY:deepseek'):
                gw.deny(400,'请选择美元或 DeepSeek 人民币。')
            a,b=body['tool_limit'],body['total_limit']
            if not (type(a)==type(b)==int and 0<a<=b<=LIMIT_MAX):
                gw.deny(400,'请输入正整数微单位，单工具不超过总额，总额不超过 100 元或 100 美元。')
            ctrl.setdefault('daily_limits',{})[body['pool']]=dict(tool_limit=a,total_limit=b)
        elif action=='auto':
            if set(body)!={'enabled','version'} or type(body['enabled']) is not bool: gw.deny(400,'请指定开关。')
            ctrl['auto_official']=body['enabled']
        else:
            rows=gw.entries(state)
            if set(body)!={'changes','version'}: gw.deny(400,'请检查提交内容。')
            gw.validate_batch(rows,body['changes'])
            excluded=set(ctrl.get('excluded',[])); included=set(ctrl.get('included',[]))
            for c in body['changes']:
                r=rows[c['id']]
                if not identity(r): gw.deny(409,'只收官方 API 钥匙，中转站未通过严格测试。')
                ids={r['id'],digest(r['key'])}
                base=gw.consent(r,unresolved=True)
                included.difference_update({gw.consent(r),base})
                if c['gateway']:
                    _,reason=decision(r,dict(ctrl,auto_official=True,excluded=[]),time.time(),before_refresh=True,trusted=True)
                    if reason: gw.deny(409,reason)
                    excluded-=ids; included.add(gw.consent(r))
                    ctrl.setdefault('approvals',{})[base]=secrets.token_hex(16)
                else:
                    excluded|=ids; included.discard(gw.consent(r))
            ctrl.update(excluded=sorted(excluded),included=sorted(included))
        if not self.stop(): gw.deny(503,'无法确认全停。')
        ctrl.update(enabled=False,nonce=secrets.token_hex(16))
        api.store.save(fd,vid,state)
        if action=='limits':
            self.limits=effective(ctrl)
            return dict(ok=True,enabled=False,version=gw.form(state,self.generation()))
        if action=='batch':
            for val,name in ((True,'放进'),(False,'撤下')):
                items=[rows[c['id']] for c in body['changes'] if c['gateway']==val]
                if items: gw.receipt(api,name,items)
        return dict(ok=True,enabled=False,auto_official=ctrl.get('auto_official',True),version=gw.form(state,self.generation()))

    def withdraw(self,state):
        # Called with the vault writer lock held. A failed write may pause but never grant.
        with self.lock:
            for ident in list(self.authorized):
                item=state['items'].get(ident)
                if not item or not self.trusted(item):
                    self.authorized.pop(ident)
                    with self.book.db as db: db.execute('DELETE FROM confirmed WHERE id=?',(ident,))
            for ident,record in list(self.refreshing.items()):
                if state['items'].get(record['id'])!=record: self.refreshing.pop(ident)
            for fp,old in list(self.rows.items()):
                if old['vendor']=='bedrock':
                    fresh=bedrock.grant(state,time.time())
                    if not fresh or fresh['models']!=old['models'] or fresh['binding']!=fp or fresh['id']!=old['id']: del self.rows[fp]
                    continue
                item=state['items'].get(old['id'])
                if (not item or gw.binding(item)!=old['binding'] or not identity(item)
                    or any(item.get(k) for k in ('revoked','disabled','paused'))
                    or item.get('quota_v5')!=old['source_quota'] or item.get('auto_probe')!=old['source_probe']
                    or tuple(item.get('models') or ())!=old['models']
                    or not self.decide(item,state.get('gateway_control',{}),time.time(),before_refresh=True)[0]):
                    del self.rows[fp]

    @contextlib.contextmanager
    def balance_authority(self,metadata):
        # Check the generation and row ticket again after TLS setup.
        with self.lock:
            epoch,opening,host,fp=self.lane.check
            check(epoch==self.generation() and (opening or self.live()) and not self.done.is_set())
            if not opening:
                ident,record=self.lane.ticket
                check(self.refreshing.get(ident) is record)
            check(len(metadata)==2 and metadata[0].rstrip('/')=='https://'+host)
            check(not self.book.db.execute('SELECT 1 FROM rejected WHERE fp=? AND code!=402',(fp,)).fetchone())
            yield

    def background(self,r,v,epoch,cutoff):
        # The caller owns the vault lock. Only snapshot and enqueue here, never wait for I/O.
        ident=gw.consent(r); stamp=gw.mac(r.get('quota_v5'))
        with self.lock:
            due,errors,q,last=self.cache.get(ident,(0,0,None,None))
            if (last!=stamp or time.monotonic()>=due) and ident not in self.refreshing and self.workers.acquire(False):
                record=deepcopy(r); self.refreshing[ident]=record
                local={ident:(due,errors,q,last)}
                def run():
                    try:
                        self.lane.check=(epoch,False,vs.site(record),digest(record['key']))
                        self.lane.ticket=(ident,record)
                        self.refresh_balance(record,False,ident,v,cache=local)
                        with self.api.store.locked() as fd:
                            _,state=self.api.store.load(fd); vs.upgrade(state)
                            current=state['items'].get(record['id']); ctrl=state.get('gateway_control',{})
                            with self.lock:
                                if (self.refreshing.get(ident) is record and self.live() and epoch==self.generation()
                                    and current==record and ctrl.get('enabled') is True
                                    and self.decide(current,ctrl,time.time(),before_refresh=True)[0]):
                                    self.cache[ident]=local[ident]; self.cutoffs[ident]=cutoff
                    except Exception:
                        with self.lock: self.last='余额复核未完成，过期项暂停。'
                    finally:
                        with self.lock:
                            if self.refreshing.get(ident) is record: del self.refreshing[ident]
                        self.workers.release()
                threading.Thread(target=run,daemon=True).start()
            if last==stamp and q is not None: return dict(r,quota_v5=q)
            old=self.rows.get(digest(r['key']))
            if (last is None and old and old.get('fresh_quota') and old['source_quota']==r.get('quota_v5')
                    and old['binding']==gw.binding(r)): return dict(r,quota_v5=old['fresh_quota'])

    def sync(self,state,opening=None,persist=None):
        ctrl=state['gateway_control']
        check(ctrl.get('enabled') is True)
        with self.lock:
            epoch=self.generation()
            check(opening==epoch if opening is not None else self.live())
            cutoff=dict(self.book.db.execute("SELECT account,sum(amount) FROM cost WHERE phase='actual' GROUP BY account"))
            blocked={x[0] for x in self.book.db.execute('SELECT fp FROM rejected WHERE code!=402')}
        selected={}
        def inspect(r):
            v=identity(r)
            if not v or v not in TARGETS or digest(r['key']) in blocked: return
            self.lane.check=(epoch,opening is not None,vs.site(r),digest(r['key']))
            row,_=self.decide(r,ctrl,time.time())
            if v in ('deepseek','router'):
                if not row and not self.decide(r,ctrl,time.time(),before_refresh=True)[0]: return
                ident=gw.consent(r)
                if opening is not None:
                    candidate=self.refresh_balance(r,True,ident,v)
                    self.cutoffs[ident]=cutoff
                else: candidate=self.background(r,v,epoch,cutoff)
                if not candidate or gw.account(r) and gw.account(r)!=gw.account(candidate): return
                row,_=self.decide(candidate,ctrl,time.time(),verified=True)
                if row: row.update(fresh_quota=candidate['quota_v5'],cutoff=self.cutoffs.get(ident,{}))
            if row:
                row.update(source_quota=r.get('quota_v5'),source_probe=r.get('auto_probe'))
            return row
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            for r in pool.map(inspect,state['items'].values()):
                if r: selected[r['fp']]=r
        aws=bedrock.grant(state,time.time())
        if aws: selected[aws['fp']]=aws
        # Equal anonymous DeepSeek balances can represent the very same wallet.
        anonymous={}
        for fp,r in sorted(selected.items()):
            if r['vendor']=='deepseek' and r['unknown']:
                r['account']=anonymous.setdefault(r['money'],r['account'])
        with self.lock:
            check(epoch==self.generation() and (opening is not None or self.live()))
            with self.book.db as db:
                for fp,code,proof in db.execute('SELECT * FROM rejected').fetchall():
                    if fp in selected:
                        if code!=402 or selected[fp]['proof']<=proof: del selected[fp]
                        else: db.execute('DELETE FROM rejected WHERE fp=?',(fp,))
                wallets={}
                for r in selected.values():
                    if r['money'] is None: continue
                    acct=r['account']; val=r['money']; limit=r['cutoff'].get(acct,0)
                    wallets[acct]=min(wallets.get(acct,(val,limit)),(val,limit))
                for acct,(amount,limit) in wallets.items(): self.book.snapshot(acct,amount,limit)
                if opening is not None:
                    check(selected and any(ctrl.get('tools',{}).values()))
                    db.execute('UPDATE control SET stopped=0')
                    db.execute('UPDATE barrier SET generation=generation+1')
                    self.last=''
                else: check(not self.book.state()[0])
            self.limits=effective(ctrl)
            self.rows=selected
            self.tools={h:k for k,h in ctrl.get('tools',{}).items() if h}
            self.until=time.monotonic()+5
            self.running.set()
            check(self.live())
            return [dict(id=r['id']) for r in selected.values()]

    def cool(self,r,now):
        result=self.book.db.execute('SELECT until_s FROM cooldown WHERE account=? AND until_s>?',(r['account'],now)).fetchone()
        return result[0] if result else 0

    def hints(self,now):
        hints={}; groups=collections.defaultdict(list)
        if not self.live(): return hints
        for r in self.rows.values():
            if now>=r['expires']: continue
            until=self.cool(r,now)
            if until: hints[r['id']]=dict(resting_until=math.ceil(until),share=0)
            elif self.busy[r['fp']]>=PARALLEL[r['vendor']]: hints[r['id']]=dict(share=0)
            else: groups[r['vendor'],r['account']].append(r)
        weights={}; totals=collections.Counter()
        for (v,acct),rows in groups.items():
            money=[r['money'] for r in rows if r['money'] is not None]
            spent=self.book.debit(acct)
            w=(max(0,min(money)-spent-FLOOR) if money else 1)/(1+sum(self.busy[r['fp']] for r in rows))
            totals[v]+=w
            for r in rows: weights[r['id']]=(v,w/len(rows))
        for ident,(v,w) in weights.items():
            if totals[v]: hints[ident]=dict(share=round(100*w/totals[v]))
        return hints

    def remaining(self,app,pool,now):
        total,mine=self.book.db.execute('SELECT coalesce(sum(amount),0),coalesce(sum(CASE WHEN app=? THEN amount END),0) FROM cost WHERE day=? AND pool=?',(app,day(now),pool)).fetchone()
        lim=self.limits[pool]
        return min(lim['tool_limit']-mine,lim['total_limit']-total)

    def listing(self,app):
        # Snapshot only: never advance the picker or create a reservation.
        with self.lock:
            if not self.live(): return {}
            now=time.time(); out={}; apps=[app] if app else set(self.tools.values())
            budgets={pool:max((self.remaining(a,pool,now) for a in apps),default=0) for pool in self.limits}
            rows=collections.defaultdict(list); wallets={}; debits={}
            for r in self.rows.values():
                v=r['vendor']; acct=r['account']
                if now>=r['expires'] or self.cool(r,now) or self.busy[r['fp']]>=PARALLEL[v]: continue
                if acct not in wallets:
                    spent=self.book.debit(acct)
                    debits[acct]=spent
                    wallets[acct]=(r['money'] if r['money'] is not None else 10**14)-spent-FLOOR
                elif r['money'] is not None: wallets[acct]=min(wallets[acct],r['money']-debits[acct]-FLOOR)
                rows[v].append(r)
            for m,spec in self.catalog.models.items():
                v=spec[0]
                if not rows[v] or not self.catalog.valid(m,now): continue
                import native, daily
                budget=budgets['CNY:deepseek' if v=='deepseek' else 'USD']
                if v=='bedrock': budget=min(budget,bedrock.remaining(self.book.db,day(now)))
                chat=None if m in daily.NATIVE_ONLY else quote(dict(model=m,messages=[dict(role='user',content='')],max_tokens=1),self.catalog,now)['upper']
                needs={}
                for f in native.formats(spec):
                    q=dict(model=m,input='hi',max_output_tokens=1) if f=='responses' else dict(model=m,messages=[dict(role='user',content='hi')],max_tokens=1,thinking={'type':'disabled'})
                    needs[f]=native.quote(q,self.catalog,now,f)['upper']
                for r in rows[v]:
                    if not channels.fits(r,m,spec): continue
                    left=min(budget,wallets[r['account']])
                    if any(left>=n and self.channels.state(r,m+'@'+f,spec,now)[0] in ('verified','first_use') for f,n in needs.items()): out[m]=v
                    if chat is None or left<chat: continue
                    state,_=self.channels.state(r,m,spec,now)
                    if state=='verified':
                        out['auto']=out['auto-best']='auto'
                        for alias,group in channels.SAME.items():
                            if m in group: out[alias]='aggregate'
                        out['official/'+m if m in channels.SAME else m]=v
                    if state=='first_use': out[m]=v
            return out

    def pick(self,app,model,upper,attempted,epoch,spec=None,p=None):
        # Smooth weighted round robin between wallets, then least busy key within one wallet.
        with self.lock:
            if not self.live() or epoch!=self.generation() or app not in self.tools.values(): raise Refused(503,'网关已全停或授权过期。')
            now=time.time()
            if not self.catalog.valid(model,now) or (spec and spec!=self.catalog.models[model]): raise Refused(503,'该模型价表刚刚变更或过期，请重新查询。')
            v=self.catalog.models[model][0]; pool='CNY:deepseek' if v=='deepseek' else 'USD'
            lim=self.limits[pool]
            history=(p or {}).get('history_model',model)
            short=upper-self.remaining(app,pool,now)
            if v=='bedrock' and upper>bedrock.remaining(self.book.db,day(now)): raise Refused(429,'Bedrock 今日独立上限 2 美元，剩余额度不足。')
            if short>0: raise Refused(429,'今日额度不足，还差 %.6f %s（已计入在途预占）。'%(short/1e6,pool.split(':')[0]))
            groups=collections.defaultdict(list); waits=[]; floors=[]; busy=False; standby=set()
            for r in self.rows.values():
                if r['vendor']!=v or now>=r['expires']: continue
                if not channels.fits(r,model,self.catalog.models[model]): continue
                until=self.cool(r,now)
                if until: waits.append(until); continue
                state,hist=self.channels.state(r,history,self.catalog.models[model],now)
                if state=='cooldown': waits.append(hist[-1][3]); continue
                if r['fp'] in attempted or state=='testing': continue
                if p and 'probe' in p:
                    if p['probe']!=r['fp']: continue
                elif state!='verified' and not (state=='first_use' and p and p.get('first')): continue
                if self.busy[r['fp']]>=PARALLEL[v]: busy=True; continue
                if channels.recent_failure(hist,now):
                    standby.add(r['fp'])
                groups[r['account']].append(r)
            weights={}; wallets={}
            for acct,rows in groups.items():
                amounts=[r['money'] for r in rows if r['money'] is not None]
                balance=min(amounts) if amounts else 10**14
                spent=self.book.debit(acct)
                available=balance-spent-FLOOR
                if available<upper: floors.append(upper-available); continue
                weight=available if amounts else 1
                weights[acct]=weight/(1+sum(self.busy[r['fp']] for r in rows))
                wallets[acct]=dict(pool=pool,tool=lim['tool_limit'],total=lim['total_limit'],account=acct,balance=balance,floor=FLOOR)
                if v=='bedrock': wallets[acct]['vendor_limit']=bedrock.LIMIT
            if not weights:
                if waits:
                    wait=max(1,math.ceil(min(waits)-now)); raise Refused(429,'厂商限流，请在 %d 秒后重试。'%wait,wait)
                if busy: raise Refused(429,'所有可用钥匙都在忙，请稍后重试。',1)
                raise Refused(503,'扣除保底及待对账金额后余额不足，还差 %.6f %s。'%(min(floors)/1e6,pool.split(':')[0]) if floors else '没有可用渠道，待实测、连续失败或授权已过期。')
            # Keep every wallet's conservative balance floor. Prefer healthy routes only
            # after filtering for the request's actual cost and any explicit probe target.
            preferred=[a for a in weights if any(x['fp'] not in standby for x in groups[a])]
            if preferred:
                weights={a:weights[a] for a in preferred}
            for a,w in weights.items():
                self.score[a]+=w
            acct=max(weights,key=self.score.get); self.score[acct]-=sum(weights.values())
            r=min(groups[acct],key=lambda x:(x['fp'] in standby,self.busy[x['fp']],self.score[x['fp']]))
            first=self.channels.state(r,history,self.catalog.models[model],now)[0]=='first_use'
            rid,reason=self.book.reserve(now,app,v,wallets[acct],upper)
            if reason: raise Refused(429,'已到今日上限或账户保底。')
            if first or (p and 'probe' in p):
                try: self.channels.save(r,history,[now,'testing',None,0])
                except Exception:
                    try: self.book.settle(rid,0,0)
                    finally: self.stop()
                    raise
            self.busy[r['fp']]+=1; self.score[r['fp']]+=1
            return r,rid

    def finish(self,r,rid,code,header,actual,p=None,ok=False,ms=None):
        with self.lock:
            fp=r['fp']; self.busy[fp]-=1
            try:
                if p:
                    now=time.time()
                    outcome='ok' if ok else 'truncated' if p.get('truncated') else 'permission' if code==462 else 'tier' if code==460 else 'limited' if code in (429,461) else 'failed'
                    self.channels.save(r,p.get('history_model',p['model']),[now,outcome,ms,retry(header,now) if outcome=='limited' else 0])
                    if ok: self.channels.remember(p)
                    elif code==462 and p.get('country'): self.last='AWS 拒绝当前出口（403），用之前确认出口在美国。'
                    elif code==462 and p.get('retention'): self.last='AWS 账号未开此型号（数据保留设置），不是钥匙失效。'
                    elif code==462: self.last='该模型没有访问权限，暂停此渠道。'
                    elif code==460: self.last='该模型账户等级不足，暂停此渠道。'
                    elif code==461: self.last='模型过载，按厂商要求冷却。'
                if code in (401,402,403):
                    self.rows.pop(fp,None)
                    self.last='余额不足，已暂停。' if code==402 else '钥匙无效或被拒绝，已停用。'
                    with self.book.db as db: db.execute('INSERT OR REPLACE INTO rejected VALUES(?,?,?)',(fp,code,r['proof']))
                if code==429: self.last='厂商限流，正在等待。'
                self.book.settle(rid,actual,retry(header,time.time()) if code==429 else 0)
            except Exception:
                self.last='记账失败，已全停；请核对账本后手动重开。'; self.stop(); raise
