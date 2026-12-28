"""Authenticated OpenAI chat gateway. GPT-Load carries one-use tickets, never vault keys."""
import contextlib
import errno
import stat
import fcntl
import hashlib
import http.client as client
import http.server
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import socketserver
import subprocess
import tempfile
import threading
import time

import meter, daily, chatwire, native
from gate import check, parse, Backend, digest
from guard import Book
from live import Session, Refused, TARGETS

HOST='127.0.0.1'
PATH='/v1/chat/completions'
BINARY='gpt-load-macos-arm64'
SHA='f038b77047bcf0c98c1ffccb260613dfcba1349af564cb2130d1cee0d4a00241'
TAIL=ipaddress.ip_network('100.64.0.0/10')


def encode(obj): return json.dumps(obj,ensure_ascii=False,allow_nan=False).encode()


def request(c,path,body,key):
    c.request('POST',path,encode(body),{'Authorization':'Bearer '+key,'Content-Type':'application/json'})
    return c.getresponse()


def tls(api,host):
    from vault_upstream import provider_https, proxy_dns_guard
    proxy_dns_guard(host,socket.getaddrinfo)
    conn=provider_https(host,api.proxy(),time.monotonic()+300)
    try: conn.connect(); conn.sock.settimeout(300)
    except Exception:
        conn.close(); raise
    return conn


class Server(http.server.ThreadingHTTPServer):
    request_queue_size=64
    def server_bind(self):
        if self.index:
            check(ipaddress.ip_address(self.server_address[0]) in TAIL)
            self.socket.setsockopt(socket.IPPROTO_IP,25,self.index)
        else: check(self.server_address[0]==HOST)
        socketserver.TCPServer.server_bind(self)
    def verify_request(self,sock,addr):
        return ipaddress.ip_address(addr[0]) in TAIL if self.index else addr[0]==HOST
    def handle_error(self,*args): pass


class Handler(http.server.BaseHTTPRequestHandler):
    timeout=12
    sent=False
    def log_message(self,*a): pass
    def head(self,code,stream=False,wait=None):
        self.sent=True
        self.send_response_only(code)
        self.send_header('Content-Type','text/event-stream' if stream else 'application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Connection','close')
        if code>=400: self.send_header('x-should-retry','false')
        if wait: self.send_header('Retry-After',str(wait))
        for k,v in getattr(self,'route',{}).get('headers',{}).items(): self.send_header(k,v)
        self.end_headers()
    def reject(self,e):
        if not self.sent:
            # An unread small POST body can turn a legitimate 4xx/503 into TCP RST on macOS.
            if not getattr(self,'consumed',False):
                try:
                    self.connection.settimeout(.04)
                    n=min(65536,max(0,int(self.headers.get('Content-Length','0'))))
                    end=time.monotonic()+.04
                    while n and time.monotonic()<end:
                        self.connection.settimeout(max(.001,end-time.monotonic()))
                        chunk=self.rfile.read1(n)
                        if not chunk: break
                        n-=len(chunk)
                except Exception: pass
            self.head(e.code,wait=e.wait)
            self.wfile.write(encode(dict(error=dict(message=str(e),type='gateway_error',code=e.code))))
    def read(self):
        self.consumed=True
        check('Transfer-Encoding' not in self.headers and len(self.headers.get_all('Content-Length',[]))==1)
        n=int(self.headers['Content-Length']); check(0<n<=(48*1024**2 if isinstance(self,Front) else 16384))
        raw=self.rfile.read(n); check(len(raw)==n)
        return parse(raw)
    def bearer(self):
        values=self.headers.get_all('Authorization',[])
        if len(values)!=1 or not values[0].startswith('Bearer ') or not values[0].isascii(): raise Refused(401,'请核对工具钥匙。')
        return values[0][7:]
    def confirm(self,t):
        s=self.server.runtime.session
        with s.lock:
            if not s.live() or t['epoch']!=s.generation() or t.get('cancel'):
                raise Refused(503,'网关已停或授权过期。')


class Front(Handler):
    def do_GET(self):
        self.consumed=True
        try:
            if self.path!='/v1/models': raise Refused(404,'请用 /v1/models。')
            s=self.server.runtime.session
            with s.lock:
                if not s.live(): raise Refused(503,'网关未开。')
                app=s.tools.get(digest(self.bearer()))
                if not app: raise Refused(401,'请核对工具钥匙。')
                models=s.listing(app)
                summary=s.channels.summary(s,public=True)
            self.head(200); self.wfile.write(encode(dict(object='list',data=[
                dict(id=m,object='model',created=0,owned_by=v,**summary.get(m,{})) for m,v in sorted(models.items())])))
        except Refused as e: self.reject(e)
        except Exception: self.reject(Refused(503,'暂时无法列出模型。'))

    def do_POST(self):
        rt=self.server.runtime; s=rt.session
        acquired=False
        ticket=secrets.token_hex(32); t={}
        try:
            if self.path!=PATH: return native.serve(self,rt,s,t,Adapter)
            with s.lock:
                if not s.live(): raise Refused(503,'网关已停，请检查开关、授权和价表。')
                app=s.tools.get(digest(self.bearer()))
                if not app: raise Refused(401,'请核对工具钥匙。')
                t.update(app=app,epoch=s.generation())
            if not s.slots.acquire(False): return self.reject(Refused(429,'网关繁忙，请稍后重试。',1))
            acquired=True
            try:
                body=self.read()
                with s.lock: t['options']=s.channels.plan(s,body,app,self.headers.get('X-Conversation-Id',''))
                self.route=t; body=t['options'][0][0]
            except Refused: raise
            except Exception: raise Refused(400,'请检查 Chat Completions 参数、消息格式及请求大小（最多 48 MiB）。')
            if rt.embedded:
                # The Linux listener invokes the same guarded adapter without a Darwin subprocess.
                self.confirm(t)
                t['streaming']=bool(body.get('stream'))
                Adapter.dispatch(self,rt,s,t)
                t['complete']=True
                return
            with s.lock:
                self.confirm(t); s.tickets[ticket]=t
            stub=dict(model='deepseek-flash',max_tokens=body['max_tokens'],stream=body.get('stream',False),messages=[dict(role='user',content=ticket)])
            with contextlib.closing(client.HTTPConnection(HOST,rt.port,timeout=320)) as c, contextlib.ExitStack() as responses:
                r=request(c,PATH,stub,rt.internal)
                responses.callback(r.close)
                if 'error' in t: raise t['error']
                check(r.status==200 and t.get('accepted'))
                self.confirm(t)
                if stub['stream']:
                    self.head(200,True); t['streaming']=True
                    for line in r:
                        self.confirm(t)
                        if line.strip() in (b'data: [DONE]',b'data:[DONE]'):
                            check(t.get('settled')); t['complete']=True
                        self.wfile.write(line)
                    if not t.get('complete'): raise EOFError
                else:
                    raw=r.read(16777217); check(t.get('settled') and len(raw)<=16777216 and 'choices' in parse(raw))
                    self.confirm(t); self.head(200); self.wfile.write(raw)
        except Refused as e: self.reject(e)
        except Exception: self.reject(Refused(502,'转发失败，未自动重发。'))
        finally:
            if t.get('streaming') and t.get('accepted') and not t.get('complete'):
                error=dict(error=dict(message='输出中断，回答不完整，未重发；用量未知按上界记账。',type='incomplete_stream',code=502))
                with contextlib.suppress(OSError):
                    if t.get('native')=='responses':
                        self.wfile.write(meter.encode('error',dict(type='error',code='incomplete_stream',
                            message=error['error']['message'],sequence_number=t.get('next_sequence',0),param=None)))
                    elif t.get('native'): self.wfile.write(meter.encode('error',dict(error,type='error')))
                    else: self.wfile.write(b'\n\ndata: '+encode(error)+b'\n\n')
            with s.lock: t['cancel']=True; s.tickets.pop(ticket,None)
            if acquired: s.slots.release()


class Adapter(Handler):
    def do_POST(self):
        rt=self.server.runtime; s=rt.session; t=None
        try:
            check(self.path=='/afu'+PATH and secrets.compare_digest(self.bearer(),rt.placeholder))
            stub=self.read(); ticket=stub['messages'][0]['content']
            with s.lock: t=s.tickets.pop(ticket)
            check(stub['model']=='deepseek-flash')
            self.dispatch(rt,s,t)
            return
        except Refused as e: error=e
        except Exception: error=Refused(502,'上游响应不完整或网络异常，未重发，按预占上界记账。')
        if t is None: return self.reject(Refused(403,'禁止访问。'))
        t['error']=error
        if not self.sent:
            # Do not quarantine the internal placeholder for a provider-level error.
            self.head(200); self.wfile.write(encode(dict(id='rejected',object='chat.completion',model=stub['model'],choices=[dict(index=0,finish_reason='stop',message=dict(role='assistant',content='rejected'))])))

    def dispatch(self,rt,s,t):
        errors=[]
        for b,p in t['options']:
            try: return Adapter.attempt(self,rt,s,t,b,p)
            except Refused as e:
                if self.sent or t.get('accepted') or t.get('cancel'): raise
                errors.append(e)
        raise min(errors,key=lambda e:e.wait if e.wait else 10**12)

    def attempt(self,rt,s,t,b,p):
        model=b['model']; attempted=set()
        upper=p['upper']
        while True:
            self.confirm(t)
            r,rid=s.pick(t['app'],model,upper,attempted,t['epoch'],p['spec'],p); attempted.add(r['fp'])
            history_plan=None if p.get('count') else p
            code=header=None; actual=0 if r['vendor']=='bedrock' else None; ok=False; start=time.monotonic()
            t['headers']={'X-Gateway-Vendor':r['vendor'],'X-Gateway-Model':daily.wire_model(model,p['spec']),
                          'X-Gateway-Line':daily.capabilities(model,p['spec'])['line'],'X-Gateway-Reasoning':p['effort'],
                          'X-Gateway-Switched':'yes' if p.get('previous') not in (None,model) else 'no'}
            if p['cap']<256 and p['effort']!='none': t['headers']['X-Gateway-Warning']='small-max-tokens-may-only-cover-reasoning' 
            try:
                def estimate():
                    self.confirm(t); t['headers']['X-Gateway-Count']='upper-bound'; t['accepted']=True
                    self.head(200); self.wfile.write(encode(dict(input_tokens=p['context'])))
                if p.get('count') and r['vendor'] not in ('OpenAI','Anthropic'):
                    actual=0; code=200; estimate(); return
                host,prefix=TARGETS[r['vendor']]
                try: conn=rt.connect(host)
                except OSError:
                    actual=0
                    continue  # No request bytes submitted; retry only before dispatch.
                with contextlib.closing(conn) as c, contextlib.ExitStack() as responses:
                    self.confirm(t)
                    with s.lock:
                        if not s.catalog.valid(model,time.time()) or s.catalog.models[model]!=p['spec']: raise Refused(503,'价表变更或过期。')
                        check(s.rows.get(r['fp'],{}).get('binding')==r['binding'] and time.time()<r['expires'] and not s.cool(r,time.time()))
                    outbound=b.copy()
                    outbound['model']=daily.wire_model(model,p['spec'])
                    extra_keys=[]
                    if r['vendor']=='bedrock':
                        import bedrock
                        def before_post():
                            nonlocal actual, history_plan
                            with s.lock:
                                self.confirm(t)
                                current=s.rows.get(r['fp']); now=time.time()
                                check(current and current['binding']==r['binding'] and current['id']==r['id'] and
                                      model in current['models'] and current['proof']==r['proof'] and
                                      now<min(current['expires'],r['expires']) and not s.cool(current,now))
                                check(s.catalog.valid(model,now) and s.catalog.models[model]==p['spec'])
                                # The grant can outlive its evidence. Only the fixed owner probe
                                # may establish fresh evidence instead of presenting it.
                                history=p.get('history_model',model)
                                if 'probe' not in p and s.channels.state(current,history,p['spec'],now)[0]!='verified':
                                    history_plan=None  # Nothing was sent: no failure event either.
                                    raise Refused(503,'当前协议的成功记录已过期或不可用，请重新实测。')
                                actual=None  # POST may write even if the transport raises.
                        u,extra_keys=bedrock.send(c,outbound,r,p,before_post=before_post)
                    elif p.get('native'): u=native.send(c,prefix,outbound,r,p)
                    else:
                        if r['vendor'] in ('Groq','OpenAI'): outbound['max_completion_tokens']=outbound.pop('max_tokens')
                        u=request(c,prefix+'/chat/completions',outbound,r['key'])
                    # Connection-close replies may own the socket even after c.close().
                    responses.callback(u.close)
                    code=u.status
                    if p.get('count') and code in (404,405,501):
                        actual=0; code=200; estimate(); return
                    if code in (401,402,403,429) or (r['vendor']=='bedrock' and code==400):
                        header=u.getheader('Retry-After'); actual=0
                        if r['vendor']=='bedrock' and code in (400,403):
                            reason=u.read(8192).lower()
                            if code==403:
                                p['country']=b'unsupported countr' in reason; code=462
                            elif b'data retention' in reason: p['retention']=True; code=462
                        if r['vendor']=='Perplexity':
                            reason=u.read(8192).lower()
                            if code==401 and b'insufficient_quota' in reason: code=402
                            elif code==403: code=462
                            elif code==402 and b'quota' not in reason: code=460
                            elif code==429 and b'overload' in reason: code=461
                        continue
                    check(code==200)
                    try:
                        keys=[r['key'],*extra_keys]; meter.clean(u.getheaders(),meter.patterns(keys))
                        self.confirm(t)
                        if p.get('native'): actual,tail=native.receive(self,u,t,p,keys,b.get('stream'))
                        elif b.get('stream'):
                            check(u.getheader('Content-Type','').startswith('text/event-stream'))
                            t['accepted']=True; self.head(200,True)
                            def emit(data):
                                self.confirm(t); self.wfile.write(data)
                            actual,tail=chatwire.stream(u,p,emit,keys)
                            check(u.length in (None,0))
                        else:
                            length=u.length; tail=u.read(16777217)
                            check(len(tail)<=16777216 and length in (None,len(tail)))
                            actual=chatwire.ordinary(tail,p,keys)
                            tail=encode(p.pop('response'))
                        ok=bool(p.get('answered'))
                    except meter.SecretLeak:
                        s.last='响应安全校验失败，已全停；请检查后手动重开。'; s.stop(); raise
            finally: s.finish(r,rid,code,header,actual,history_plan,ok,round((time.monotonic()-start)*1000))
            self.confirm(t); t['settled']=True
            if not self.sent: t['accepted']=True; self.head(200)
            self.wfile.write(tail); return


@contextlib.contextmanager
def scratch(folder,base=Path('/private/tmp')):
    tag=hashlib.sha256(os.fsencode(folder.resolve())).hexdigest()
    prefix='afu-gw-'+tag[:20]+'-'
    name='.afu-runtime-v1'
    for old in base.glob(prefix+'*'):
        try:
            info=old.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077: continue
            fd=os.open(old/name,os.O_NOFOLLOW|os.O_RDWR|os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as f:
                mark=os.fstat(fd)
                if not stat.S_ISREG(mark.st_mode) or mark.st_uid!=os.getuid() or mark.st_nlink!=1: continue
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
                if f.read(65)==tag.encode() and os.path.samestat(info,old.lstat()): shutil.rmtree(old)
        except OSError: continue
    with tempfile.TemporaryDirectory(prefix=prefix,dir=base) as tmp:
        with (Path(tmp)/name).open('x') as f:
            fcntl.flock(f,fcntl.LOCK_EX); f.write(tag); f.flush()
            yield tmp


class Runtime(contextlib.ExitStack):
    def listen(self,host,port,handler,index=0):
        srv=Server((host,port),handler,False); srv.index=index; srv.runtime=self
        self.callback(srv.server_close); srv.server_bind(); srv.server_activate()
        threading.Thread(target=srv.serve_forever,args=(.05,),daemon=True).start()
        self.callback(srv.shutdown); return srv.server_address

    def boot(self,folder,up):
        tmp=self.enter_context(scratch(folder))
        exe=Path(tmp)/BINARY; shutil.copyfile(folder/BINARY,exe); exe.chmod(0o700)
        check(hashlib.sha256(exe.read_bytes()).hexdigest()==SHA)
        with socket.socket() as sock:
            sock.bind((HOST,0)); self.port=sock.getsockname()[1]
        admin=secrets.token_hex(32); self.placeholder='sk-'+secrets.token_hex(32)
        profile=f'''(version 1)(allow default)(deny network*)(allow network-bind network-inbound (local ip "localhost:{self.port}"))(allow network-outbound (remote ip "localhost:{up}"))(deny file-write*)(allow file-write* (subpath "{tmp}") (literal "/dev/null"))(deny file-read* (subpath "/Users"))'''
        env=dict(HOME=tmp,TMPDIR=tmp,DATA_DIR=tmp+'/data',HOST=HOST,PORT=str(self.port),AUTH_KEY=admin,MODELS_DEV_AUTO_SYNC_ENABLED='false',LOG_LEVEL='error',GRACEFUL_SHUTDOWN_TIMEOUT='1')
        proc=subprocess.Popen(['/usr/bin/sandbox-exec','-p',profile,str(exe)],env=env,cwd=tmp,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        @self.callback
        def close():
            if proc.poll() is None: proc.terminate()
            try: proc.wait(5)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        target='http://127.0.0.1:%d/afu/v1'%up
        api=Backend(dict(port=self.port,group=1,admin=admin,target=target,internal={})).api
        for _ in range(500):
            check(proc.poll() is None)
            try: api('settings'); break
            except OSError: time.sleep(.02)
        else: raise TimeoutError()
        api('access-keys/1','PUT',dict(status='disabled',record_request_body=False))
        api('settings','PUT',dict(settings=dict(retry_count=0,affinity_enabled=False,empty_response_retry=False)))
        group=api('groups','POST',dict(name='afu',channel_id='openai_compatible',connection_type='api_key',params=dict(base_url=target),models=[dict(id=m,alias='',alias_enabled=False) for m in ['deepseek-flash']],credentials=self.placeholder))
        data=api('access-keys','POST',dict(name='internal',record_request_body=False,filters=dict(groups=[group['group_id']],protocols=['openai-completions'],models=[])))
        self.internal=data['key']; return proc


def start(api,folder,address=None,index=0,port=18876,connect=tls,*,embedded=False,refresh_prices=True):
    with Runtime() as rt:
        rt.embedded=embedded
        if embedded: check(address is None and index==0)
        book=Book(folder/'gateway.db' if embedded else folder.parent/'.gateway-ledger.db')
        rt.callback(book.close)
        rt.connect=(lambda host:tls(api,host)) if connect is tls else connect
        proc=None
        if not embedded:
            up=rt.listen(HOST,0,Adapter)[1]
            proc=rt.boot(folder,up)
        addresses=[rt.listen(HOST,port,Front)]
        if address: check(index>0); addresses.append(rt.listen(address,port,Front,index))
        s=rt.session=Session(api,book,addresses); s.proc=proc; s.embedded=embedded
        if s.path.is_socket():
            st=s.path.lstat(); check(stat.S_ISSOCK(st.st_mode) and st.st_uid==os.getuid())
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(.5)
                check(sock.connect_ex(str(s.path))==errno.ECONNREFUSED and os.path.samestat(st,s.path.lstat()))
            s.path.unlink()
        rt.enter_context(s)
        import probe; probe.listen(rt)
        if refresh_prices and connect is tls: threading.Thread(target=s.catalog.run,args=(s,rt.connect),daemon=True).start()
        if not embedded:
            marker=folder/'ready'; marker.write_text(str(os.getpid())); rt.callback(marker.unlink,missing_ok=True)
        final=rt.pop_all(); rt.close=final.close
        return rt
