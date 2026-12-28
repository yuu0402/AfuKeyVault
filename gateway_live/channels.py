"""Exact channel identity, bounded observations and model routing. Caller holds Session.lock."""
import collections
import hashlib
import json
import time
from daily import Refused, quote, capabilities, wire_model

TTL=7*86400
# Values are exact catalog IDs. A provider-qualified ID is never expanded.
SAME={
 'deepseek-v4-pro':('deepseek-v4-pro','perplexity/deepseek-v4-pro-0813','deepseek/deepseek-v4-pro-0813'),
 'deepseek-flash':('deepseek-flash','perplexity/deepseek-v4.1-flash-1214'),
 'gpt-6.3-astra':('gpt-6.3-astra','pplx/openai/gpt-6.3-astra','openai/gpt-6.3-astra'),
 'gemini-4-carbon':('gemini-4-carbon','pplx/google/gemini-4-carbon','google/gemini-4-carbon'),
 'claude-opus-5-6':('pplx/anthropic/claude-opus-5-6','anthropic/claude-opus-5.6'),
}
TOP={m for group in SAME.values() for m in group}
import awswire
for _name in awswire.PROFILES:
    _alias=_name.split('/')[-1]
    SAME[_alias]=(*SAME.get(_alias,()),_name)
    if _alias in ('claude-sonnet-5-6','claude-opus-5-5','gpt-6.3-astra'): TOP.add(_name)
MAIN=TOP|set(awswire.PROFILES)|{'anthropic/claude-sonnet-5.6','anthropic/claude-fable-5.2','anthropic/claude-haiku-5.5','gpt-5.5','openai/gpt-oss-120b','perplexity/glm-5.3'}
BLOCKED={'pplx-agent/research':'暂不开放：Agent 搜索和工具次数无可靠费用上界。',
         'pplx-sonar/sonar':'暂不开放：Sonar 联网按次计价，不能沿用直连价表。'}


def relay_allowed(pair,quote_fp,now):
    # Hook only. No relay URL, identity or independently signed tariff in this release.
    try:
        from relaycheck import collector
        return collector.read_gate(pair,quote_fp,now) is True
    except Exception: return False


def fits(r,m,spec):
    return r['vendor']==spec[0] and (not r['models'] or m in r['models'] or wire_model(m,spec) in r['models'])


def key(r,m): return (r['vendor'],r['fp'],m)


def turn_key(msg):
    fields={'reasoning_details','reasoning_content','reasoning','signature','extra_content','thought_signature'}
    if not (fields.intersection(msg) or any(fields.intersection(c) for c in msg.get('tool_calls') or [])):
        return None
    return hashlib.sha256(json.dumps(msg,sort_keys=True).encode()).digest()


def recent_failure(hist,now):
    # Advisory only: it never changes verification, price, expiry or retry eligibility.
    return bool(hist and hist[-1][1] in ('failed','truncated') and 0<=now-hist[-1][0]<120)


class Channels:
    def __init__(self,db):
        self.db=db; self.credit=collections.Counter(); self.affinity=collections.OrderedDict()
        self.turns=collections.OrderedDict()
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS channel_history(v TEXT,fp TEXT,m TEXT,events TEXT,PRIMARY KEY(v,fp,m))')
        self.history={(v,f,m):json.loads(e) for v,f,m,e in db.execute('SELECT * FROM channel_history')}

    def save(self,r,m,event):
        k=key(r,m); events=(self.history.get(k,[])+[event])[-20:]
        with self.db as db: db.execute('INSERT OR REPLACE INTO channel_history VALUES(?,?,?,?)',(*k,json.dumps(events)))
        self.history[k]=events

    def state(self,r,m,spec,now):
        hist=self.history.get(key(r,m),[])
        latest=None if '@' in m and spec[0]!='bedrock' else r.get('verified',{}).get(wire_model(m.split('@')[0],spec))
        if latest: hist=sorted([latest]+hist,key=lambda x:x[0])
        success=next((x[0] for x in reversed(hist) if x[1]=='ok'),0)
        state='verified' if success and 0<=now-success<TTL else ('expired' if success else 'pending')
        if not hist and spec[0]=='router' and m.split('@')[0] not in MAIN: state='first_use'
        if hist:
            last=hist[-1]
            if last[3]>now: state='cooldown'
            elif last[1]=='testing': state='testing' if now-last[0]<330 else 'failed'
            elif last[1] in ('tier','permission'): state=last[1]
            elif last[1]!='ok' and (not success or (len(hist)>=2 and all(x[1]=='failed' for x in hist[-2:]))): state='failed'
        return state,hist

    def health(self,s,now):
        """Read-only chat inventory. Count physical model routes, not aliases or native formats."""
        from daily import NATIVE_ONLY, PARALLEL
        counts=dict(healthy=0,standby=0,cooling=0,busy=0,untested=0,blocked=0)
        if not s.live():
            return None
        grouped=collections.defaultdict(list)
        for r in s.rows.values():
            grouped[r['vendor']].append((r,s.cool(r,now)))
        for m,sp in s.catalog.models.items():
            if m in NATIVE_ONLY or sp[0]=='Anthropic' or not grouped.get(sp[0]):
                continue
            valid=s.catalog.valid(m,now)
            for r,until in grouped[sp[0]]:
                if not fits(r,m,sp):
                    continue
                state,hist=self.state(r,m,sp,now)
                if not valid or r['expires']<=now:
                    label='blocked'
                elif until or state=='cooldown':
                    label='cooling'
                elif state in ('pending','testing','first_use'):
                    label='untested'
                elif state!='verified':
                    label='blocked'
                elif s.busy[r['fp']]>=PARALLEL[sp[0]]:
                    label='busy'
                else:
                    label='standby' if recent_failure(hist,now) else 'healthy'
                counts[label]+=1
        return counts

    def describe(self,r,m,spec,now):
        state,hist=self.state(r,m,spec,now)
        recent=[x for x in hist if x[1]!='testing' and 0<=now-x[0]<TTL][-20:]
        delays=[x[2] for x in recent if x[1]=='ok' and x[2] is not None]
        out=dict(state=state,entry_id=r['id'],vendor=r['vendor'],model=m,
                 success_rate=round(sum(x[1]=='ok' for x in recent)/len(recent),3) if recent else None,
                 latency_ms=round(sum(delays)/len(delays)) if delays else None)
        if state=='cooldown': out['resting_until']=hist[-1][3]
        return out

    def summary(self,s,rows=None,public=False):
        now=time.time(); result={}; grouped=collections.defaultdict(list)
        for r in (s.rows.values() if rows is None else rows): grouped[r['vendor']].append(r)
        for m,sp in s.catalog.models.items():
            entries=[]
            for r in grouped[sp[0]]:
                if not fits(r,m,sp): continue
                x=self.describe(r,m,sp,now)
                until=s.cool(r,now)
                if until: x.update(resting_until=int(until),state='cooldown')
                if r['expires']<=now or not s.catalog.valid(m,now): x['state']='expired'
                if public: x.pop('entry_id')
                import native
                x['native_states']={f:(x['state'] if x['state'] in ('cooldown','expired') and (until or r['expires']<=now or not s.catalog.valid(m,now)) else self.state(r,m+'@'+f,sp,now)[0]) for f in native.formats(sp)}
                x['observed']=any(any(e[1]!='testing' for e in self.state(r,n,sp,now)[1]) for n in [m,*(m+'@'+f for f in x['native_states'])])
                entries.append(x)
            if entries: result[m]=dict(capabilities(m,sp),channels=entries)
        for alias,group in SAME.items():
            if alias in result: result['official/'+alias]=result[alias]
            members=[result[m] for m in group if m in result]
            if members: result[alias]=dict(members[0],line='aggregate',channels=sum((x['channels'] for x in members),[]))
        for x in result.values():
            for item in x['channels']:
                item['line']=capabilities(item['model'],s.catalog.models[item['model']])['line']
            x['total']=len(x['channels']); x['verified']=sum(c['state']=='verified' for c in x['channels'])
            x['pending']=sum(c['state'] in ('pending','first_use','expired') for c in x['channels'])
        return result

    @staticmethod
    def compact(summary):
        # Count each key/model once, not once again under each alias or protocol.
        seen=set(); tested=set(); compact={}
        for name,item in summary.items():
            entries=[]
            for c in item['channels']:
                k=c['entry_id'],c['vendor'],c['model']; seen.add(k)
                if c['observed']:
                    tested.add(k); entries.append(c)
            if entries: compact[name]=dict(item,channels=entries)
        return compact,dict(total=len(seen),tested=len(tested),untested=len(seen-tested))

    def plan(self,s,b,app,conversation=''):
        name=b['model']; now=time.time(); auto=name in ('auto','auto-best')
        if name in BLOCKED: raise Refused(400,BLOCKED[name])
        turns=list(filter(None,map(turn_key,b['messages'])))
        signed=bool(turns)
        token=hashlib.sha256(json.dumps([app,conversation.strip()]).encode()).digest() if conversation and conversation.strip() else None
        prev=self.affinity.get(token)
        if prev and now-prev[1]>3600: prev=None
        if prev and any(self.turns.get((token,h))!=prev[0] for h in turns): prev=None
        old=prev[0] if prev else None
        explicit=name[9:] if name.startswith('official/') and name[9:] in SAME and name[9:] in SAME[name[9:]] else name
        names=list(s.catalog.models) if auto else SAME.get(name,[explicit])
        if not auto and not any(m in s.catalog.models for m in names): raise Refused(400,'未知模型，请查看 /v1/models。')
        if signed and (auto or len(names)>1) and not prev: raise Refused(400,'无法确认思考签名来源，请指定原厂商模型名。')
        options=[]; errors=[]; weights={}; best=0; tiers={}
        for m in names:
            sp=s.catalog.models.get(m)
            if not sp or sp[0]=='Anthropic' or (signed and old and m!=old): continue
            candidate=dict(b,model=m)
            if auto or len(names)>1:
                valid=[r for r in s.rows.values() if fits(r,m,sp) and r['expires']>now 
                       and self.state(r,m,sp,now)[0] in ('verified','cooldown')]
                if not valid: continue
            try: p=quote(candidate,s.catalog,now)
            except Refused as e: errors.append(e); continue
            if auto or len(names)>1:
                if p['bytes_upper']+p['cap']>sp[3]:
                    errors.append(Refused(400,'没有符合上下文长度的已实测模型。')); continue
                from daily import PARALLEL
                # Don't drop fallback routes: the final picker still checks the actual wallet.
                candidates=[]
                for r in valid:
                    state,hist=self.state(r,m,sp,now)
                    if state=='cooldown' or s.cool(r,now) or s.busy[r['fp']]>=PARALLEL[sp[0]]:
                        continue
                    candidates.append((1 if recent_failure(hist,now) else 2,r))
                tier=tiers[m]=max((level for level,_ in candidates),default=0)
                metrics=[self.describe(r,m,sp,now) for r in ([r for level,r in candidates if level==tier] or valid)]
                quality=sum((.25+(x['success_rate'] or 0))/(1+min(10,(x['latency_ms'] or 500)/1000)) for x in metrics)/len(metrics)
                # Preference only, never used for settlement. Don't convert ledger currencies.
                weights[m]=max(.03,quality/(1+(p['upper']/10000)**.5))
            p.update(sticky=token,previous=old,first=not auto and len(names)==1,requested=name)
            options.append((candidate,p))
        if not options:
            if errors: raise errors[0]
            if signed: raise Refused(400,'原思考渠道不可用，不跨厂商重放签名。')
            raise Refused(503,'没有符合能力且已实测的渠道，请检查余额、冷却或补测。')
        if weights:
            ranks={m:(2 if m in TOP-{'deepseek-flash','perplexity/deepseek-v4.1-flash-1214'} else 1 if m in MAIN else 0) if name=='auto-best' else 0 for m in weights}
            best=max((tiers[m],ranks[m]) for m in weights)
            active=[m for m in weights if (tiers[m],ranks[m])==best]
            for m in active: self.credit[name,m]+=weights[m]
            options.sort(key=lambda x:(tiers[x[1]['model']],x[1]['model']==old,ranks[x[1]['model']],self.credit[name,x[1]['model']]),reverse=True)
            if not prev: self.credit[name,options[0][1]['model']]-=sum(weights[m] for m in active)
        return options

    def remember(self,p):
        if not p.get('sticky'): return
        if p.get('turn'):
            key=(p['sticky'],p['turn'])
            self.turns[key]=p['model'] if self.turns.get(key,p['model'])==p['model'] else None
            self.turns.move_to_end(key)
            if len(self.turns)>2048: self.turns.popitem(last=False)
        self.affinity[p['sticky']]=(p['model'],time.time()); self.affinity.move_to_end(p['sticky'])
        if len(self.affinity)>2048: self.affinity.popitem(last=False)
