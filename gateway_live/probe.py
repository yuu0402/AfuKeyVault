"""Owner-local, two-step, fixed-payload probes. No vendor secrets on the control socket."""
import argparse, getpass, hashlib, io, json, os, socket, socketserver, stat, threading, time
from pathlib import Path
from types import SimpleNamespace

CAP=500000


def execute(rt,cmd):
    import channels, daily, forward
    from gate import digest, check
    s=rt.session
    class Runner(forward.Adapter):
        def __init__(self):
            self.server=SimpleNamespace(runtime=rt); self.wfile=io.BytesIO(); self.sent=False
        def head(self,*a): self.sent=True
    auth=digest(cmd['tool']); usd=cmd.get('usd') is True
    with s.lock:
        app=s.tools.get(auth); check(app and s.live()); epoch=s.generation()
        db=s.book.db
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS probe_total(id INTEGER PRIMARY KEY, used INTEGER NOT NULL)')
            db.execute('INSERT OR IGNORE INTO probe_total VALUES(1,0)')
        used=db.execute('SELECT used FROM probe_total WHERE id=1').fetchone()[0]
        eligible={'pending','expired','failed'}
        if cmd.get('retry_access') is True: eligible.update(('tier','permission'))
        rows=[]; now=time.time(); total=0; skipped=0; candidates=0
        import native
        fmt=cmd.get('format','chat'); check(fmt in ('messages','responses','chat'))
        for m in sorted(channels.MAIN|set(daily.NATIVE_ONLY)):
            if cmd.get('model') and m!=cmd['model']: continue
            sp=s.catalog.models.get(m)
            if not sp or not s.catalog.valid(m,now): continue
            if sp[0]!='deepseek' and not usd: continue
            if fmt=='chat' and m in daily.NATIVE_ONLY or fmt!='chat' and fmt not in native.formats(sp): continue
            for r in sorted(s.rows.values(),key=lambda r:r['fp']):
                if r['expires']<=now or s.cool(r,now) or not channels.fits(r,m,sp): continue
                if s.channels.state(r,m if fmt=='chat' else m+'@'+fmt,sp,now)[0] not in eligible: continue
                b=dict(model=m,max_tokens=64,messages=[dict(role='user',content='Reply OK')])
                if daily.capabilities(m,sp)['reasoning_efforts']: b['reasoning_effort']='low'
                try:
                    if fmt=='chat': p=daily.quote(b,s.catalog,now)
                    else:
                        tiny=m in native.VISION or m.endswith('gpt-6.3-astra') or m.split('/')[-1] in daily.CLAUDE
                        out=128 if tiny else 256
                        if fmt=='messages': b=dict(model=m,max_tokens=out,thinking={'type':'adaptive'},messages=b['messages'])
                        else: b=dict(model=m,max_output_tokens=out,input='Reply OK',reasoning={'effort':'low'},store=False)
                        p=native.quote(b,s.catalog,now,fmt)
                        if tiny:
                            # Fixed eight-byte prompt only; no history, system, tools or uploads.
                            import guard
                            check(len(json.dumps(b))<=512)
                            p['context']=640
                            p['upper']=guard.price(p,640,p['cap'])+p['fee']
                except daily.Refused: continue
                amt=p['upper']*(1 if sp[0]=='deepseek' else 20); candidates+=1
                if used+total+amt>CAP: skipped+=1; continue
                total+=amt; p['probe']=r['fp']; rows.append((amt,b,p))
        plan=hashlib.sha256(repr((auth,epoch,used,cmd.get('retry_access') is True,rows)).encode()).hexdigest()
        result=dict(count=len(rows),skipped_cap=skipped,upper_micro_cny=total,used_micro_cny=used,plan=plan)
        if not cmd.get('run'): return result
        check(cmd['run']==plan and s.slots.acquire(False))
    try:
        result.update(sent_attempts=0,verified=0)
        for amt,b,p in rows:
            with s.lock:
                if not s.live() or s.generation()!=epoch or s.tools.get(auth)!=app: break
                with db:
                    if not db.execute('UPDATE probe_total SET used=used+? WHERE id=1 AND used+?<=?',(amt,amt,CAP)).rowcount: break
            result['sent_attempts']+=1
            try: Runner().dispatch(rt,s,dict(options=[(b,p)],app=app,epoch=epoch))
            except Exception: continue
            if p.get('answered'): result['verified']+=1
        return result
    finally: s.slots.release()


def listen(rt):
    path=rt.session.path.with_name('gw.probe')
    if path.is_socket():
        info=path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid(): raise ValueError('unsafe control path')
        with socket.socket(socket.AF_UNIX) as test:
            import errno
            test.settimeout(.2)
            if test.connect_ex(str(path))!=errno.ECONNREFUSED or not os.path.samestat(info,path.lstat()): raise ValueError('busy')
        path.unlink()
    class Local(socketserver.StreamRequestHandler):
        timeout=3
        def handle(self):
            try: reply=execute(rt,json.loads(self.rfile.readline(1024)))
            except Exception: reply={'error':'全停、未授权、计划变化或忙，请重新预览。'}
            try: self.wfile.write(json.dumps(reply).encode()+b'\n')
            except OSError: pass
    srv=socketserver.UnixStreamServer(str(path),Local); info=path.lstat()
    def clean():
        if path.exists() and os.path.samestat(info,path.lstat()): path.unlink()
    rt.callback(clean); rt.callback(srv.server_close); path.chmod(0o600)
    threading.Thread(target=srv.serve_forever,args=(.05,),daemon=True).start(); rt.callback(srv.shutdown)


def query(path,token,run=None,usd=False,retry_access=False,fmt='chat',model=None):
    info=path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077: raise ValueError('unsafe socket')
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(600); c.connect(str(path))
        c.sendall(json.dumps(dict(tool=token,run=run,usd=usd,retry_access=retry_access,format=fmt,model=model)).encode()+b'\n')
        with c.makefile('rb') as f: return json.loads(f.readline(4096))


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--retry-access',action='store_true'); parser.add_argument('--run'); parser.add_argument('--guaranteed-usd-under-20',action='store_true')
    parser.add_argument('--format',choices=['chat','messages','responses'],default='chat')
    parser.add_argument('--model')
    args=parser.parse_args(); path=Path.home()/'Library/Application Support/local.afukeyvault.web/vault/gw.probe'
    print(json.dumps(query(path,getpass.getpass('工具钥匙：'),args.run,args.guaranteed_usd_under_20,args.retry_access,args.format,args.model),ensure_ascii=False))
