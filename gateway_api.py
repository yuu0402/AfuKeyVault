"""Owner web control, encrypted consents and a lab-only, short-lived grant channel."""
import hashlib
import hmac
import http.client
import json
import math
import re
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from vault_data import PublicFields, strict_json

FORM_KEY = secrets.token_bytes(32)
ORIGINS = dict(manual='自己存的', ai='AI 收件', obsidian='Obsidian 导入', import_='批量导入', unknown='来源待确认')
APP = re.compile('[a-z][a-z0-9_-]{0,31}')
TZ = ZoneInfo('Asia/Shanghai')


def deny(status, message, *, rejected=None):
    from vault import HttpError
    error = HttpError(status)
    if rejected: error.gateway_rejected = rejected
    error.detail = message
    raise error


def mac(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return hmac.digest(FORM_KEY, raw, 'sha256').hex()


def entries(state):
    return {**state.get('secrets', {}), **state['items']}


def origin(r):
    src = r.get('gateway_origin')
    if src:
        return src if src in ORIGINS else 'import_' if src == 'import' else 'unknown'
    tags = [s.lower() for s in [r.get('source', ''), *r.get('tags', [])] if isinstance(s, str)]
    if any('obsidian' in s or '黑曜石' in s for s in tags):
        return 'obsidian'
    if 'ai 收件' in tags:
        return 'ai'
    return 'unknown'  # historical v5 rows include imports; do not guess ownership


def material(r):
    return [r.get(k) for k in ('kind', 'key', 'secret', 'provider', 'service', 'base_url', 'url',
                                    'balance_token', 'balance_user', 'username', 'account')] + [r.get('key_type','auto')]


def binding(r):
    return mac(material(r))  # ephemeral form guard, never a durable consent


def account(r):
    q = r.get('quota_v5')
    actual=q.get('account') if isinstance(q,dict) else None
    return r.get('gateway_account') if actual is None else actual


def consent(r, *, unresolved=False):
    # Persist only inside the sealed vault. Never rely on a suffix or a mutable row id.
    data = ['gateway-v1', r.get('id'), material(r), None if unresolved else account(r)]
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def flags(r):
    if not (r.get('owned') or r.get('gateway') or r.get('gateway_binding')):
        return False, False, bool(r.get('gateway_changed'))
    if r.get('owned') is not True or r.get('gateway_binding') != consent(r):
        return False, False, True
    return True, r.get('gateway') is True, False


def public_flags(r):
    mine, give, stale = flags(r)
    return dict(owned=mine, gateway=give, gateway_reason='这把换过，要重新勾' if stale else '')


def capture(state):
    return {i:(binding(r), r.get('owned') is True, r.get('gateway') is True, origin(r),
               r.get('gateway_version', 0), account(r), flags(r)[2]) for i,r in entries(state).items()}


def micros(value):
    if type(value) in (int, float) and math.isfinite(value) and abs(value) < 10**9:
        return int(Decimal(str(value)) * 1000000)


def evaluate(r, now, precheck=False):
    """Display a balance even for rejected rows; require independent evidence of a paid tier."""
    import report
    import v5_state as vs
    from quota.integration import quota_view
    if r.get('kind') == 'account':
        return None, '订阅账号不能放进网关。'
    if not vs.keyed(r) or r.get('directory_entry'):
        return None, '这里只能放能调用模型的 API 钥匙。'
    q = vs.metrics(r)
    unit = q.get('unit')
    amount = micros(q.get('remaining')) if (unit in ('USD','CNY') and q.get('state') == 'available'
                                             and not q.get('stale') and not q.get('unlimited')) else None
    balance = None if amount is None else dict(unit=unit, micro=amount)
    signals = [r.get(k) or {} for k in ('alive','usable','last_try','probe_v5','health','check','authorization')]
    causes = {s.get('cause') for s in signals if s.get('ok') is not True}
    if r.get('paused') or r.get('disabled') or r.get('revoked') or causes & {
            'key_invalid','revoked','group_revoked','rejected','paused','paused_resume'}:
        return balance, '这把钥匙已失效或停用。'
    if 'arrears' in causes:
        return balance, '账号欠费了，请先充值再检查。'
    for t in (r.get('expires_at'), q.get('expires_at')):
        if t:
            dt = report.when(t)
            if not dt or not dt.tzinfo or dt.timestamp() <= now:
                return balance, '钥匙已过期或到期时间不清楚。'
    if r.get('subscription') or q.get('kind') in ('subscription','plan') or '/coding/' in r['base_url']:
        return balance, '订阅套餐不能放进网关。'
    if not vs.watching(r) or vs.relay(r) or not vs.official(vs.site(r)):
        return balance, '只接受开启检查、能核实余额的官方钥匙。'
    view = quota_view(r,now)
    tier = view['account_type']['kind']
    if tier == 'free' or 'free_only' in causes or view.get('is_free_tier') is True:
        return balance, '免费账号不能放进网关。'
    if precheck: return balance, ''
    if amount is None:
        return None, '余额没查到，请先刷新。'
    if amount <= 0 or q.get('platform_available') is False:
        return balance, '没有可用余额，请先核对欠费和额度。'
    checked = report.when(q.get('checked_at'))
    if not checked or not checked.tzinfo or not 0 <= now-checked.timestamp() < 300:
        return balance, '余额超过五分钟没确认，请先刷新。'
    if checked.timestamp() <= r.get('gateway_rotated_at', 0):
        return balance, '钥匙已更换，请重新检查余额和账户。'
    if view.get('unconfirmed') or view.get('estimated'):
        return balance, '余额还没确认，请先刷新。'
    # Do not infer paid access from a free allowance, a key cap, tags or a manually imported bill.
    vendor=vs.official(vs.site(r))
    if vendor in ('deepseek','moonshot') and q.get('vendor')==vendor:
        label='充值余额' if vendor=='deepseek' else '现金余额'
        cash = [micros(d.get('remaining')) for d in q.get('details', []) if d.get('name') == label and d.get('unit') == unit]
        if len(cash) != 1 or not cash[0] or cash[0] < 0 or (vendor=='deepseek' and q.get('platform_available') is not True):
            return balance, '还没查到能用的充值余额，赠金不算。'
        balance['micro'] = min(amount, cash[0])
    elif tier != 'paid' or view.get('access_state') not in ('paid_funded','paid_limited'):
        return balance, '还不能确定是付费账号。'
    else:
        spend = view.get('spendable') or {}
        if spend.get('unit') != unit or (micros(spend.get('value')) or 0) <= 0:
            return balance, '这把钥匙的额度已用完或没查清。'
        balance['micro'] = min(amount, micros(spend['value']))
    if (r.get('health') or {}).get('state') == 'error' or report.verdict(
            dict(r, quota=q, quota_view=view),datetime.fromtimestamp(now,TZ))['state'] != 'good':
        return balance, '最近检查没通过，请重新检查。'
    if vendor in ('deepseek','moonshot') and q.get('vendor')==vendor and account(r) is None:
        return balance,''
    if not isinstance(q.get('account'),str) or not re.fullmatch('[0-9a-f]{12,32}',q['account']):
        return balance, '厂商没能确认付费账户，暂不能放进网关。'
    return balance, ''


def eligibility(r, now):
    try:
        return evaluate(r,now)
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError, OSError):
        return None, '核对资料失败，请重新检查。'


def before_save(store, state, before, owner_changes):
    """All writers, including non-web refresh, imports, deletes and credential rotation."""
    rows = entries(state)
    block = any(v[2] and i not in rows for i,v in before.items())
    for i,r in rows.items():
        old,owned,shared,src,version,acct,stale = before.get(i,(None,False,False,origin(r),0,None,False))
        rotated = old is not None and binding(r) != old
        changed = rotated or (acct is not None and acct != account(r))
        allow = i in owner_changes and old is not None
        if allow and changed and (rotated or acct is not None or owned or shared):
            deny(409, '钥匙情况已变化，请刷新后重选。')
        mine = (allow or (owned and not changed and not stale)) and r.get('owned') is True
        give = mine and (allow or shared) and r.get('gateway') is True
        if give and allow and eligibility(r,time.time())[1]:
            deny(409, '钥匙情况已变化，请刷新后重选。')
        if (owned, shared) != (mine, give) or (allow and stale and mine):
            version += 1
        if version:
            r['gateway_version'] = version
        else:
            r.pop('gateway_version',None)
        if 'gateway_origin' in r:
            r['gateway_origin'] = src
        if rotated and (owned or shared or version):
            r['gateway_rotated_at'] = time.time()
        bound=account(r)
        for key in ('owned','gateway','gateway_binding','gateway_changed','gateway_account'):
            r.pop(key,None)
        if mine:
            if bound is not None: r['gateway_account']=bound
            r.update(owned=True,gateway_binding=consent(r))
            if give:
                r['gateway'] = True
        elif not allow and (stale or (changed and (owned or shared))):
            r['gateway_changed'] = True
        block |= shared and (r.get('paused') or r.get('disabled') or r.get('revoked') or not give) or give and not shared and state.get('gateway_control',{}).get('enabled') is True
    session=getattr(store,'gateway_session',None)
    if hasattr(session,'withdraw'): session.withdraw(state)
    if block:
        control = state.setdefault('gateway_control', {})
        control.update(enabled=False, failure='revoked', nonce=secrets.token_hex(16))
        if not push_stop(store):
            control['failure'] = 'stop_unconfirmed'


def candidates(state,now,local_only=False):
    import report
    privacy = PublicFields(state['items'].values(), ({'key':s.get('secret')} for s in state.get('secrets',{}).values()))
    groups = {}
    for i,r in entries(state).items():
        bal,reason = eligibility(r,now)
        fields = public_flags(r)
        key = r.get('key') or ''
        vendor = privacy.clean(report.vendor(r),'已隐藏厂商')
        # No labels, notes, addresses with paths, credentials, account identifiers or verifier digests.
        groups.setdefault(vendor,[]).append(dict(id=i,source=ORIGINS[origin(r)],kind=r['kind'],
            tail=privacy.clean(key[-4:]) if len(key)>=16 else '',balance=bal,**fields,
            eligible=not reason,can_refresh=not local_only and can_refresh(r,now),reason='。'.join(filter(None,(fields['gateway_reason'],reason)))))
    return [dict(vendor=k,items=groups[k]) for k in sorted(groups)]


def validate_batch(rows, changes):
    if not isinstance(changes,list) or not 1 <= len(changes) <= 512:
        deny(400,'请选择要修改的钥匙。')
    seen = set()
    for c in changes:
        if (not isinstance(c,dict) or set(c) != {'id','owned','gateway'} or not isinstance(c['id'],str)
                or type(c['owned']) is not bool or type(c['gateway']) is not bool or c['id'] in seen):
            deny(400,'每条只能选一次，两个选项都要填。')
        i = c['id']
        if i not in rows:
            deny(409,'条目已变，请刷新后重选。')
        if c['gateway']:
            if not c['owned']:
                deny(409,'请先勾选「是我的账号」。')
        seen.add(i)


BATCH_SECONDS = 12  # keep three seconds for local authentication and commit
BALANCE_SLOTS = threading.BoundedSemaphore(4)
BALANCE_PATHS = {'router':('router','credits'),'deepseek':('deepseek',),'moonshot':('moon',)}


def can_refresh(r,now):
    import report
    import v5_state as vs
    try:
        if flags(r)[1] or vs.official(vs.site(r)) not in BALANCE_PATHS or not vs.testable(r):
            return False
        if max(r.get('cooldown_until',0),r.get('retry_at',0))>now:
            return False
        q=vs.metrics(r)
        checked=report.when(q.get('checked_at'))
        fresh=(checked and checked.tzinfo and 0<=now-checked.timestamp()<300 and
               checked.timestamp()>r.get('gateway_rotated_at',0) and not q.get('stale') and q.get('state')=='available')
        return not fresh and not evaluate(r,now,precheck=True)[1]
    except (KeyError,TypeError,ValueError,AttributeError,ArithmeticError,OSError):
        return False


def batch_quota(api,auth,row,deadline):
    from copy import deepcopy
    import v5_checks as checks
    import v5_state as vs
    from vault_upstream import RefreshGuard
    vendor=vs.official(vs.site(row))
    paths={checks.PATHS[x] for x in BALANCE_PATHS[vendor]}
    @contextmanager
    def authorize(metadata):
        # The production HTTPS transport calls this immediately before sending headers.
        with owner_operation(api,auth,'batch',None) as (_,__,state):
            vs.upgrade(state)
            if state['items'].get(row['id'])!=row or not all(
                    PublicFields(state['items'].values()).safe(x) for x in metadata):
                raise ValueError
            yield
    def send(r,path,payload,guard):
        if payload is not None or path not in paths or binding(r)!=binding(row): raise ValueError
        paths.remove(path)
        return api.send(r,path,None,guard)
    candidate=deepcopy(row)
    call=checks.Call(candidate,send,RefreshGuard(authorize,deadline-time.monotonic()))
    call.timeline=call.scheduled=True
    checks.check(candidate,call,['quota'],None,lambda _:False)
    call.guard.check()
    if not call.status or call.problem or call.limited or candidate['quota_v5']['state']!='available':
        raise ValueError
    return candidate


def preflight(api,auth,body):
    import v5_state as vs
    deadline=time.monotonic()+BATCH_SECONDS
    with owner_operation(api,auth,'batch',body) as (_,__,state):
        vs.upgrade(state)
        if not isinstance(body,dict) or set(body)!={'changes','version'}: deny(400,'请检查提交内容。')
        if body['version']!=form(state,epoch_of(getattr(api.store,'gateway_session',None))):
            deny(409,'清单已变化，请刷新后重选。')
        rows=entries(state)
        validate_batch(rows,body['changes'])
        pending={c['id']:rows[c['id']] for c in body['changes'] if c['gateway'] and can_refresh(rows[c['id']],time.time())}
    if not pending or getattr(api,'local_only',False): return {}
    answers={}; jobs=iter(pending.items()); lock=threading.Lock()
    def run():
        while time.monotonic()<deadline:
            with lock:
                job=next(jobs,None)
            if not job or not BALANCE_SLOTS.acquire(timeout=max(0,deadline-time.monotonic())): return
            i,r=job
            try:
                try: reply=(batch_quota(api,auth,r,deadline),'')
                except Exception: reply=(None,'没查到官方余额，请稍后再试。')
                with lock:
                    if time.monotonic()<deadline: answers[i]=reply
            finally: BALANCE_SLOTS.release()
    workers=[threading.Thread(target=run,daemon=True) for _ in range(min(4,len(pending)))]
    for t in workers: t.start()
    for t in workers: t.join(max(0,deadline-time.monotonic()))
    with lock:
        return {i:(r,*answers.get(i,(None,'查询余额超时，请稍后再试。'))) for i,r in pending.items()}


def epoch_of(session):
    if session is not None:
        try: return positive(session.request()['generation'])
        except Exception:
            session.stop()
            return 'unreachable'


def apply(rows,changes,checked,result):
    validate_batch(rows,changes)
    accepted=set(); rejected=[]
    for c in changes:
        i=c['id']; row=rows[i]
        if i in checked:
            old,candidate,reason=checked[i]
            if row!=old: deny(409,'条目已变，请刷新后重选。')
            if not reason and account(candidate)!=account(row) and (account(row) is not None or flags(row)[0]):
                reason='账户已变化，请重新核实。'
            if not reason: reason=eligibility(candidate,time.time())[1]
            if reason:
                rejected.append(dict(id=i,reason=reason)); continue
            row.update(candidate)
        elif c['gateway']:
            reason=eligibility(row,time.time())[1]
            if reason: deny(409,reason)
        row.update(owned=c['owned'],gateway=c['gateway'])
        accepted.add(i)
    if rejected:
        if not accepted:
            deny(409,'；'.join(dict.fromkeys(x['reason'] for x in rejected)),rejected=rejected)
        result.update(rejected=rejected,message='部分钥匙没有放进网关，请核对原因。')
    return accepted


FAILURES = {'boot':'刚启动，尚未开启','manual':'已手动全停','revoked':'钥匙已撤回','expired':'授权已过期',
            'daily_limit':'已到今天的上限','cooldown':'厂商限流，稍后再试','control_fault':'总闸无法确认授权',
            'stop_unconfirmed':'全停未收到确认，请核对总闸。','unreachable':'联系不上总闸，已停止续期。',
            'stream_cut':'流式响应中断','transport_or_meter':'传输或计价异常','upstream_429':'厂商限流，稍后再试',
            'upstream_402':'厂商提示欠费','unpriced_or_route':'模型未定价或未开放','floor':'余额要留保底','upstream':'上游暂不可用','':'',None:''}


def form(state,generation=None):
    rows = entries(state)
    return mac([generation,state.get('gateway_control',{}),capture(state),
                {i:[r.get(k) for k in ('updated_at','watch','paused','expires_at','quota_v5','health','alive',
                                        'usable','last_try','probe_v5','disabled','revoked')] for i,r in rows.items()}])


def positive(x):
    if type(x) is not int or not 0 < x < 10**15:
        raise ValueError('invalid amount')
    return x


def count(x):
    return positive(x+1)-1 if type(x) is int else positive(None)


def limits(policy):
    out = {'USD':dict(tool_limit=2000000,total_limit=5000000)}
    for vendor,p in policy.items():
        if p['currency'] == 'CNY':
            out['CNY:'+vendor] = dict(tool_limit=positive(p['cny_tool']),total_limit=positive(p['cny_total']))
    return out


def public_addresses(session, listener):
    """Project only confirmed loopback POST routes; never pass through arbitrary URL text."""
    if not isinstance(listener,dict) or listener.get('host') != '127.0.0.1':
        return []
    port, routes = listener.get('port'),listener.get('routes')
    if type(port) is not int or not 1 <= port <= 65535 or port == session.port or not isinstance(routes,dict):
        return []
    out = []
    for vendor in sorted(session.policy):
        paths = routes.get(vendor)
        if not isinstance(paths,list) or not re.fullmatch('[a-zA-Z0-9_-]{1,48}',vendor):
            continue
        for path,protocol in (('/v1/chat/completions','openai'),('/v1/messages','anthropic')):
            if path in paths:
                out.append(dict(vendor=vendor,protocol=protocol,url=f"http://{listener['host']}:{port}/{vendor}{path}"))
    return out



PRICE_CHECKED='2026-12-25'
PRICE_UNTIL=(datetime.fromisoformat(PRICE_CHECKED).replace(tzinfo=TZ)+timedelta(days=31)).timestamp()


def pricing(day):
    from datetime import date
    checked=PRICE_CHECKED
    age=(date.fromisoformat(day)-date.fromisoformat(checked)).days
    return dict(vendor='deepseek',currency='CNY',checked=checked,stale=not 0<=age<=30,
                warning='' if 0<=age<=30 else 'DeepSeek 价格待复核，暂不开放。',
                source='https://api-docs.deepseek.com/zh-cn/quick_start/pricing/',
                unit='micro_per_million',columns=['cache_hit','cache_miss','output'],
                models={'deepseek-flash':dict(version='V4.1-Flash-1214',peak=[40000,2000000,8000000],offpeak=[20000,1000000,4000000]),
                        'deepseek-v4-pro':dict(version='V4-Pro-0813',peak=[300000,9000000,27000000],offpeak=[150000,4500000,13500000])})


def short_prices(day):
    table=pricing(day)
    if table['stale']: return {}
    # Time-of-day discounts are not long-context tiers. Never synthesize those tiers.
    return {name:{'context':4096,'in':rate['peak'][1],'out':rate['peak'][2]} for name,rate in table['models'].items()}


def receipt(api,method,rows,status=200):
    api.journal.save(dict(version=3,at=datetime.now().astimezone().isoformat(),agent='聚合网关',
        method=method,device='本机总闸',device_id='gateway',command='',
        entries=[dict(id=r['id'],label='网关授权',tail='') for r in rows],
        status=status,reason='' if status==200 else '失败',result='已执行' if status==200 else '失败'))


def public_status(state, session):
    import v5_state as vs
    ctrl = state.get('gateway_control',{})
    tools = ctrl.get('tools',{})
    day = datetime.now(TZ).date().isoformat()
    vendors = {vs.official(vs.site(r)) for r in state['items'].values() if vs.keyed(r)} - {None}
    result = dict(installed=session is not None, addresses=[], enabled=False, state='not_installed', message='还没启用',
                  day=day, pricing=pricing(day), last_failure=FAILURES.get(ctrl.get('failure'),''),pending=None,today=None,
                  tools=[dict(app=k,active=bool(v),spend=None) for k,v in sorted(tools.items())],
                  limits=session.limits if hasattr(session,'catalog') else limits(session.policy if session else {}),vendors={v:dict(active=0) for v in sorted(vendors)})
    if session is None:
        return result
    try:
        status = session.request()
        mode = status['state']
        if mode not in ('closed','ready','stopped','fault') or status['day'] != day:
            raise ValueError
        enabled = mode == 'ready' and ctrl.get('enabled') is True and session.running.is_set()
        if not enabled and (session.running.is_set() or mode == 'ready'):
            session.stop()
        pools = result['limits']
        for pool,limit in status['limits'].items():
            if limit != pools[pool]:
                raise ValueError
        rows = []
        for x in status['today']:
            if x['app'] not in tools or x['vendor'] not in session.policy or x['pool'] not in pools:
                raise ValueError
            rows.append(dict(app=x['app'],pool=x['pool'],vendor=x['vendor'],held=count(x['held']),
                             actual=count(x['actual']),estimated=count(x['estimated'])))
        counts = {v:dict(active=count(status['vendors'][v]['active']) if enabled else 0) for v in session.policy}
        result.update(state='ready' if enabled else 'fault' if mode == 'fault' else 'stopped',
                      message='已开启' if enabled else '总闸故障' if mode=='fault' else '已关闭',enabled=enabled,
                      pending=count(status['pending']),today=rows,
                      last_failure=result['last_failure'] or FAILURES.get(status['last_failure'],'总闸拒绝了请求'))
        result['vendors'].update(counts)
        for tool in result['tools']:
            tool['spend'] = []
            for pool,limit in pools.items():
                sums = {k:sum(x[k] for x in rows if x['app']==tool['app'] and x['pool']==pool)
                        for k in ('held','actual','estimated')}
                tool['spend'].append(dict(pool=pool,**limit,**sums))
        if mode != 'fault':
            result['addresses'] = public_addresses(session,status.get('model_listener'))
    except Exception:
        session.stop()
        result.update(state='fault',message='总闸故障',last_failure=FAILURES['unreachable'])
    return result


def owner_session(devices, ident, owners):
    # Unlinked legacy sessions must explicitly sign in again.
    seen = set()
    while ident not in seen:
        device = devices.get(ident,{})
        grant = owners.get(ident)
        if not grant or grant[0] != device.get('sha256') or device.get('until',float('inf')) <= time.time():
            return False
        seen.add(ident)
        ident = grant[1]
        if ident == '': return True
        if not isinstance(ident,str): return False
    return False


@contextmanager
def owner_operation(api, auth, action, body):
    """Audit failed control operations only after verifying the owner session."""
    from vault import require_device
    store = api.store
    with store.locked() as fd:
        vid,state = store.load(fd)
        if not owner_session(state['devices'],require_device(state,auth),getattr(store,'gateway_owners',{})):
            deny(403,'请从老板的网页重新登录。')
        method = None
        if isinstance(body,dict):
            if action=='switch' and body.get('enabled') is True: method='开'
            if action=='tools/create': method='发放钥匙'
        try:
            yield fd,vid,state
        except Exception as exc:
            if method:
                try: receipt(api,method,[],status=getattr(exc,'status',503))
                except Exception: deny(503,'取用记录无法保存，请检查存储。')
            raise


def handle(api, auth, action, body=None):
    """Only web.Handler routes here, after the normal origin and session checks."""
    import v5_state as vs
    store = api.store
    checked = preflight(api,auth,body) if action=='batch' and body is not None and not hasattr(getattr(store,'gateway_session',None),'control') else {}
    with owner_operation(api,auth,action,body) as (fd,vid,state):
        vs.upgrade(state)
        session = getattr(store,'gateway_session',None)
        def epoch(): return epoch_of(session)
        generation = None if action=='stop' else epoch()
        if hasattr(session,'control'):
            result=session.control(api,fd,vid,state,action,body,generation)
            if result is not None:
                if action == 'status' and body is None:
                    import tg_status
                    result['telegram'] = tg_status.state(api)
                    result['ledger_week'] = tg_status.week(session, tg_status.local_time().date())
                return result
        if body is None:
            if action == 'candidates':
                return dict(version=form(state,generation),groups=candidates(state,time.time(),getattr(api,'local_only',False)))
            if action == 'status':
                import tg_status
                status = public_status(state,session)
                status["telegram"] = tg_status.state(api)
                return dict(version=form(state,epoch()),**status)
            deny(404,'没有这个页面。')
        fields = {'batch':{'changes','version'}, 'tools/create':{'app','version'},
                  'tools/revoke':{'app','version'}, 'switch':{'enabled','version'}, 'stop':set()}
        if action not in fields or not isinstance(body,dict) or set(body) != fields[action]:
            deny(400,'请检查提交内容。')
        if action != 'stop' and body['version'] != form(state,generation):
            deny(409,'清单已变化，请刷新后重选。')
        ctrl = state.setdefault('gateway_control',{})
        tools = ctrl.setdefault('tools',{})
        changes, result = set(), dict(ok=True)
        opening = False
        halt = action == 'stop'
        if action == 'batch':
            prior={i:flags(r)[1] for i,r in entries(state).items()}
            changes = apply(entries(state),body['changes'],checked,result)
        elif action == 'switch':
            if type(body['enabled']) is not bool:
                deny(400,'请指定开关状态。')
            opening = body['enabled']
            halt = not opening
            if opening and (not session or getattr(api,'local_only',False)):
                deny(409,'还没启用')
        elif action.startswith('tools/'):
            app = body['app']
            if not isinstance(app,str) or not APP.fullmatch(app):
                deny(400,'工具代号请用小写字母开头，最多 32 位。')
            if action == 'tools/create':
                if tools.get(app) or (app not in tools and len(tools) >= 64):
                    deny(409,'工具已有钥匙或工具太多，请先核对。')
                token = 'gw_' + secrets.token_urlsafe(32)
                halt = bool(ctrl.get('enabled'))
                tools[app] = hashlib.sha256(token.encode()).hexdigest()
                result.update(app=app,token=token)
            else:
                if not tools.get(app):
                    deny(409,'这把子钥匙已不存在。')
                tools[app] = None  # keep app identity and historical costs
                halt = True
        if halt:
            ctrl['enabled'] = False
            confirmed = push_stop(store)
            ctrl['failure'] = 'manual' if confirmed else 'stop_unconfirmed'
            result.update(stop_confirmed=confirmed if session else None)
        ctrl['nonce'] = secrets.token_hex(16)
        if opening:
            ctrl.update(enabled=True,failure='')
            try:
                store.save(fd,vid,state)
                if not ctrl['enabled']:
                    raise ValueError
                audit=session.sync(state, opening=generation,persist=lambda:store.save(fd,vid,state))
                if not ctrl['enabled'] or not session.running.is_set():
                    raise ValueError
                receipt(api,'开',audit)
            except Exception:
                confirmed = session.stop()
                ctrl.update(enabled=False, failure='control_fault' if confirmed else 'stop_unconfirmed', nonce=secrets.token_hex(16))
                try:
                    store.save(fd,vid,state)
                except Exception:
                    deny(503,'已请求停闸，但关停状态无法保存，请检查存储和总闸。')
                deny(503,'无法核准授权、余额或总闸状态，未开启。')
        else:
            if action=='batch':
                for val,label in ((True,'放进'),(False,'撤下')):
                    group=[r for i,r in entries(state).items() if i in changes and prior[i]!=val and r['gateway']==val]
                    if group: receipt(api,label,group)
            store.save(fd,vid,state,owner_changes=changes)
            if action=='tools/create':
                try:
                    receipt(api,'发放钥匙',[])
                except Exception:
                    tools[app]=None
                    store.save(fd,vid,state)
                    deny(503,'取用记录无法保存，未发放。')
            if halt: receipt(api,'停',[])
        return dict(result,version=form(state,epoch()),enabled=bool(ctrl.get('enabled') and session and session.running.is_set()))


def push_stop(store):
    """The private socket accepts a stop only, never grants or queries. No credentials on it."""
    session = getattr(store,'gateway_session',None)
    if session:
        return session.stop()
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
            s.settimeout(1)
            s.connect(str(store.path/'gw.stop'))
            s.sendall(b'S')
            return s.recv(1) == b'Y'
    except FileNotFoundError:
        return True  # no attached session
    except OSError:
        return False


class LabSession:
    """Injected by a trusted test parent only. Never configured by browser, MCP, env or stored state."""
    def __init__(self,api,port,token,policy,*,owner_token,wire=None):
        from copy import deepcopy
        if not 1024 <= positive(port) <= 65535 or not re.fullmatch('[a-zA-Z0-9_-]{40,96}',token):
            raise ValueError('bad session')
        if token==owner_token or not re.fullmatch('[a-zA-Z0-9_-]{40,96}',owner_token):
            raise ValueError('bad owner channel')
        self.wire=wire; self.cache={}
        self._owner=owner_token
        self.api,self.port,self._token,self.policy = api,port,token,deepcopy(policy)
        self.running,self.done = threading.Event(),threading.Event()
        self.lock = threading.RLock()
        self.path = api.store.path/'gw.stop'

    def request(self,event=None):
        c = http.client.HTTPConnection('127.0.0.1',self.port,timeout=.65)
        try:
            payload = json.dumps(event).encode() if event else None
            c.request('POST' if event else 'GET','/event' if event else '/status',payload,
                      {'Authorization':'Bearer '+(self._owner if event and event['op']=='open' else self._token),'Content-Type':'application/json'})
            res = c.getresponse()
            if res.status != 200:
                raise OSError('guard refused')
            raw = res.read(262145)
            if len(raw)>262144:
                raise ValueError
            return strict_json(raw)
        finally:
            c.close()

    def stop(self):
        with self.lock:
            self.running.clear()
            try:
                return self.request({'op':'stop'})['state'] == 'stopped'
            except Exception:
                return False

    refresh_interval=180

    def fresh(self,r,force=False):
        """Separate volatile balance lane, never invoking the manual scheduler or a model."""
        from copy import deepcopy
        import v5_state as vs
        import v5_checks as checks
        from vault_upstream import RefreshGuard
        vendor=vs.official(vs.site(r))
        paths=BALANCE_PATHS
        if (not flags(r)[1] or not vs.watching(r) or vs.relay(r) or r.get('disabled') or r.get('paused')
                or r.get('revoked') or r.get('subscription') or '/coding/' in r['base_url']
                or vendor not in paths or not re.fullmatch('lab-[a-f0-9]{48}',r['key'])):
            return None
        return self.refresh_balance(r,force,r['gateway_binding'],vendor)

    def refresh_balance(self,r,force,ident,vendor,cache=None):
        if cache is None: cache=self.cache
        from copy import deepcopy
        import v5_checks as checks
        from vault_upstream import RefreshGuard
        paths=BALANCE_PATHS
        now=time.monotonic()
        stamp=mac(r.get('quota_v5'))
        due,errors,q,last=cache.get(ident,(0,0,None,None))
        if force or now>=due or last!=stamp:
            allowed={checks.PATHS[x] for x in paths[vendor]}
            def only_balance(row,path,payload,guard):
                if payload is not None or path not in allowed or self.done.is_set(): raise ValueError
                return self.wire(row,path,None,guard)
            candidate=deepcopy(r)
            try:
                call=checks.Call(candidate,only_balance,RefreshGuard(getattr(self,'balance_authority',None),2))
                call.scheduled=call.timeline=True
                checks.check(candidate,call,['quota'],None,lambda _:True)
                q=candidate['quota_v5']
                if not call.status or call.problem or call.limited or q['state']!='available': raise ValueError
                errors=0
            except Exception:
                errors=min(6,errors+1); q=None
            delay=min(1800,self.refresh_interval*2**errors)
            cache[ident]=(now+delay,errors,q,stamp)
        if q is None: return None
        if account(r) and not q.get('account'): return None
        return dict(r,quota_v5=q)

    def sync(self,state,opening=None,persist=None):
        import v5_state as vs
        import report
        resume = opening is not None
        with self.lock:
            ctrl = state['gateway_control']
            if self.done.is_set() or not ctrl.get('enabled') or not (resume or self.running.is_set()):
                raise ValueError
            previous = self.request()
            if previous['state'] != ('stopped' if resume else 'ready') or (resume and previous['generation']!=opening):
                raise ValueError
            at = time.time()
            vendors = {k:dict(v,rows=[]) for k,v in self.policy.items()}
            if vendors.get('deepseek',{}).get('currency')=='CNY':
                vendors['deepseek']['price_until_ms']=int(PRICE_UNTIL*1000)
            tools = [dict(app=k,sha256=v) for k,v in ctrl['tools'].items() if v]
            audit=[]
            for i,r in state['items'].items():
                if r.get('gateway') is True and not flags(r)[1]: raise ValueError
                if not flags(r)[1]: continue
                if not re.fullmatch('lab-[a-f0-9]{48}',r['key']): raise ValueError
                v=vs.official(vs.site(r)); cfg=vendors[v]; ver=positive(r['gateway_version'])
                current=self.fresh(r,resume)
                if current and not flags(current)[1]:
                    # Persist identity changes through the same writer barrier. Never grant in this round.
                    r['quota_v5']=current['quota_v5']
                    if persist: persist()
                    raise ValueError
                acct=account(r); unknown=acct is None and v in ('deepseek','moonshot')
                if not unknown and (not isinstance(acct,str) or not re.fullmatch('[0-9a-f]{12,32}',acct)): raise ValueError
                item=dict(id=i,account='unknown' if unknown else acct,verified_account=acct,account_unknown=unknown,
                          version=ver,approved_version=ver,owner_action='manual',mine=True,publish=True,kind='paid_api',source='official')
                cfg['rows'].append(item)
                balance,why=eligibility(current,time.time()) if current else (None,'余额待核对')
                if why or balance['micro']<=cfg['floor']:
                    item.update(suspended=True,fingerprint=hashlib.sha256(r['key'].encode()).hexdigest()); continue
                if cfg['currency']!=balance['unit'] or not cfg.get('prices'): raise ValueError
                if v=='deepseek' and cfg['currency']=='CNY':
                    approved=short_prices(datetime.fromtimestamp(time.time(),TZ).date().isoformat())
                    if any(approved.get(name)!=p for name,p in cfg['prices'].items()): raise ValueError
                q=current['quota_v5']; expires=min([time.time()+300]+[report.when(t).timestamp() for t in (r.get('expires_at'),q.get('expires_at')) if t])
                item.update(state='usable',secret=r['key'],checked_ms=int(report.when(q['checked_at']).timestamp()*1000),
                            expires_ms=int(expires*1000),available_micro=balance['micro'])
                audit.append(r)
            if not tools or (resume and not audit): raise ValueError
            at=time.time()
            revision = count(previous['rev'])+1
            answer = self.request(dict(op='open' if resume else 'sync',generation=previous['generation'],at_ms=int(at*1000),rev=revision,tools=tools,vendors=vendors))
            if answer['state'] != 'ready' or answer['rev'] != revision or any(
                    answer['vendors'][k]['active'] != (0 if answer['vendors'][k].get('retry_at') else sum(not r.get('suspended') for r in x['rows'])) for k,x in vendors.items()):
                raise ValueError
            self.running.set()
            return audit

    def _listen(self):
        while not self.done.is_set():
            try:
                conn,_ = self.sock.accept()
                with conn:
                    conn.settimeout(.25)
                    if conn.recv(1) == b'S':
                        conn.sendall(b'Y' if self.stop() else b'N')
            except OSError:
                continue

    def _renew(self):
        from v5_state import upgrade
        while not self.done.wait(2):
            if self.running.is_set():
                try:
                    with self.api.store.locked() as fd:
                        if self.running.is_set():
                            vid,state = self.api.store.load(fd)
                            upgrade(state)
                            self.sync(state,persist=lambda:self.api.store.save(fd,vid,state))
                except Exception:
                    self.last="授权续期失败，已全停；请核对后手动重开。"
                    self.stop()

    def __enter__(self):
        store = self.api.store
        with store.locked():
            if getattr(store,'gateway_session',None) or not self.stop():
                raise OSError('guard not isolated')
            self.sock = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            try:
                self.sock.bind(str(self.path))
                self.sock.listen(4)
                self.sock.settimeout(.1)
            except Exception:
                self.sock.close()
                raise
            self.threads = [threading.Thread(target=fn,daemon=True) for fn in (self._listen,self._renew)]
            store.gateway_session = self
            for thread in self.threads:
                thread.start()
        return self

    def __exit__(self,*exc):
        self.done.set()
        self.stop()
        self.sock.close()
        for thread in self.threads:
            thread.join(2)
        with self.api.store.locked():
            self.api.store.gateway_session = None
            self.path.unlink(missing_ok=True)
