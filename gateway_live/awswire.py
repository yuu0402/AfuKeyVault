"""Bedrock us-east-1 InvokeModel. US geographic profiles or regional IDs only."""
import base64, json, struct, zlib
from gate import check, parse
import meter

PREFIX='aws/us-east-1/'
# Micro USD per million, standard on-demand. No global pricing or profile fallback.
_SKU={
 'claude-sonnet-5-6':('us.anthropic.',2200000,11000000,110000),
 'claude-opus-5-5':('us.anthropic.',4400000,22000000,220000),
 'claude-sonnet-5-5':('us.anthropic.',2200000,11000000,110000),
 'claude-haiku-5-5':('us.anthropic.',110000,550000,11000),
 'gpt-6.3-astra':('us.openai.',8800000,44000000,440000),
 'gpt-6.2-astra':('us.openai.',8800000,44000000,440000),
 'gpt-6-astra':('us.openai.',11000000,55000000,1100000),
 'qwen3-coder-next':('qwen.',500000,1200000,500000),
 'kimi-k2.5':('moonshotai.',600000,3000000,600000),
}
PROFILES={PREFIX+m:v[0]+m for m,v in _SKU.items()}
RATES={PREFIX+m:('bedrock',i,o,*( (1000000,128000,1) if m.startswith('claude') else
    (1050000,128000,0) if m.startswith('gpt') else (256000,32000,0)),read) for m,(_,i,o,read) in _SKU.items()}


def payload(outbound,p):
    b=outbound.copy(); wire=b.pop('model'); check(wire==PROFILES[p['model']])
    b.pop('stream',None); b.pop('stream_options',None); b.pop('service_tier',None)
    if wire.startswith('us.anthropic.'):
        b['anthropic_version']='bedrock-2023-05-31'
        if p.get('native')=='messages':
            # claude-code-* identifies the client, not an AWS beta feature.
            beta=[x.strip() for x in (p.get('beta') or '').split(',') if x.strip() and not x.strip().startswith('claude-code-')]
            if beta: b['anthropic_beta']=beta
        else:
            msgs=b['messages']; sys=[x['content'] for x in msgs if x['role'] in ('system','developer')]
            if sys: b['system']='\n'.join(sys)
            b['messages']=[dict(role=x['role'],content=x['content']) for x in msgs if x['role'] in ('user','assistant')]
            effort=b.pop('reasoning_effort',None)
            if effort: b.update(thinking={'type':'adaptive'},output_config={'effort':effort})
        return b
    if wire.startswith('us.openai.'): b['max_completion_tokens']=b.pop('max_tokens')
    return b


def frames(src):
    """Validate both CRCs, AWS chunk envelope, size and framing before exposing data."""
    remaining=64<<20
    while True:
        head=src.read(12)
        if not head:
            check(src.length in (None,0)); return
        check(len(head)==12)
        size,hsize,crc=struct.unpack('>III',head)
        check(crc==zlib.crc32(head[:8]) and 0<hsize<=8192 and hsize+16<size<=min(remaining,6<<20))
        rest=src.read(size-12); remaining-=size
        check(len(rest)==size-12 and zlib.crc32(head+rest[:-4])==int.from_bytes(rest[-4:],'big'))
        hdr={}; i=0
        while i<hsize:
            n=rest[i]; i+=1; name=rest[i:i+n]; i+=n
            check(n and name not in hdr and rest[i]==7 and i+3<=hsize)
            n=int.from_bytes(rest[i+1:i+3],'big'); i+=3; check(i+n<=hsize)
            hdr[name]=rest[i:i+n]; i+=n
        check(hdr.get(b':message-type')==b'event' and hdr.get(b':event-type')==b'chunk')
        yield parse(base64.b64decode(parse(rest[hsize:-4])['bytes'],validate=True))


def usage(u):
    if 'input_tokens' not in u or 'output_tokens' not in u: return None
    vals=[u.get(k,0) for k in ('input_tokens','cache_read_input_tokens','cache_creation_input_tokens')]
    check(all(type(x)==int and x>=0 for x in vals))
    return dict(u,prompt_tokens=sum(vals),completion_tokens=u['output_tokens'],cache_creation_input_tokens=vals[2])


def stop(reason):
    check(reason in ('end_turn','stop_sequence','max_tokens','model_context_window_exceeded'))
    return 'stop' if reason in ('end_turn','stop_sequence') else 'length'


class Response:
    status=200
    length=None
    def __init__(self,u,p,stream):
        self.src=u; self.wire=PROFILES[p['model']]; self.native=p.get('native')=='messages'
        self.claude=self.wire.startswith('us.anthropic.'); self.lines=self.events()
        self.kind='text/event-stream' if stream else 'application/json'
        check(u.getheader('Content-Type','').split(';')[0].lower()==('application/vnd.amazon.eventstream' if stream else 'application/json'))

    def getheaders(self): return self.src.getheaders()
    def getheader(self,k,default=None): return self.kind if k.lower()=='content-type' else self.src.getheader(k,default)
    def readline(self,n): return next(self.lines,b'')

    def model(self,obj):
        if 'model' in obj:
            check(obj['model'] in (self.wire,self.wire.removeprefix('us.'),self.wire.removeprefix('us.').split('.',1)[1]))
        obj['model']=self.wire
        return obj

    def read(self,n):
        size=self.src.length; raw=self.src.read(n); check(len(raw)<n and size in (None,len(raw)))
        if self.native: return raw
        x=self.model(parse(raw))
        if self.claude:
            msg=dict(role='assistant',content='')
            for block in x['content']:
                if block['type']=='text': msg['content']+=block['text']
                elif block['type']=='thinking': msg['reasoning_content']=msg.get('reasoning_content','')+block['thinking']
                else: check(block['type']=='redacted_thinking')
            x=dict(id=x['id'],model=self.wire,object='chat.completion',usage=usage(x.get('usage',{})),
                   choices=[dict(index=0,message=msg,finish_reason=stop(x['stop_reason']))])
        return json.dumps(x,allow_nan=False).encode()

    def events(self):
        ended=False; ident=None; counts={}; finish=None
        for x in frames(self.src):
            check(not ended)
            if self.native:
                ended=x['type']=='message_stop'; data=meter.encode(x['type'],x)
            elif not self.claude:
                if x.get('choices') and x['choices'][0].get('finish_reason'): finish=True
                data=meter.encode(None,self.model(x))
            else:
                kind=x['type']; delta={}
                if kind=='message_start':
                    check(ident is None); obj=self.model(x['message']); ident=obj['id']; counts.update(obj.get('usage',{})); delta['role']='assistant'
                elif kind=='content_block_delta':
                    d=x['delta']
                    if d['type']=='text_delta': delta['content']=d['text']
                    elif d['type']=='thinking_delta': delta['reasoning_content']=d['thinking']
                    else: check(d['type']=='signature_delta'); continue
                elif kind=='message_delta':
                    check(finish is None); finish=stop(x['delta']['stop_reason']); counts.pop('output_tokens',None); counts.update(x.get('usage',{}))
                elif kind=='message_stop': check(finish); ended=True; continue
                else: check(kind in ('content_block_start','content_block_stop','ping')); continue
                check(ident)
                data=meter.encode(None,dict(id=ident,model=self.wire,object='chat.completion.chunk',
                    choices=[dict(index=0,delta=delta,finish_reason=finish)],usage=usage(counts) if finish else None))
            yield from data.splitlines(True)
        if not (ended if self.claude else finish): raise EOFError
        if not self.native: yield b'data: [DONE]\n'; yield b'\n'
