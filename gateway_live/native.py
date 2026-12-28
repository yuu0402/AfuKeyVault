"""Native JSON/SSE only. No chat translation, sticky inference, server tools or stored inputs."""
import json, re, time
from collections import deque
import daily, guard, meter
from daily import Refused
from gate import check, digest, parse

PATHS={'/v1/messages':('messages',False),'/v1/messages/count_tokens':('messages',True),
       '/v1/responses':('responses',False),'/v1/responses/input_tokens':('responses',True)}
VISION={'anthropic/claude-'+x for x in ('sonnet-5.6','opus-5.6','haiku-5.5','fable-5.2')}|{'openai/gpt-6.3-astra'}
COMMON=set('model tools tool_choice stream temperature top_p metadata service_tier'.split())
FIELDS={'messages':COMMON|set('messages system thinking output_config max_tokens stop_sequences top_k cache_control'.split()),
        'responses':COMMON|set('input instructions reasoning text include store max_output_tokens parallel_tool_calls prompt_cache_key truncation stream_options user safety_identifier client_metadata'.split())}

def vision(m,sp):
    return bool(sp[5] or m in ('pplx/anthropic/claude-opus-5-6','gpt-6.3-astra','pplx/openai/gpt-6.3-astra') or (sp[0]=='router' and len(sp)>15 and sp[15] and sp[10] in VISION))

def formats(sp):
    if sp[0]=='bedrock' and sp[5]: return ['messages']
    if len(sp)==8 and sp[7]=='messages': return ['messages']
    if sp[0]=='router': return [f for f in FIELDS if len(sp)>14 and '/api/v1/'+f in sp[14]]
    return {'OpenAI':['responses'],'Anthropic':['messages'],'Perplexity':['messages','responses'],'deepseek':['messages','responses']}.get(sp[0],[])


def tools(ts,msg):
    for t in ts:
        if not msg and t.get('type')=='namespace' and t.get('name') and all(u.get('type') in ('function','custom') for u in t['tools']): continue
        if t.get('type') not in ((None,'custom') if msg else ('function','custom')) or not t.get('name'):
            raise Refused(400,'仅允许本地执行的工具，不开放搜索等托管工具。')


def validate_content(xs,fmt):
    if isinstance(xs,str): return
    check(isinstance(xs,list))
    for x in xs:
        check(isinstance(x,dict)); kind=x.get('type','message')
        if kind=='message':
            check(x.get('role') in ('system','developer','user','assistant')); validate_content(x['content'],fmt)
        elif kind in ('tool_result','function_call_output','custom_tool_call_output'):
            validate_content(x.get('content',x.get('output','')),fmt)
        elif kind=='additional_tools' and fmt=='responses': tools(x['tools'],False)
        elif kind in ('image','input_image'):
            import base64
            if kind=='image':
                src=x['source']; check(fmt=='messages' and src['type']=='base64' and src['media_type'] in ('image/png','image/jpeg','image/webp','image/gif')); data=src['data']
            else:
                prefix,data=x['image_url'].split(',',1); check(fmt=='responses' and re.fullmatch('data:image/(png|jpeg|webp|gif);base64',prefix))
            check(data and base64.b64decode(data,validate=True))
        elif kind not in ('compaction','input_text','output_text','text','thinking','redacted_thinking','tool_use','reasoning','function_call','custom_tool_call','refusal'):
            raise Refused(400,'只允许文本、思考及客户端工具，不能引用文件或远程内容。')


def quote(b,cat,now,fmt,count=False,headers=None):
    m=b['model']; sp=cat.models.get(m)
    if not sp or fmt not in formats(sp) or not cat.valid(m,now): raise Refused(400,'请指定支持此原生格式且价表有效的渠道模型名。')
    v=sp[0]; msg=fmt=='messages'; headers=headers or {}
    paid=set('speed container inference_geo background modalities prompt n best_of file_ids built_in_tools web_search_options max_completion_tokens priority fallback_models'.split())
    if set(b)&((daily.EXTRAS-FIELDS[fmt])|paid) or b.get('service_tier') not in (None,'auto','default','standard_only') or b.get('store',False) is not False:
        raise Refused(400,'不支持托管历史、额外计费或加速参数；Responses 请用 store:false。')
    check(type(b.get('stream',False))==bool and not (count and b.get('stream')))
    if 'context_management' in b:
        cm=b['context_management']
        if not msg or set(cm)!={'edits'} or any(e.get('type') not in ('clear_thinking_20251015','clear_tool_uses_20250919') for e in cm['edits']): raise Refused(400,'暂不开放上游自动压缩等额外收费模式。')
    tools(b.get('tools',[]),msg)
    validate_content(b['messages' if msg else 'input'],fmt)
    if msg: validate_content(b.get('system',''),fmt)
    beta=headers.get('anthropic-beta','')
    if beta and (not msg or not re.fullmatch(r'[a-zA-Z0-9., -]{1,512}',beta) or re.search('fast|batch|search|files|sandbox|computer-use',beta,re.I)):
        raise Refused(400,'不支持该计费不确定的 beta 选项。')
    ver=headers.get('anthropic-version','2023-06-01'); check(ver=='2023-06-01')
    if v=='router':
        b['provider']=dict(allow_fallbacks=False,require_parameters=True,max_price=dict(prompt=sp[8]/1e6,completion=sp[9]/1e6,request=sp[7]/1e6))
        if sp[10] in daily.PIN: b['provider']['only']=[daily.PIN[sp[10]]]
    if not count and not msg and v=='OpenAI': b.setdefault('store',False)
    field='max_tokens' if msg else 'max_output_tokens'
    cap=0 if count else b.setdefault(field,min(4096,sp[4]))
    check(count or type(cap)==int and 0<cap<=sp[4]); check(not count or field not in b)
    if msg and v=='deepseek' and not count and (b.get('thinking') or {}).get('type')!='disabled': cap=sp[4]
    # Charge for tool wrappers and provider control tokens too. Clip only to the model's hard input bound.
    raw=json.dumps(b,ensure_ascii=True); n=min(sp[3],len(raw)+2048+128*(raw.count('{')+raw.count('[')))
    images=len(re.findall(r'"type"\s*:\s*"(?:input_image|image)"',raw))
    if images:
        if not vision(m,sp):
            raise Refused(400,'此模型未核实图片计费。')
        n=min(sp[3],n+32768*images)
    p=dict(spec=sp,model=m,history_model=m+'@'+fmt,native=fmt,count=count,cap=cap,context=n,effort='default',
           first=not count and v=='router',fee=sp[7] if v=='router' else 0,cache_ttl_unknown=True,beta=beta,version=ver)
    p.update(daily.rates(p,n,True)); p['upper']=1 if count else guard.price(p,n,cap)+p['fee']
    return p


def serve(h,rt,s,t,adapter):
    path=h.path.removesuffix('?beta=true') if h.path.startswith('/v1/messages') else h.path
    if path not in PATHS: raise Refused(404,'不支持该原生路径。')
    fmt,count=PATHS[path]; xs=h.headers.get_all('x-api-key',[])
    if xs and (fmt!='messages' or len(xs)!=1 or 'Authorization' in h.headers): raise Refused(401,'只能提供一把工具钥匙。')
    with s.lock:
        app=s.tools.get(digest(xs[0] if xs else h.bearer()))
        if not app: raise Refused(401,'请核对工具钥匙。')
        if not s.live(): raise Refused(503,'网关未开。')
        t.update(app=app,epoch=s.generation(),native=fmt); h.route=t
    if not s.slots.acquire(False): raise Refused(429,'网关繁忙。',1)
    try:
        try:
            b=h.read()
            with s.lock: p=quote(b,s.catalog,time.time(),fmt,count,h.headers)
        except Refused: raise
        except Exception: raise Refused(400,'请核对原生请求结构和输出上限。')
        adapter.attempt(h,rt,s,t,b,p); t['complete']=True
    finally: s.slots.release()


def send(c,prefix,b,r,p):
    v=r['vendor']; fmt=p['native']; headers={'Content-Type':'application/json'}
    if fmt=='messages':
        headers['anthropic-version']=p['version']
        if p['beta']: headers['anthropic-beta']=p['beta']
        if v=='deepseek': prefix='/anthropic/v1'
    if v=='Anthropic': headers['x-api-key']=r['key']
    else: headers['Authorization']='Bearer '+r['key']
    path=prefix+'/'+fmt
    if p['count']: path+=('/count_tokens' if fmt=='messages' else '/input_tokens')
    c.request('POST',path,json.dumps(b,allow_nan=False).encode(),headers); return c.getresponse()


def settle(p,u):
    try:
        a=u['input_tokens']; b=u['output_tokens']; check(type(a)==type(b)==int)
        d=dict(u.get('input_tokens_details') or {})
        if p['native']=='messages':
            hits=u.get('cache_read_input_tokens',0); writes=u.get('cache_creation_input_tokens',0)
            check(type(hits)==type(writes)==int and min(hits,writes,a)>=0)
            a+=hits+writes; d.update(cached_tokens=hits,cache_write_tokens=writes)
        if p['spec'][0]=='OpenAI': d.setdefault('cache_write_tokens',0)
        return daily.settle(p,dict(u,prompt_tokens=a,completion_tokens=b,prompt_tokens_details=d,completion_tokens_details=u.get('output_tokens_details')))
    except Exception: return None


def inspect(obj,needles):
    if isinstance(obj,dict):
        for k,v in obj.items(): meter.scan(k,needles); inspect(v,needles)
    elif isinstance(obj,list):
        for x in obj: inspect(x,needles)
    elif isinstance(obj,str): meter.scan(obj,needles)


def matches(model,p):
    expected=daily.wire_model(p['model'],p['spec'])
    if p['spec'][0]=='bedrock' and model in (expected.removeprefix('us.'),expected.removeprefix('us.anthropic.')): return True
    return model==expected or (p['spec'][0]=='OpenAI' and re.fullmatch(re.escape(expected)+r'-[0-9]{4}-[0-9]{2}-[0-9]{2}',model))


def result(obj,p):
    check(not obj.get('error') and matches(obj.get('model'),p))
    if p['native']=='messages':
        check(obj['type']=='message' and obj.get('stop_reason')); items=obj['content']; p['truncated']=obj['stop_reason']=='max_tokens'
    else:
        check(obj.get('status') in ('completed','incomplete') and obj['object']=='response'); items=obj['output']; p['truncated']=obj['status']=='incomplete'
    check(isinstance(items,list)); p['answered']=any(x.get('text') or x['type'] in ('tool_use','function_call','custom_tool_call') or
        (x['type']=='message' and any(y.get('text') for y in x['content'])) for x in items)
    return settle(p,obj.get('usage'))


def receive(h,u,t,p,keys,stream):
    needles=meter.patterns(keys); maximum=16777216
    if not stream:
        length=u.length; raw=u.read(maximum+1); check(len(raw)<=maximum and length in (None,len(raw)))
        obj=parse(raw); inspect(obj,needles); check(not obj.get('error'))
        if p['count']:
            check(type(obj['input_tokens'])==int and obj['input_tokens']>=0 and not set(obj)-{'object','input_tokens','context_management'})
            return 0,raw
        return result(obj,p),raw
    check(u.getheader('Content-Type','').startswith('text/event-stream'))
    # Preserve complete frames in order; hold potential credential prefixes, including encoded fragments.
    msg=p['native']=='messages'; started=ended=delta=done=False; usage={}; actual=None; pending=deque(); tail=''; terminal=b''; blocks=set()
    for event,raw in meter.frames(u,seconds=300,line_limit=maximum,total=4*maximum,strict_eof=True):
        h.confirm(t); check(not done)
        if raw==b'[DONE]':
            check(not msg and ended); done=True; terminal+=b'data: [DONE]\n\n'; continue
        check(not ended); obj=parse(raw); inspect(obj,needles); kind=obj['type']
        check(re.fullmatch(r'[a-z0-9_.]{1,100}',kind) and event in (kind,None) and not obj.get('error') and kind not in ('error','response.failed'))
        fragment=''
        if msg:
            if kind=='ping': pass
            elif kind=='message_start':
                check(not started and not obj['message']['content'] and matches(obj['message']['model'],p))
                started=True; usage.update(obj['message'].get('usage') or {})
            elif kind=='content_block_start':
                check(started and not delta and obj['index'] not in blocks); blocks.add(obj['index']); x=obj['content_block']; fragment=x.get('text','')
                if x['type']=='tool_use' or fragment: p['answered']=True
            elif kind=='content_block_delta':
                check(obj['index'] in blocks); x=obj['delta']; fragment=''.join(x.get(k,'') for k in ('text','thinking','partial_json','signature'))
                if x.get('text'): p['answered']=True
            elif kind=='content_block_stop': blocks.remove(obj['index'])
            elif kind=='message_delta':
                check(started and not blocks and obj['delta'].get('stop_reason') and not delta); delta=True
                usage.pop('output_tokens',None); usage.update(obj.get('usage') or {}); p['truncated']=obj['delta']['stop_reason']=='max_tokens'
            else:
                check(kind=='message_stop' and delta); ended=True; actual=settle(p,usage)
        else:
            check(kind.startswith('response.'))
            if kind=='response.created': check(not started); started=True; response_id=obj['response']['id']
            check(started)
            if kind in ('response.completed','response.incomplete'):
                check(obj['response']['id']==response_id and kind=='response.'+obj['response']['status']); ended=True; actual=result(obj['response'],p)
            elif kind.endswith('.delta'): fragment=obj['delta']; check(isinstance(fragment,str))
        frame=meter.encode(event,obj)
        if ended: terminal=frame; continue
        tail+=fragment; meter.scan(tail,needles); pending.append((frame,len(fragment),obj.get('sequence_number')))
        check(len(pending)<8192)
        keep=max(map(len,needles))-1
        if any(c in tail for c in ('&','%','\\')): keep=max(keep,16*max(map(len,needles)))
        while pending and len(tail)-pending[0][1]>=keep:
            frame,n,seq=pending.popleft(); tail=tail[n:]; h.confirm(t)
            if not h.sent: t['streaming']=t['accepted']=True; h.head(200,True)
            h.wfile.write(frame)
            if not msg:
                t['next_sequence']=(seq if type(seq)==int and seq>=0 else t.get('next_sequence',0))+1
    check(ended and u.length in (None,0)); h.confirm(t)
    if not h.sent: t['streaming']=t['accepted']=True; h.head(200,True)
    return actual,b''.join(x[0] for x in pending)+terminal
