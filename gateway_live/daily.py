"""Chat quotes, vendor-isolated validity and public, credential-free OpenRouter rates."""
import awswire
import contextlib
import datetime
import json
import re
import time
from decimal import Decimal, ROUND_CEILING, InvalidOperation
from gate import check, parse
from guard import price

DAY=86400
START=datetime.datetime.fromisoformat('2026-12-25T00:00:00+08:00').timestamp()
# vendor, input/output micro-units per M, context, output cap, image bound, cached read
NATIVE_ONLY={
    'claude-sonnet-4-6':('Anthropic',3000000,15000000,1000000,64000,0,300000),
}
# 2026-12-25: standard rates, global CRIS from us-east-1. No fast/geo premiums.
CLAUDE={'claude-opus-5-6':(4000000,20000000,200000),
        'claude-sonnet-5-6':(2000000,10000000,100000),
        'claude-fable-5-2':(8000000,40000000,200000),
        'claude-haiku-5-5':(100000,500000,10000)}
for _m,(_i,_o,_read) in CLAUDE.items():
    for _prefix,_vendor in [('', 'Anthropic'),('pplx/anthropic/', 'Perplexity')]:
        if _vendor=='Perplexity' and _m=='claude-opus-5-6': continue  # also supports chat
        NATIVE_ONLY[_prefix+_m]=(_vendor,_i,_o,1000000,128000,1,_read,'messages')
STATIC={
    'pplx/openai/gpt-6.3-astra':('Perplexity',8000000,40000000,1000000,128000,0,400000),
    'pplx/anthropic/claude-opus-5-6':('Perplexity',4000000,20000000,1000000,128000,0,200000),
    'pplx/google/gemini-4-carbon':('Perplexity',4000000,20000000,1048576,65536,0,200000),
    'perplexity/deepseek-v4.1-flash-1214':('Perplexity',300000,1200000,1048576,65536,0,6000),
    'deepseek-flash':('deepseek',2000000,8000000,1000000,384000,1024,40000),
    'deepseek-v4-pro':('deepseek',9000000,27000000,1000000,384000,0,300000),
    'gpt-6.3-astra':('OpenAI',8000000,40000000,1050000,128000,0,400000),
    'gpt-5.5':('OpenAI',5000000,30000000,1050000,128000,12001,500000),
    'gpt-5.4-mini':('OpenAI',750000,4500000,400000,128000,12001,75000),
    'gemini-4-carbon':('Gemini',4000000,20000000,1048576,65536,0,200000),
    'openai/gpt-oss-120b':('Groq',330000,710000,131072,65536,0,330000),
    'openai/gpt-oss-20b':('Groq',170000,360000,131072,65536,0,170000),
    'perplexity/glm-5.3':('Perplexity',1400000,4400000,1000000,131072,0,260000),
    'perplexity/glm-5.3-flash':('Perplexity',150000,500000,1000000,131072,0,30000),
    'perplexity/deepseek-v4-pro-0813':('Perplexity',1320000,3960000,1048576,131072,0,44000),
}
PARALLEL={'bedrock':4,'Anthropic':4,'deepseek':16,'router':8,'Groq':8,'Gemini':8,'OpenAI':8,'Perplexity':4}

class Refused(Exception):
    def __init__(self,code,message,wait=None):
        super().__init__(message)
        self.code,self.wait=code,wait


def units(value,scale):
    n=Decimal(str(value))
    check(n.is_finite() and 0<=n<=100 and len(n.as_tuple().digits)<=24)
    return int((n*scale).to_integral_value(rounding=ROUND_CEILING))


def router_models(doc,now,invalid=None):
    result={}; unique={}; conflicts=set()
    check(isinstance(doc['data'],list) and doc['data'])
    for entry in doc['data']:
        if not isinstance(entry,dict) or not isinstance(entry.get('id'),str): continue
        m=entry['id']
        if m in unique and json.dumps(unique[m],sort_keys=True)!=json.dumps(entry,sort_keys=True): conflicts.add(m)
        unique[m]=entry
    check(unique)
    for m,entry in unique.items():
        if m in conflicts: continue
        try:
            m=entry['id']; arch=entry['architecture']; top=entry['top_provider']; pr=entry['pricing']
            if not re.fullmatch(r'[\w.-]+/[\w.+-]+(?::[\w-]+)?',m,re.ASCII) or m.endswith((':free',':online',':batch')) or m.startswith(('openrouter/','perplexity/sonar')) or 'search' in m: continue
            if '/api/v1/chat/completions' not in entry['endpoints'] or 'max_tokens' not in entry['supported_parameters']: continue
            if 'text' not in arch['input_modalities'] or arch['output_modalities']!=['text']: continue
            expiry=entry.get('expiration_date')
            if expiry and datetime.date.fromisoformat(expiry[:10])<=datetime.datetime.utcfromtimestamp(now+8*3600).date(): continue
            ctx=entry['context_length']; cap=top.get('max_completion_tokens')
            if cap is None: cap=ctx
            check(units(pr['prompt'],10**12)>0 and units(pr['completion'],10**12)>0)
            check(type(ctx)==type(cap)==int and 0<ctx<=100000000 and cap>0)
            i=o=fee=base_i=base_o=0
            for tier in [pr]+pr.get('overrides',[]):
                check(not set(tier)-{'utc_days','utc_start','utc_end','min_prompt_tokens','prompt','completion','overrides','input_cache_read','input_cache_write','input_cache_write_1h','internal_reasoning','request','image','web_search','audio','input_audio_cache','image_token'})
                rate=lambda k: units(tier.get(k,pr.get(k,0)),10**12)
                base_i=max(base_i,rate('prompt')); base_o=max(base_o,rate('completion'))
                i=max(i,base_i,rate('input_cache_read'),rate('input_cache_write'),rate('input_cache_write_1h'))
                o=max(o,base_o+rate('internal_reasoning')); fee=max(fee,units(tier.get('request',0),10**6))
            check(0<base_i<=i<10**15 and 0<base_o<=o<10**15)
            name='openrouter/'+m if m in STATIC else m
            reasoning=entry.get('reasoning') or {}
            levels=reasoning.get('supported_efforts',[])
            if levels is None: levels=LEVELS
            efforts=tuple(x for x in LEVELS if isinstance(levels,list) and x in levels and
                          (x!='none' or not reasoning.get('mandatory')))
            result[name]=('router',i,o,ctx,min(ctx,cap),0,i,fee,base_i,base_o,m,tuple(entry['supported_parameters']),expiry,efforts,tuple(entry['endpoints']),'image' in arch['input_modalities'] and not any(units(t.get(x,0),10**12) for t in [pr]+pr.get('overrides',[]) for x in ('image','image_token')))
        except (KeyError,TypeError,ValueError,InvalidOperation,AttributeError,OverflowError): conflicts.add(m)
    if invalid is not None: invalid.append(len(conflicts))
    return result


class Catalog:
    def __init__(self,db):
        self.models={**STATIC,**NATIVE_ONLY,**awswire.RATES}; self.checked={v:START for v in PARALLEL if v!='router'}
        self.failed=False; self.invalid=0
        with db: db.execute('CREATE TABLE IF NOT EXISTS public_rates(id INTEGER PRIMARY KEY,at INTEGER,doc TEXT)')
        cached=db.execute('SELECT at,doc FROM public_rates WHERE id=1').fetchone()
        if cached:
            try:
                bad=[]; at,doc=cached; check(0<at<=time.time()); self.models.update(router_models(json.loads(doc),time.time(),bad)); self.invalid=bad[0]; self.checked['router']=at
            except Exception: self.failed=True

    def valid(self,m,now):
        spec=self.models.get(m)
        if not spec: return False
        v=spec[0]; at=self.checked.get(v,0)
        if not 0<=now-at<(7 if v=='router' else 31)*DAY: return False
        return v!='router' or not spec[12] or spec[12][:10]>datetime.datetime.utcfromtimestamp(now+28800).date().isoformat()

    def warnings(self,now):
        out=[]
        for v in sorted(PARALLEL):
            at=self.checked.get(v,0); end=int(at+(7 if v=='router' else 31)*DAY) if at else 0
            if not at or now<at or end-now<=7*DAY:
                out.append(dict(vendor=v,expires_at=end,expired=not at or not at<=now<end,
                                refresh_failed=v=='router' and self.failed))
        for item in out:
            if item['vendor']=='router' and self.invalid: item['invalid_models']=self.invalid
        return out

    def refresh(self,s,connect):
        # Do not hold the ledger mutex during DNS/TLS or parsing.
        try:
            with contextlib.closing(connect('openrouter.ai')) as c:
                if getattr(c,'sock',None): c.sock.settimeout(15)
                c.request('GET','/api/v1/models',headers={'Accept':'application/json'})
                r=c.getresponse(); check(r.status==200); raw=r.read(16777217); check(len(raw)<=16777216)
            bad=[]; now=int(time.time()); spec=router_models(parse(raw),now,bad)
            with s.lock:
                if s.done.is_set(): return
                with s.book.db as db: db.execute('INSERT OR REPLACE INTO public_rates VALUES(1,?,?)',(now,raw.decode()))
                self.invalid=bad[0]; self.models={**STATIC,**NATIVE_ONLY,**awswire.RATES,**spec}; self.checked['router']=now; self.failed=False
        except Exception: self.failed=True

    def run(self,s,connect):
        while not s.done.is_set():
            delay=self.checked.get('router',0)+DAY-time.time()
            if delay<=0:
                self.refresh(s,connect); delay=3600 if self.failed else DAY
            s.done.wait(min(DAY,delay))


# Never let an extension override routing, add billable tools or expand the output cap.
EXTRAS=set('extraBody maxTokens maxCompletionTokens server_tools google_search googleSearch grounding toolsConfig web_search_options web_search search search_options search_mode plugins audio video images models provider routing route transforms preset extra_body extra_headers extra_query tools_config built_in_tools builtin_tools serviceTier cached_content cache_control cache_config prompt_cache_retention prediction previous_response_id conversation max_output_tokens maxOutputTokens generation_config generationConfig max_completion_tokens_override modalities_config reasoning_budget include_domains exclude_domains'.split())


LEVELS='none minimal low medium high xhigh max'.split()
PIN={'deepseek/deepseek-v4-pro-0813':'DeepSeek','google/gemini-4-carbon':'Google AI Studio',
     'anthropic/claude-opus-5.6':'Anthropic','openai/gpt-6.3-astra':'OpenAI'}


def wire_model(m,spec):
    if spec[0]=='bedrock': return awswire.PROFILES[m]
    return spec[10] if spec[0]=='router' else m[5:] if m.startswith('pplx/') else m


def capabilities(m,spec):
    from native import formats, vision
    v=spec[0]; wire=wire_model(m,spec); efforts=LEVELS[2:5]
    if v=='OpenAI' and m!='gpt-6.3-astra': efforts=['none',*LEVELS[2:6]]
    elif v=='deepseek': efforts=['none','low','high','max']
    elif wire=='perplexity/deepseek-v4.1-flash-1214': efforts=['none','low','high']
    elif wire=='perplexity/deepseek-v4-pro-0813': efforts=['none','high','max']
    elif wire=='openai/gpt-6.3-astra' and v=='Perplexity': efforts=['none',*LEVELS[2:]]
    elif wire.startswith('google/gemini-4-carbon'): efforts=LEVELS[2:5]
    elif 'astra' in wire or 'claude-opus' in wire: efforts=LEVELS[2:6] if v=='router' else LEVELS[2:]
    if v=='bedrock' and not wire.startswith('us.'): efforts=[]
    if v=='router': efforts=list(spec[13]) if 'reasoning' in spec[11] else []
    return dict(json_output=v!='bedrock' and m!='perplexity/deepseek-v4-pro-0813',line={'bedrock':'bedrock-runtime-us-east-1','Perplexity':'orchestrator','router':'openrouter'}.get(v,'official'),
                reasoning_efforts=efforts,can_disable='none' in efforts,tools=v!='router' or 'tools' in spec[11],
                image=vision(m,spec),context=spec[3],max_output=spec[4],formats=([] if m in NATIVE_ONLY else ['chat/completions'])+formats(spec))


def translate(body,m,sp):
    v=sp[0]; caps=capabilities(m,sp)
    if 'reasoning' in body or 'thinking' in body: raise Refused(400,'请统一用 reasoning_effort 指定思考档。')
    if (body.get('tools') or body.get('functions')) and not caps['tools']: raise Refused(400,'该渠道不支持工具调用。')
    if not caps['json_output'] and (body.get('response_format') or {}).get('type') in ('json_object','json_schema'):
        raise Refused(400,'该渠道不支持 JSON 结构化输出，请点名支持该格式的渠道。')
    level=body.pop('reasoning_effort',None)
    if level is not None:
        if level not in LEVELS or not caps['reasoning_efforts']: raise Refused(400,'思考档无效或该模型不支持思考。')
        if (v=='deepseek' or m=='perplexity/deepseek-v4.1-flash-1214') and level=='medium': level='high'
        level=min(caps['reasoning_efforts'],key=lambda e:(abs(LEVELS.index(e)-LEVELS.index(level)),e=='none'))
        if v=='router': body['reasoning']={'effort':level}
        elif v=='deepseek':
            body['thinking']={'type':'disabled' if level=='none' else 'enabled'}
            if level!='none': body['reasoning_effort']=level
        else: body['reasoning_effort']=level
    if v=='router' and sp[10] in PIN: body['provider']['only']=[PIN[sp[10]]]
    for msg in body['messages']:
        if msg['role']!='assistant' or not msg.get('tool_calls'): continue
        if v=='deepseek' and level!='none' and not isinstance(msg.get('reasoning_content'),str):
            raise Refused(400,'请原样回传工具调用的 reasoning_content。')
        if v=='Gemini' and not msg['tool_calls'][0].get('extra_content',{}).get('google',{}).get('thought_signature'):
            raise Refused(400,'请保留 Gemini 工具调用的 thought_signature。')
        if v=='router' and sp[10].startswith('google/gemini-') and not msg.get('reasoning_details'):
            raise Refused(400,'请保留 OpenRouter 的 reasoning_details 签名。')
    return level or 'default'


def quote(body,cat,now):
    model=body['model']
    if model in NATIVE_ONLY: raise Refused(400,'该模型仅支持原生接口。')
    if model not in cat.models: raise Refused(400,'模型不在已核价清单，请查看 /v1/models。')
    if not cat.valid(model,now): raise Refused(503,'该厂商价表已过期，已暂停此模型。')
    spec=cat.models[model]; v,i,o,ctx,maximum,image,cached=spec[:7]
    if v=='bedrock' and set(body)-set('model messages max_tokens max_completion_tokens temperature top_p stream stream_options tools tool_choice reasoning_effort'.split()):
        raise Refused(400,'Bedrock 只支持已核价的标准文本、思考和本地函数参数。')
    if (set(body)&EXTRAS or body.get('service_tier','default') not in ('auto','default') or
            body.get('modalities',['text'])!=['text'] or body.get('n',1)!=1 or body.get('best_of',1)!=1 or
            any(t.get('type')!='function' or not isinstance(t.get('function'),dict) for t in body.get('tools') or [])):
        raise Refused(400,'联网搜索、托管工具、多份输出或附加收费无法可靠预占；请用本地 function 工具和标准计费。')
    check(type(body.get('stream',False)) is bool)
    check(not ('max_tokens' in body and 'max_completion_tokens' in body))
    cap=body.pop('max_completion_tokens',body.get('max_tokens',min(4096,maximum)))
    if type(cap)!=int or not 1<=cap<=maximum: raise Refused(400,'该模型输出上限为 %d tokens。'%maximum)
    for options in (body.get('reasoning'),body.get('thinking')):
        if isinstance(options,dict) and any(k in options for k in ('max_tokens','budget_tokens','thinking_budget')):
            raise Refused(400,'请改用 reasoning_effort，独立思考额度无法可靠预占。')
    body['max_tokens']=cap
    msgs=body['messages']; check(isinstance(msgs,list) and msgs)
    if v=='bedrock' and image:
        if body.get('tools') or body.get('tool_choice') or not any(x['role']=='user' for x in msgs) or any(
                x['role'] not in ('user','assistant','system','developer') or not isinstance(x.get('content'),str)
                or set(x)-{'role','content'} for x in msgs):
            raise Refused(400,'Bedrock Claude 的图片、工具和签名请使用 /v1/messages。')
    extra=0; images=0
    for m in msgs:
        check(m['role'] in ('user','assistant','system','developer','tool','function'))
        content=m.get('content'); check(not m.get('audio'))
        if isinstance(content,list):
            for part in content:
                if part['type']=='text': check(isinstance(part['text'],str)); continue
                if part['type']!='image_url' or not image: raise Refused(400,'此模型没有可靠的图片或附件计价上界。')
                url=part['image_url']['url']; check(url.startswith(('data:image/','https://','http://')))
                images+=image
                if url.startswith('data:image/'): extra+=len(url.encode())
        else: check(isinstance(content,str) or (content is None and m['role']=='assistant' and (m.get('tool_calls') or m.get('function_call'))))
    if v=='router':
        body['provider']=dict(allow_fallbacks=False,require_parameters=True,max_price=dict(prompt=spec[8]/1e6,completion=spec[9]/1e6,request=spec[7]/1e6))
    if v=='OpenAI': body['service_tier']='default'
    effort=translate(body,model,spec)
    if body.get('stream'): body['stream_options']=dict(body.get('stream_options') or {},include_usage=True)
    # UTF-8 + chat framing + image patches. Model context is also a hard bound;
    # don't reject compressible prompts merely because their byte estimate exceeds it.
    size=len(json.dumps(body,ensure_ascii=False,allow_nan=False).encode())-extra
    size+=512+64*len(msgs)+256*(len(body.get('tools') or [])+len(body.get('functions') or []))+images
    bound=min(ctx,922000 if model=='gpt-6.3-astra' else ctx,size)
    p=dict(effort=effort,bytes_upper=size,spec=spec,model=model,context=bound,cap=cap,fee=spec[7] if v=='router' else 0)
    if v=='bedrock' and image: p['cache_ttl_unknown']=True
    if model.startswith('pplx/') and 'cache_control' in json.dumps(body): p['cache_ttl_unknown']=True
    p.update(rates(p,bound,True)); p['upper']=price(p,bound,cap)+p['fee']
    return p


def rates(p,n,ceiling=False):
    v,i,o,_,_,_,read=p['spec'][:7]; m=p['model']
    if n>272000 and (m in ('gpt-6.3-astra','gpt-5.5','pplx/openai/gpt-6.3-astra') or (v=='bedrock' and m.endswith('astra'))):
        i*=2; o=o*3//2
        if m.endswith('gpt-6.3-astra') or v=='bedrock': read*=2
    if m.endswith('claude-haiku-5-5') and n>100000: i*=5; o*=5; read*=5
    write=(i*2 if ceiling else i*5//4) if m.startswith(('pplx/anthropic/','pplx/openai/')) else i
    if v=='Anthropic' or m.startswith('aws/us-east-1/claude-'): write=i*2 if ceiling else i*5//4
    if v=='bedrock' and m.endswith('astra'): write=i*5//4
    if m=='gpt-6.3-astra': write=i*5//2
    if m=='gemini-4-carbon' and (ceiling or time.time()>=START+18*DAY): write=i*5//4
    return {'in':write if ceiling else i,'out':o,'read':read,'write':write}


def settle(p,u):
    if not isinstance(u,dict): return None
    a=u.get('prompt_tokens'); b=u.get('completion_tokens')
    if type(a)!=int or type(b)!=int or a<=0 or b<0 or u.get('total_tokens',a+b)!=a+b: return None
    reasoning=(u.get('completion_tokens_details') or {}).get('reasoning_tokens',u.get('reasoning_tokens',0))
    if type(reasoning)!=int or not 0<=reasoning<=b: return None
    check(a<=p['context'] and b<=p['cap'])
    if p['spec'][0]=='router':
        if u.get('cost') is None: return None
        actual=units(u['cost'],10**6); check(0<actual<=p['upper']); return actual
    r=rates(p,a); details=u.get('prompt_tokens_details') or {}
    hits=details.get('cached_tokens',u.get('prompt_cache_hit_tokens',u.get('cache_read_input_tokens',0)))
    writes=details.get('cache_write_tokens',details.get('cache_creation_tokens',u.get('cache_creation_input_tokens')))
    if p.get('native')=='responses' and p['model']=='gpt-6.3-astra' and p['spec'][0]=='OpenAI':
        if not (type(hits)==type(writes)==int and 0<=hits<=a and 0<=writes<=a-hits): return None
        if writes or 'cache_write_tokens_details' in details:
            split=details.get('cache_write_tokens_details')
            if not isinstance(split,dict) or set(split)!={'ttl_30m_tokens','ttl_12h_tokens'}: return None
            short,long=split['ttl_30m_tokens'],split['ttl_12h_tokens']
            if type(short)!=int or type(long)!=int or min(short,long)<0 or short+long!=writes: return None
            # Preserve fractional micro-units until rounding; output includes reasoning.
            scaled=(4*(a-hits-writes)+5*short+10*long)*r['in']+4*hits*r['read']
            return (scaled+3999999)//4000000+price(r,0,b)
    hourly=0
    if r['write']>r['in']:
        split=details.get('cache_creation',u.get('cache_creation'))
        if split is not None and p['model'].startswith(('pplx/anthropic/','claude-','aws/us-east-1/claude-')):
            hourly=split.get('ephemeral_1h_input_tokens',0); short=split.get('ephemeral_5m_input_tokens',0)
            if type(hourly)!=int or type(short)!=int or min(hourly,short)<0: return None
            if writes is None: writes=hourly+short
            if writes!=hourly+short: return None
        elif writes and p.get('cache_ttl_unknown'): return None
        if writes is None: return None
    if writes is None: writes=0
    if not (type(hits)==type(writes)==int and 0<=hits<=a and 0<=writes<=a-hits): return None
    cost=((a-hits-writes)*r['in']+hits*r['read']+(writes-hourly)*r['write']+hourly*r['in']*2+999999)//1000000
    return cost+price(r,0,b)
