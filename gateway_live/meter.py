"""Only validate supported pure text envelopes. Never relay raw SSE metadata or errors."""
import json, time
from gate import check, parse, positive


def rate(p):
    context=positive(p['context']); check(context<=1000000)
    if set(p)=={'context','in','out'}:
        check(context<=4096)  # short lab models only
        positive(p['in']); positive(p['out']); return dict(p)
    check(set(p)=={'context','tiers'} and isinstance(p['tiers'],list))
    check(context<=4096 or len(p['tiers'])>=2)
    last=0; highest={'context':context,'in':0,'out':0}
    for tier in p['tiers']:
        check(set(tier)=={'through','in','out'} and last<positive(tier['through'])<=context)
        last=tier['through']
        for key in ('in','out'): highest[key]=max(highest[key],positive(tier[key]))
    check(last==context)
    return dict(highest,tiers=p['tiers'])


# JSON decoding handles normal JSON escapes. Also inspect literal JS, URL and HTML escapes.
import re, html, base64
from collections import deque
from urllib.parse import unquote

ESC = re.compile(r'\\(?:x([0-9a-f]{2})|u([0-9a-f]{4})|u\{([0-9a-f]{1,6})\})',re.I)


def patterns(keys):
    result=set(keys)
    for key in keys:
        result.add(base64.b64encode(key.encode()).decode().rstrip('='))
    return result


class SecretLeak(ValueError):
    pass


def scan(text, needles):
    if not needles: return
    for _ in range(4):
        if any(key in text for key in needles): raise SecretLeak
        if not any(x in text for x in ('%','&','\\')): return
        decoded=html.unescape(unquote(ESC.sub(lambda m:chr(int(next(x for x in m.groups() if x),16)),text)))
        if decoded==text: return
        text=decoded
    raise ValueError('nested escapes')


def clean(obj,needles=()):
    if isinstance(obj,dict):
        check('error' not in obj and obj.get('type') not in ('error','response.failed','response.incomplete'))
        for k,x in obj.items():
            clean(k,needles); clean(x,needles)
    elif isinstance(obj,(list,tuple)):
        for x in obj: clean(x,needles)
    elif isinstance(obj,str): scan(obj,needles)


def encode(event,obj):
    return (('event: '+event+'\n').encode() if event else b'')+b'data: '+json.dumps(obj,allow_nan=False).encode()+b'\n\n'


class Tail:
    """Never release a partial credential. Preserve frame ordering including usage and stop."""
    def __init__(self,write,keys):
        self.write=write; self.needles=patterns(keys); self.queue=deque(); self.text=''
        self.keep=max((len(k)-1 for k in keys),default=0)

    def add(self,event,obj,chat):
        field=None; target={}
        if chat and obj['choices']:
            target=obj['choices'][0]['delta']; field='content'
            check(not set(target)-{'content','role'} and target.get('role','assistant')=='assistant')
        elif not chat:
            if obj['type']=='content_block_delta':
                target=obj['delta']; check(target['type']=='text_delta'); field='text'
            elif obj['type']=='content_block_start':
                target=obj['content_block']; check(target['type']=='text'); field='text'
            elif obj['type']=='message_start': check(not obj['message'].get('content'))
        value=target.get(field) or ''; check(isinstance(value,str))
        self.text+=value; scan(self.text,self.needles)
        self.queue.append((event,obj,target,field,value)); check(len(self.queue)<=2048)
        # Escapes consume multiple raw characters. Stop at a potential escaped prefix rather
        # than cutting a token in two. Bound pathological unclosed escape runs, fail closed.
        cut=max(0,len(self.text)-self.keep)
        for needle in self.needles:
            if len(needle)>self.keep+1:
                for i in range(len(needle)-1,self.keep,-1):
                    if self.text.endswith(needle[:i]): cut=min(cut,len(self.text)-i); break
        boundary=1+max(self.text.rfind(c,0,cut) for c in ' \r\n\t')
        start=re.search(r'[%&\\]',self.text[boundary:]) if self.keep else None
        if start:
            # A literal prefix can precede an escaped suffix, even if the escape
            # itself is to the right of the tentative cut.
            cut=min(cut,boundary+max(0,start.start()+1-max(map(len,self.needles))))
        self.drain(cut); check(len(self.text)<8192)

    def drain(self,n):
        while self.queue:
            event,obj,target,field,value=self.queue[0]
            if n<len(value):
                if n and (obj.get('type')=='content_block_delta' or obj.get('choices')):
                    import copy
                    target[field]=value[:n]; first=copy.deepcopy(obj); first.pop('usage',None)
                    if first.get('choices'):
                        first['choices'][0]['finish_reason']=None; target.pop('role',None)
                    self.write(encode(event,first)); target[field]=value[n:]
                    self.queue[0]=(event,obj,target,field,value[n:]); self.text=self.text[n:]
                break
            self.queue.popleft(); self.write(encode(event,obj))
            self.text=self.text[len(value):]; n-=len(value)


def envelope(raw,path,model,keys=()):
    needles=patterns(keys)
    obj=parse(raw); clean(obj,needles); check(obj.get('model')==model)
    if path=='/v1/messages':
        check(obj['type']=='message' and obj['role']=='assistant' and obj['stop_reason'] in ('end_turn','max_tokens','stop_sequence'))
        check(isinstance(obj['content'],list) and all(x['type']=='text' for x in obj['content']))
        scan(''.join(x['text'] for x in obj['content']),needles)
    else:
        check(path=='/v1/chat/completions' and obj['object']=='chat.completion')
        choice,=obj['choices']; check(choice['index']==0 and choice['finish_reason'] in ('stop','length'))
        check(choice['message']['role']=='assistant' and isinstance(choice['message']['content'],str))
    return obj.get('usage')


def frames(r,seconds=90,line_limit=65536,total=4194304,strict_eof=False):
    size=0; deadline=time.monotonic()+seconds; event=None; data=None
    while True:
        line=r.readline(line_limit+1); size+=len(line)
        check(time.monotonic()<deadline and len(line)<=line_limit and size<=total)
        if not line:
            if strict_eof and (event is not None or data is not None): raise EOFError
            check(event is None and data is None); return
        if strict_eof and not line.endswith(b'\n'): raise EOFError
        check(line.endswith(b'\n')); line=line[:-1].removesuffix(b'\r'); check(b'\r' not in line)
        if not line:
            if data is not None: yield event,data
            else: check(event is None)
            event=data=None
        elif line.startswith(b':'): continue
        elif line.startswith(b'event:') and event is None: event=line[6:].strip().decode('ascii')
        elif line.startswith(b'data:') and data is None: data=line[5:].strip()
        else: raise ValueError


def stream(r,path,model,write,validate,keys=()):
    tail=Tail(write,keys)
    done=finished=started=False; usage=None; ident=None; terminal=None
    chat=path=='/v1/chat/completions'
    for event,raw in frames(r):
        check(not done)
        if chat and raw==b'[DONE]':
            check(event in (None,'message') and finished); done=True; terminal=b'data: [DONE]\n\n'; continue
        obj=parse(raw); clean(obj,tail.needles)
        if chat:
            check(event in (None,'message') and obj.get('object')=='chat.completion.chunk' and obj.get('model')==model and 'type' not in obj)
            check(isinstance(obj['id'],str) and obj['id'] and (ident is None or ident==obj['id'])); ident=obj['id']
            check(usage is None)
            if finished:
                check(obj['choices']==[] and obj.get('usage') is not None)
            else:
                c,=obj['choices']; check(c['index']==0 and isinstance(c['delta'],dict))
                check(c.get('finish_reason') in (None,'stop','length')); finished=c.get('finish_reason') is not None
            if obj.get('usage') is not None:
                check(finished); usage=obj['usage']; validate(usage)
        else:
            typ=obj['type']; check(path=='/v1/messages' and event in (None,typ))
            if typ=='ping': continue
            if not started:
                check(typ=='message_start' and obj['message']['model']==model); started=True
            elif typ=='message_stop': check(finished); done=True
            else:
                check(not finished and typ in ('content_block_start','content_block_delta','content_block_stop','message_delta'))
                if typ=='message_delta':
                    check(obj['delta']['stop_reason'] in ('end_turn','max_tokens','stop_sequence')); finished=True
            # Anthropic reports split usage; never refund an incomplete combined bill.
            validate(obj.get('usage')); validate(obj.get('message',{}).get('usage'))
        if done: terminal=encode(event,obj)
        else: tail.add(event,obj,chat)
    check(done); tail.drain(len(tail.text)); return usage,terminal
