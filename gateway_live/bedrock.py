"""Owner opt-in, fixed AWS endpoints, US profiles and regional on-demand SKUs. No discovery or provisioning."""
import contextlib, datetime, hashlib, hmac, json, re, secrets, time, urllib.parse
import gateway_api as gw
from gate import digest

REGION='us-east-1'
import awswire
NAME=next(iter(awswire.PROFILES))
EVIDENCE=int(datetime.datetime.fromisoformat('2026-12-23T00:00:00+08:00').timestamp())
HOST='bedrock-runtime.us-east-1.amazonaws.com'
CONTROL='bedrock.us-east-1.amazonaws.com'
LIMIT=2_000_000


def headers(row,host,path,data,stamp):
    method='POST' if data else 'GET'
    scope=stamp[:8]+'/'+REGION+'/bedrock/aws4_request'
    sha=lambda b:hashlib.sha256(b).hexdigest()
    hashed=sha(data)
    signed='host;x-amz-content-sha256;x-amz-date'
    canonical='\n'.join([method,urllib.parse.quote(path,safe='/~'),'',
        f'host:{host}\nx-amz-content-sha256:{hashed}\nx-amz-date:{stamp}\n',signed,hashed])
    text='\n'.join(['AWS4-HMAC-SHA256',stamp,scope,sha(canonical.encode())])
    key=('AWS4'+row['key']).encode()
    for label in scope.split('/'): key=hmac.digest(key,label.encode(),'sha256')
    sig=hmac.digest(key,text.encode(),'sha256').hex()
    auth=f"AWS4-HMAC-SHA256 Credential={row['access']}/{scope}, SignedHeaders={signed}, Signature={sig}"
    return {'Host':host,'Content-Type':'application/json','X-Amz-Date':stamp,'X-Amz-Content-Sha256':hashed,'Authorization':auth}


def stamp(): return time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())


def send(c,outbound,r,p=None,*,before_post):
    stream=outbound.get('stream',False)
    data=json.dumps(awswire.payload(outbound,p),ensure_ascii=False,allow_nan=False).encode()
    path='/model/'+awswire.PROFILES[p['model']]+('/invoke-with-response-stream' if stream else '/invoke')
    h=headers(r,HOST,path,data,stamp())
    h['Accept']='application/vnd.amazon.eventstream' if stream else 'application/json'
    before_post()
    c.request('POST',path,data,h)
    u=c.getresponse()
    return (awswire.Response(u,p,stream) if u.status==200 else u), [r['access'],h['Authorization'].split('Signature=')[1]]


def available(api,r):
    from vault_upstream import provider_https, proxy_dns_guard
    import socket
    name=r['models'][0]
    model=awswire.PROFILES[name].removeprefix('us.')
    path='/foundation-model-availability/'+model
    try:
        proxy_dns_guard(CONTROL,socket.getaddrinfo)
        with contextlib.closing(provider_https(CONTROL,api.proxy(),time.monotonic()+8)) as c:
            c.connect(); c.sock.settimeout(6)
            c.request('GET',path,None,headers(r,CONTROL,path,b'',stamp()))
            u=c.getresponse()
            if u.status==403: return '读取被拒，请核对 bedrock:GetFoundationModelAvailability 和区域策略。'
            if u.status!=200: return 'AWS 未确认模型权限，请检查账号和区域。'
            j=json.loads(u.read(32768))
            if (j.get('modelId')==model and j.get('authorizationStatus')=='AUTHORIZED' and
                j.get('agreementAvailability',{}).get('status')=='AVAILABLE' and
                j.get('entitlementAvailability')==j.get('regionAvailability')=='AVAILABLE'): return ''
    except Exception: return '无法核对 Bedrock 服务权限。'
    return '模型授权、协议或区域未就绪，不自动开通。'


def pair(state,ident,now):
    r=state.get('secrets',{}).get(ident) or {}
    if (r.get('url') or r.get('kind')!='cloud' or r.get('service')!='aws' or r.get('id')!=ident or
        any(r.get(k) for k in ('paused','revoked','disabled','quota_blocked')) or
        not re.fullmatch(r'AKIA[A-Z0-9]{16}',r.get('username','')) or
        not re.fullmatch(r'[a-zA-Z0-9+/]{40}',r.get('secret',''))): return None
    until=now+86400
    if r.get('expires_at'):
        try:
            dt=datetime.datetime.fromisoformat(r['expires_at'].replace('Z','+00:00'))
            if dt.tzinfo is None or dt.timestamp()<=now: return None
            until=min(until,dt.timestamp())
        except (ValueError,TypeError,AttributeError): return None
    fp=digest('aws:'+r['username']+':'+r['secret'])
    return dict(id=ident,fp=fp,key=r['secret'],access=r['username'],binding=fp,account=fp,
                expires=until,money=None,vendor='bedrock',models=(NAME,),verified={},unknown=False,
                source_quota=None,source_probe=None)


def choices():
    return list(awswire.PROFILES)


def grant(state,now):
    g=state.get('gateway_control',{}).get('bedrock') or {}
    if not isinstance(g,dict) or type(g.get('at'))!=int or not 0<=now-g['at']<86400: return None
    r=pair(state,g.get('id'),now)
    if not r or r['fp']!=g.get('fp'): return None
    if g.get('model') not in choices(): return None
    r['models']=(g.get('model'),)
    if g.get('accept_dec23') is True:
        r['verified'][awswire.PROFILES[r['models'][0]]]=(EVIDENCE,'ok',None,0)
    r.update(expires=min(r['expires'],g['at']+86400),proof=str(g['at']))
    return r


def remaining(db,d):
    return LIMIT-db.execute("SELECT coalesce(sum(amount),0) FROM cost WHERE day=? AND vendor='bedrock'",(d,)).fetchone()[0]


def status(state,db,d):
    now=time.time(); current=grant(state,now)
    return dict(region=REGION,model=current['models'][0] if current else NAME,models=choices(),daily_limit=LIMIT,used=LIMIT-remaining(db,d),
        authorized_until=current['expires'] if current else None,
        choices=[dict(id=i,confirmation=gw.mac(['bedrock',i,r['fp']]),selected=bool(current and current['id']==i))
                 for i in state.get('secrets',{}) if (r:=pair(state,i,now))])


def control(s,api,fd,vid,state,b,generation):
    if not isinstance(b,dict) or b.get('version')!=gw.form(state,generation): gw.deny(409,'请刷新后再选。')
    if type(b.get('enabled'))!=bool: gw.deny(400,'请指定开关。')
    r=None
    if b['enabled']:
        if getattr(api,'local_only',False) is True: gw.deny(403,'离线模式不能核对 AWS。')
        if b.get('model',NAME) not in choices() or type(b.get('accept_dec23',False))!=bool or set(b)-{'model','accept_dec23'}!={'version','enabled','id','confirmation'} or type(b['id'])!=str: gw.deny(400,'请选择 AWS 账号。')
        r=pair(state,b['id'],time.time())
        if not r or b['confirmation']!=gw.mac(['bedrock',b['id'],r['fp']]): gw.deny(409,'凭据已变更，请重新选择。')
    elif set(b)!={'version','enabled'}: gw.deny(400,'请检查撤销参数。')
    if not s.stop(): gw.deny(503,'无法确认全停。')
    ctrl=state.setdefault('gateway_control',{}); ctrl.update(enabled=False,nonce=secrets.token_hex(16))
    old=ctrl.pop('bedrock',None)
    if r: r['models']=(b.get('model',NAME),)
    error=available(api,r) if r else ''
    if r and not error:
        ctrl['bedrock']=dict(id=r['id'],fp=r['fp'],model=r['models'][0],at=int(time.time()),accept_dec23=b.get('accept_dec23',False))
    api.store.save(fd,vid,state)
    if error:
        gw.receipt(api,'放进',[r],403); gw.deny(403,error)
    gw.receipt(api,'放进' if r else '撤下',[r or old] if r or old else [])
    return dict(ok=True,enabled=False,version=gw.form(state,s.generation()))
