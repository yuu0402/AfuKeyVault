"""Validate chat responses and guard fragmented content, reasoning and tool arguments."""
import re
import meter
from gate import check,parse
from daily import settle,wire_model

FINISH={'stop','length','tool_calls','function_call','content_filter'}


def validate(obj,p,stream,needles):
    meter.clean(obj,needles)
    m=p['model']; v=p['spec'][0]; got=obj['model']
    expected=wire_model(m,p['spec'])
    check(got==expected or (v in ('OpenAI','router') and re.fullmatch(re.escape(expected)+r'-\d{4}-\d{2}-\d{2}',got))
          or (m=='deepseek-v4-pro' and got=='deepseek-v4-pro-0813')
          or (m=='deepseek-flash' and got in ('deepseek-v4.1-flash','deepseek-v4.1-flash-1214')))
    check(obj['object']==('chat.completion.chunk' if stream else 'chat.completion'))
    if not obj['choices'] and stream: return None
    choice,=obj['choices']; check(choice['index']==0)
    msg=choice['delta' if stream else 'message']; check(msg.get('role','assistant')=='assistant')
    if isinstance(msg.get('reasoning'),str): msg.setdefault('reasoning_content',msg['reasoning'])
    if 'reasoning_content' not in msg and msg.get('reasoning_details'):
        text=''.join(x.get('text') or '' for x in msg['reasoning_details'] if x.get('type')=='reasoning.text')
        if text: msg['reasoning_content']=text
    if msg.get('content') or msg.get('tool_calls') or msg.get('function_call'): p['answered']=True
    end=choice.get('finish_reason'); check(end in FINISH or (stream and end is None))
    if end=='length' and not p.get('answered'): p['truncated']=True
    return choice


def ordinary(raw,p,keys):
    obj=parse(raw); choice=validate(obj,p,False,meter.patterns(keys))
    msg=choice['message']; check(msg.get('role')=='assistant' and (isinstance(msg.get('content'),str) or
            msg.get('tool_calls') or msg.get('function_call') or msg.get('refusal') or msg.get('reasoning_content') or
            (p.get('truncated') and msg.get('content') is None)))
    from channels import turn_key
    p['turn']=turn_key(msg)
    p['response']=obj
    return settle(p,obj.get('usage'))


def stream(source,p,emit,keys):
    # Keep the normal text path incremental. Tool fragments stay ordered until scanned together.
    tail=meter.Tail(emit,keys); held=[]; pieces={}; end=False; done=False; ident=None; usage=None
    for event,raw in meter.frames(source,300,4194304,33554432,strict_eof=True):
        check(not done and event in (None,'message'))
        if raw==b'[DONE]':
            if not end: raise EOFError
            done=True; continue
        obj=parse(raw); choice=validate(obj,p,True,tail.needles)
        if ident is None: ident=obj['id']
        check(ident and obj['id']==ident)
        current=obj.get('usage') or (obj.get('x_groq') or {}).get('usage')
        if current is not None:
            check(usage is None or current==usage); usage=current
        delta={}
        if choice:
            check(not end); delta=choice['delta']; end=choice.get('finish_reason') in FINISH
        for k in list(delta):
            if delta[k] is None: del delta[k]
        if not held and not (set(delta)-{'role','content'}) and not end and not usage:
            tail.add(event,obj,True); continue
        if not held: pieces['content']=[tail.text]
        held.append(meter.encode(event,obj))
        for k in ('content','reasoning','reasoning_content','refusal'):
            if delta.get(k): pieces.setdefault(k,[]).append(delta[k])
        for detail in delta.get('reasoning_details') or []:
            for k in ('data','text','signature','summary'):
                if detail.get(k): pieces.setdefault(('reasoning',detail.get('index'),k),[]).append(detail[k])
        calls=delta.get('tool_calls') or []
        if delta.get('function_call'): calls=[dict(index=-1,function=delta['function_call'])]
        for call in calls:
            i=call['index']; check(type(i)==int)
            for k in ('name','arguments'):
                pieces.setdefault((i,k),[]).append(call.get('function',{}).get(k) or '')
            pieces.setdefault((i,'id'),[]).append(call.get('id') or '')
    if not done: raise EOFError
    for parts in pieces.values(): meter.scan(''.join(parts),tail.needles)
    cost=settle(p,usage); tail.drain(len(tail.text))
    return cost,b''.join(held)+b'data: [DONE]\n\n'
