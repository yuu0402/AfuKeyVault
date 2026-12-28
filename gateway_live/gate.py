#!/usr/bin/env python3
"""Local-only trial. Trusted parent owns stdin. No vault imports, files or environment secrets."""
import contextlib
import datetime
import hashlib
import http.client
import http.server
import json
import os
import re
from pathlib import Path
import sqlite3
import sys
import threading
import time
import uuid
from zoneinfo import ZoneInfo

HOST = '127.0.0.1'
TTL = 5
TZ = ZoneInfo('Asia/Shanghai')
ROUTES = {'/v1/chat/completions': ('openai_compatible', 'openai-completions'),
          '/v1/responses': ('openai_compatible', 'openai-responses'),
          '/v1/messages': ('anthropic', 'anthropic')}


def check(ok):
    if not ok:
        raise ValueError('invariant')


def positive(x):
    check(type(x) is int and 0 < x < 10**15)
    return x


def identity(s):
    check(re.fullmatch(r'[a-zA-Z0-9_-]{1,48}', s))
    return s


def digest(x):
    return hashlib.sha256(x.encode('ascii')).hexdigest()


def unique(pairs):
    data = dict(pairs)
    check(len(data) == len(pairs))
    return data


def parse(raw):
    return json.loads(raw.decode('utf8'), object_pairs_hook=unique,
                      parse_constant=lambda x: check(False))


def plan(rows, now):
    """One balance per billing account. Closed by default, including all free plans."""
    accounts, keys, seen = {}, {}, set()
    balances = {}
    for row in rows:
        if row.get('mine') is True and row.get('publish') is True and row.get('account'):
            amount = row.get('available_micro')
            check(balances.setdefault(row['account'],amount)==amount)
    for row in rows:
        if row.get('mine') is not True or row.get('publish') is not True:
            continue
        if row.get('owner_action') != 'manual' or row.get('kind') != 'paid_api':
            continue
        if row.get('state') != 'usable' or row.get('source') != 'official':
            continue
        if not 0 <= now - positive(row['checked_ms']) <= 300000:
            continue
        amount = row.get('available_micro')  # after reserve; integer USD millionths
        if type(amount) is not int or amount <= 0:
            continue
        account, name = identity(row['account']), identity(row['id'])
        a, ids = accounts.setdefault(account, (positive(amount), []))
        secret = row['secret']
        check(a == amount and name not in keys and secret not in seen)
        check(re.fullmatch(r'lab-[0-9a-f]{48}', secret))
        seen.add(secret)
        keys[name] = secret
        ids.append(name)
    if len(accounts) > 1:
        check(all(r.get('pool_permitted') is True for r in rows if r.get('id') in keys))
    check(len(keys) <= 40)
    weights = {}
    for value, ids in accounts.values():
        total = round(100 * value / max(v for v, _ in accounts.values()))
        total = max(total, len(ids))  # each eligible key needs a positive integer weight
        q, rem = divmod(total, len(ids))
        for i, name in enumerate(sorted(ids)):
            weights[name] = (keys[name], q + int(i < rem))
    return weights


class Ledger:
    def __init__(self, path, create=False):
        path = Path(path).absolute()
        if create:  # explicit first bootstrap only; never reset on restart
            path.touch(mode=0o600, exist_ok=False)
        check(path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077)
        self.uri = path.as_uri() + '?mode=rw'
        with self.open() as db:
            if create:
                db.execute('CREATE TABLE daily(day TEXT NOT NULL, app TEXT NOT NULL, held INTEGER NOT NULL CHECK(held>0), PRIMARY KEY(day,app))')
            check(db.execute('PRAGMA quick_check').fetchall() == [('ok',)])
            db.execute('SELECT day,app,held FROM daily LIMIT 0')

    def open(self):
        return contextlib.closing(sqlite3.connect(self.uri, uri=True, isolation_level=None, timeout=1))

    def reserve(self, app, cost, limit, total, now):
        day = datetime.datetime.fromtimestamp(now, TZ).date().isoformat()
        with self.open() as db:
            db.execute('BEGIN IMMEDIATE')
            used, mine, last = db.execute('SELECT coalesce(sum(held),0), coalesce(sum(CASE WHEN app=? THEN held END),0), (SELECT max(day) FROM daily) FROM daily WHERE day=?', (app, day)).fetchone()
            check(not last or last <= day)
            if mine + positive(cost) > positive(limit) or used + cost > positive(total):
                return False
            db.execute('INSERT INTO daily VALUES (?,?,?) ON CONFLICT(day,app) DO UPDATE SET held=held+excluded.held', (day, app, cost))
            db.commit()
            return True  # ambiguous/streamed requests keep the whole hold


class Backend:
    def __init__(self, boot):
        self.port = positive(boot['port'])
        self.admin = boot['admin']
        self.target = boot['target']
        check(re.fullmatch(r'http://127\.0\.0\.1:[1-9][0-9]{3,4}(/[a-zA-Z0-9_-]+)*', self.target))
        self.group = positive(boot['group'])
        self.prefix = 'groups/%s/' % self.group
        self.channels = boot['internal']
        self.owned = {}

    def api(self, path, method='GET', payload=None):
        with contextlib.closing(http.client.HTTPConnection(HOST, self.port, timeout=1)) as c:
            c.request(method, '/api/'+path, json.dumps(payload) if payload else None,
                      {'Content-Type':'application/json', 'Authorization':'Bearer '+self.admin,
                       'Idempotency-Key':str(uuid.uuid4())})
            r = c.getresponse()
            check(r.status == 200)
            doc = parse(r.read(1048577))
            check(doc['code'] == 0)
            return doc.get('data')

    def listing(self, path):
        d = self.api(path)
        check(len(d['items']) == d['pagination']['total_items'])
        return d['items']

    def inspect(self):
        cfg = self.api(self.prefix+'settings')
        check(cfg['enabled'] is True and cfg['connection_type']=='api_key' and not cfg['overrides'])
        check(cfg['params']=={'base_url':self.target} and cfg['proxy']['effective_mode']=='direct')
        v = self.api('settings')['values']
        check(not v['request_audit']['enabled'] and not v['affinity_enabled'] and not v['retry_count'])
        check(not v['models_dev_auto_sync_enabled'] and not v['empty_response_retry'] and not v['error_rules'])
        active = {i['id']:i for i in self.listing('access-keys') if i['status']=='active'}
        check(set(active) == {positive(t['id']) for t in self.channels.values()})
        for path, item in self.channels.items():
            channel, protocol = ROUTES[path]
            key = active[item['id']]
            check(cfg['channel_id']==channel and not key['expired'] and not key['record_request_body'])
            check(key['filters']['groups']==[self.group] and key['filters']['protocols']==[protocol])
        models = self.api(self.prefix+'models')
        check(len(models['items'])==models['total'])
        return {r['id'] for r in models['items'] if r['pricing_status']=='configured' and not r['alias_enabled']}

    def inventory(self):
        return {i['credential_id']:i for i in self.listing(self.prefix+'credentials')}

    def sync(self, wanted):
        # Only a fresh isolated group or our own in-memory inventory is accepted.
        base = self.prefix+'credentials/'
        live = self.inventory()
        check(set(live)=={i for i,_,_ in self.owned.values()})
        for name, (i, fingerprint, version) in list(self.owned.items()):
            check(live[i]['name']==name and live[i]['secret_version']==version)
            if name not in wanted or digest(wanted[name][0]) != fingerprint:
                self.api(base+str(i), 'DELETE')
                check(i not in self.inventory())
                del self.owned[name]
                del live[i]
        for name, (secret, weight) in wanted.items():
            if name not in self.owned:
                d = self.api(base+'import', 'POST', {'credentials':secret})
                check(d['credentials_added']==1 and not d['credentials_duplicated'])
                rows = self.inventory()
                i, = rows.keys()-live.keys()
                self.owned[name] = (i, digest(secret), rows[i]['secret_version'])
                live = rows
            i = self.owned[name][0]
            if live[i]['weight']!=weight or live[i]['name']!=name:
                self.api(base+str(i), 'PUT', {'name':name,'weight_manual':weight})
        rows = self.inventory()
        check(len(rows)==len(wanted))
        for name, (i, _, version) in self.owned.items():
            r = rows[i]
            check(r['name']==name and r['secret_version']==version and r['weight']==wanted[name][1])
            check(r['configured_status']=='active' and r['proxy']['effective_mode']=='direct')


class Gate:
    def __init__(self, backend, ledger):
        self.backend, self.ledger = backend, ledger
        self.lock = threading.Lock()
        self.control = threading.Lock()
        self.rev = 0
        self.until = self.wall = 0
        self.paused = True
        self.cool = 0
        self.tools = {}
        self.slots = threading.BoundedSemaphore(4)

    def close(self):
        with self.lock:
            self.until = self.wall = 0
            self.tools.clear()

    def watch(self, done):
        while not done.wait(0.2):
            with self.control:
                with self.lock:
                    expired = self.until and (time.monotonic() >= self.until or
                                              not self.wall-TTL <= time.time() < self.wall)
                if expired:
                    self.close()
                    try:
                        self.backend.sync({})
                    except Exception:
                        self.paused = True
                        print('purge_failed', file=sys.stderr, flush=True)

    def command(self, doc):
        self.close()
        if doc['op']=='stop':
            self.paused = True
            self.backend.sync({})
            return {'state':'stopped'}
        check(doc['op']=='sync' and positive(doc['rev']) > self.rev)
        self.rev = doc['rev']
        check(not self.paused or doc.get('resume') is True)
        now = int(time.time()*1000)
        stamp = positive(doc['at_ms'])
        check(0 <= now-stamp < TTL*1000)
        until = time.monotonic()+TTL-(now-stamp)/1000
        wanted = plan(doc['rows'], now)
        for row in doc['rows']:
            if row.get('id') in wanted:
                until = min(until, time.monotonic()+(row['checked_ms']+300000-now)/1000)
        models = self.backend.inspect()
        tools = {}
        for tool in doc['tools']:
            token, app = tool['sha256'], identity(tool['app'])
            check(re.fullmatch('[a-f0-9]{64}',token) and token not in tools)
            check(app not in [x['app'] for x in tools.values()])
            positive(tool['cap_micro'])
            for path, prices in tool['routes'].items():
                check(path in self.backend.channels and set(prices)<=models)
                for price in prices.values():
                    positive(price)
            tools[token] = tool
        self.total = positive(doc['total_micro'])
        self.backend.sync(wanted)
        check(self.backend.inspect()==models and time.monotonic()<until)
        with self.lock:
            self.paused = False
            if wanted and tools:
                self.tools, self.until, self.wall = tools, until, stamp/1000 + TTL
        return {'state':'ready' if self.until else 'closed','rev':self.rev,'count':len(wanted)}

    def begin(self, token, path, data, connection):
        with self.lock:
            now = time.time()
            if time.monotonic() >= self.until or not self.wall-TTL <= now < self.wall:
                return 503
            tool = self.tools.get(digest(token))
            if not tool:
                return 401
            cost = tool['routes'].get(path,{}).get(data.get('model'))
            if not cost:
                return 403
            if time.monotonic()<self.cool or not self.ledger.reserve(tool['app'],cost,tool['cap_micro'],self.total,now):
                return 429
            check(time.monotonic()<self.until and time.time()<self.wall)
            key = self.backend.channels[path]['key']
            h = {'Content-Type':'application/json'}
            if path=='/v1/messages':
                h.update({'x-api-key':key,'anthropic-version':'2023-06-01'})
            else:
                h['Authorization'] = 'Bearer '+key
            connection.request('POST',path,json.dumps(data,allow_nan=False),h)
            return 0


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reject(self, code):
        self.send_response(code)
        self.send_header('Content-Length','0')
        self.end_headers()

    def do_POST(self):
        gate = self.server.gate
        self.connection.settimeout(3)
        if self.path not in ROUTES:
            return self.reject(404)
        if not gate.slots.acquire(False):
            return self.reject(429)
        sent = False
        try:
            try:
                check(not self.headers.get('Transfer-Encoding') and not self.headers.get('Content-Encoding'))
                length, = self.headers.get_all('Content-Length')
                check(length.isdigit() and 0 < int(length) <= 65536)
                tokens = self.headers.get_all('Authorization',[])
                if self.path=='/v1/messages' and not tokens:
                    token, = self.headers.get_all('x-api-key')
                else:
                    auth, = tokens
                    check(auth.startswith('Bearer ') and not self.headers.get_all('x-api-key'))
                    token = auth[7:]
                check(token.isascii() and token)
                raw = self.rfile.read(int(length))
                check(len(raw)==int(length))
                body = parse(raw)
                check(isinstance(body.get('model'),str) and type(body.get('stream',False)) is bool)
                field = 'input' if self.path=='/v1/responses' else 'messages'
                cap = 'max_output_tokens' if field=='input' else 'max_tokens'
                check(set(body)<={'model',field,'stream',cap} and field in body and positive(body[cap])<=1024)
                if field=='input':
                    check(isinstance(body['input'],str))
                    body['store'] = False
                else:
                    messages = body['messages']
                    check(isinstance(messages,list) and 1 <= len(messages) <= 128)
                    for msg in messages:
                        check(set(msg)=={'role','content'} and msg['role'] in ('user','assistant','system'))
                        check(isinstance(msg['content'],str))
            except Exception:
                return self.reject(400)
            with contextlib.closing(http.client.HTTPConnection(HOST,gate.backend.port,timeout=2)) as c:
                denied = gate.begin(token,self.path,body,c)
                if denied:
                    return self.reject(denied)
                c.sock.settimeout(30)
                r = c.getresponse()
                if r.status==429:
                    with gate.lock:
                        wait = r.getheader('Retry-After','60')
                        gate.cool = max(gate.cool,time.monotonic()+max(60,int(wait)) if wait.isdecimal() else time.monotonic()+60)
                    return self.reject(429)
                if r.status!=200:
                    gate.close()
                    return self.reject(502)
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream' if body.get('stream') else 'application/json')
                self.end_headers()
                sent = True
                while True:
                    chunk = r.read1(16384)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except Exception:
            gate.close()
            if not sent:
                self.reject(503)
        finally:
            gate.slots.release()


class LocalServer(http.server.ThreadingHTTPServer):
    request_queue_size = 128  # reject bursts in Handler, not in the TCP backlog

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(3)
        return conn, addr


def main():
    os.umask(0o077)
    boot = parse(sys.stdin.buffer.readline())
    check(boot['mode']=='lab')
    gate = Gate(Backend(boot), Ledger(sys.argv[1], create=boot.get('create_ledger') is True))
    with LocalServer((HOST,0),Handler) as srv:
        done = threading.Event()
        watcher = threading.Thread(target=gate.watch, args=(done,), daemon=True)
        watcher.start()
        srv.gate = gate
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        print(json.dumps({'state':'closed','port':srv.server_port}),flush=True)
        try:
            for line in sys.stdin.buffer:
                try:
                    with gate.control:
                        result = gate.command(parse(line))
                except Exception:
                    gate.close()
                    gate.paused = True
                    result = {'state':'closed','error':'sync_failed'}
                print(json.dumps(result),flush=True)
        finally:
            gate.close()
            done.set()
            watcher.join()
            srv.shutdown()
            gate.backend.sync({})


if __name__=='__main__':
    try:
        main()
    except Exception:
        sys.exit(1)
