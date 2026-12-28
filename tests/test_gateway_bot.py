"""Synthetic, loopback-only data plane and optional Telegram monitor checks."""
import contextlib
import http.client
import http.server
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tg_status as tg
from test_linux import linux, request, web


def message(text='/status'):
    return {'update_id': 17, 'message': {'text': text, 'date': int(time.time()),
            'chat': {'type': 'private', 'id': 42}, 'from': {'id': 42, 'is_bot': False}}}


class MonitorTests(unittest.TestCase):
    def test_private_file(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)/'telegram.json'
            token = '12345:'+'x'*35
            p.write_text(json.dumps(dict(token=token, user_id=42)))
            p.chmod(0o600)
            self.assertEqual(tg.config(p), (token, 42, None))
            link = p.with_name('link')
            link.symlink_to(p)
            with self.assertRaises(OSError):
                tg.config(link)
            p.chmod(0o644)
            with self.assertRaises(ValueError):
                tg.config(p)
            api = SimpleNamespace()
            tg.start(api, Path(folder))
            self.assertEqual(tg.state(api), 'invalid')

    def test_only_owner_direct_commands(self):
        now = time.time()
        self.assertEqual(tg.command(message(), 42, now+1), '/status')
        for change in [{'chat': {'id': 42, 'type': 'group'}}, {'from': {'id': 99}},
                       {'date': now-180}, {'forward_origin': {'type': 'user'}},
                       {'text': '/status extra'}, {'text': '/stop'}, {'text': 'private text'}]:
            update = message()
            update['message'].update(change)
            self.assertIsNone(tg.command(update, 42, now+1))

    def test_poll_and_no_echo(self):
        m = tg.Monitor('fixture', 42, None, threading.Event())
        with patch.object(tg, 'call', side_effect=[[message()], {}, [message()], []]) as call:
            m.step()
            m.step()
            m.step()
            self.assertEqual(call.call_count, 4)
            self.assertEqual(call.call_args.args[2]['offset'], 18)
            payload = call.call_args_list[1].args[2]
            self.assertEqual(payload['chat_id'], 42)
            self.assertTrue(payload['protect_content'])
            self.assertIn('未启用', payload['text'])
            self.assertEqual(m.state, 'online')

    def test_budget_alert_redacted_once(self):
        row = dict(pool='USD', actual=700, estimated=90, held=0, vendor='private', app='private')
        report = dict(today=[row], pending=0)
        s = SimpleNamespace(live=lambda: True, tools={'private':'private'}, lock=threading.RLock(),
                            limits={'USD':dict(total_limit=1000)},book=SimpleNamespace(report=lambda _:report))
        m = tg.Monitor('fixture', 42, s, threading.Event())
        with patch.object(tg, 'call', return_value=[]) as call:
            m.step()
            row.update(held=10)
            m.step()
            m.step()
            sends = [c.args[2]['text'] for c in call.call_args_list if c.args[1]=='sendMessage']
            self.assertEqual(len(sends), 1)
            self.assertIn('80%', sends[0])
            self.assertNotIn('private', str(tg.snapshot(s)))
            self.assertIn('预占 0.000010', tg.snapshot(s)[2])

    def test_retry_stop(self):
        stop = threading.Event()
        m = tg.Monitor('fixture', 42, None, stop)
        with patch.object(tg, 'call', side_effect=tg.Failure(429, 37)), patch.object(stop, 'wait', side_effect=lambda _: stop.set()) as wait:
            m.run()
            wait.assert_called_once_with(37)
            self.assertEqual(m.state, 'limited')

    def test_transport(self):
        with patch('http.client.HTTPSConnection') as connect:
            c = connect.return_value
            r = c.getresponse.return_value
            r.status = 200
            r.read.return_value = b'{"ok":true,"result":[]}'
            self.assertEqual(tg.call('fixture','getUpdates',{}), [])
            connect.assert_called_once_with('api.telegram.org', timeout=35)
            self.assertEqual(c.request.call_args.args[:2], ('POST','/botfixture/getUpdates'))
            c.close.assert_called_once()


class Vendor(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.seen.append(body['model'])
        stream = body.get('stream')
        choice = dict(index=0, finish_reason='stop')
        choice['delta' if stream else 'message'] = dict(role='assistant', content='hello')
        obj = dict(id='fixture', object='chat.completion.chunk' if stream else 'chat.completion',
                   model=body['model'], choices=[choice],
                   usage=dict(prompt_tokens=2, completion_tokens=1, total_tokens=3))
        data = json.dumps(obj).encode()
        if stream:
            data = b'data: '+data+b'\n\n'
            if not self.server.truncate:
                data += b'data: [DONE]\n\n'
        self.send_response(self.server.codes.pop(0))
        self.send_header('Content-Type','text/event-stream' if stream else 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipIf(linux is None, 'requires Linux package dependencies')
class DataPlane(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)/'data'
        self.store = linux.open_store(data, Path(tmp.name)/'keys', True)
        f = linux.gateway()
        rt = f.Runtime()
        self.addCleanup(rt.close)
        self.peer = http.server.HTTPServer(('127.0.0.1',0),Vendor)
        self.peer.seen, self.peer.codes, self.peer.truncate = [], [200], False
        self.addCleanup(self.peer.server_close)
        threading.Thread(target=self.peer.serve_forever,args=(.03,),daemon=True).start()
        self.addCleanup(self.peer.shutdown)
        rt.connect = lambda host: http.client.HTTPConnection(*self.peer.server_address, timeout=3)
        rt.embedded = True
        api = SimpleNamespace(store=self.store, send=None)
        book = f.Book(data/'gateway.db')
        rt.callback(book.close)
        self.addr = rt.listen('127.0.0.1',0,f.Front)
        self.s = s = rt.session = f.Session(api, book, [self.addr])
        # Establish an in-memory grant solely in this disposable fixture.
        with book.db as db:
            db.execute('UPDATE control SET stopped=0')
        s.embedded = True
        s.until = time.monotonic()+60
        s.tools[f.digest('toy-client')] = 'demo'
        s.running.set()
        self.model = 'deepseek-flash'
        s.catalog.checked['deepseek'] = time.time()-10
        self.add_line('a')
        self.auth = {'Authorization':'Bearer toy-client'}
        self.body = dict(model='auto', max_tokens=32, messages=[dict(role='user',content='hi')])

    def add_line(self, label):
        now = time.time()
        row = dict(vendor='deepseek', fp=label, account=label, id=label, key='synthetic-fixture-'+label,
                   money=90000000, expires=now+300, binding='demo', models=[self.model])
        self.s.rows[label] = row
        self.s.channels.save(row,self.model,[now,'ok',35,0])

    def chat(self):
        return request(self.addr[1], '/v1/chat/completions', self.body, **self.auth)

    def test_owner_status_only_reports_connection(self):
        with linux.running(self.store, 0) as srv:
            port = srv.server_port
            api = srv.api
            api.telegram = SimpleNamespace(state='online', token='not-for-the-browser', user=42)
            self.assertNotEqual(request(port, '/v5/gateway/status')[0], 200)
            code = dict(code=web.new_code(self.store.path.parent, short=True))
            status, data, _ = request(port, '/api/login', code)
            self.assertEqual(status, 200)
            auth = {'X-KV-Session':data['token']}
            status, doc, _ = request(port, '/v5/gateway/status', **auth)
            self.assertEqual(status, 200)
            self.assertEqual(doc['telegram'], 'online')
            self.assertNotIn('not-for-the-browser', json.dumps(doc))

    def test_listing_and_forward(self):
        port = self.addr[1]
        self.assertEqual(request(port,'/v1/models')[0],401)
        code, reply, _ = request(port,'/v1/models',**self.auth)
        self.assertEqual(code,200)
        self.assertIn('auto',[x['id'] for x in reply['data']])
        self.assertNotIn('entry_id',json.dumps(reply))
        self.assertEqual(self.peer.seen, [])
        self.assertEqual(self.s.book.report(time.time())['today'], [])
        code, reply, _ = self.chat()
        self.assertEqual(code,200,reply)
        self.assertEqual(reply['choices'][0]['message']['content'],'hello')
        self.assertEqual(len(self.peer.seen),1)
        self.assertIn('CNY 已计量 0.000012',tg.snapshot(self.s)[2])
        self.s.stop()
        self.assertEqual(self.chat()[0],503)
        self.assertEqual(len(self.peer.seen),1)

    def test_budget_and_expired_proof(self):
        self.s.limits['CNY:deepseek']['total_limit'] = 1
        self.assertEqual(self.chat()[0],429)
        self.s.rows['a']['expires'] = 0
        self.assertEqual(self.chat()[0],503)
        self.assertFalse(self.peer.seen)

    def test_limit_failover(self):
        self.add_line('b')
        self.peer.codes = [429,200]
        code, reply, _ = self.chat()
        self.assertEqual(code,200,reply)
        self.assertEqual(len(self.peer.seen),2)
        report = self.s.book.report(time.time())
        self.assertEqual(report['pending'],0)
        self.assertEqual(report['today'][0]['actual'],12)
        self.assertEqual(sum(bool(self.s.cool(r,time.time())) for r in self.s.rows.values()),1)

    def stream(self):
        with contextlib.closing(http.client.HTTPConnection(*self.addr,timeout=5)) as c:
            c.request('POST','/v1/chat/completions',json.dumps(dict(self.body,stream=True)), self.auth)
            r = c.getresponse()
            raw = r.read()
            self.assertEqual(r.status,200,raw)
            return raw

    def test_stream(self):
        raw = self.stream()
        self.assertIn(b'hello',raw)
        self.assertIn(b'[DONE]',raw)
        self.assertEqual(self.s.book.report(time.time())['today'][0]['actual'],12)

    def test_interrupted_stream(self):
        self.peer.truncate = True
        raw = self.stream()
        self.assertIn(b'incomplete_stream',raw)
        self.assertNotIn(b'[DONE]',raw)
        self.assertEqual(len(self.peer.seen),1)
        self.assertGreater(self.s.book.report(time.time())['today'][0]['estimated'],0)
