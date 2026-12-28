"""Exercise a real encrypted disposable service. No personal vault, cloud or vendor requests."""
import contextlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

import web
import vault_upstream as upstream
from vault_data import VaultError
if importlib.util.find_spec("cryptography"):
    import linux_vault as linux
else:
    linux = None


def request(port, path, body=None, **headers):
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as c:
        if body is not None:
            headers.setdefault("Origin", "http://127.0.0.1:%d" % port)
            headers.update({"X-KV": "1", "Content-Type": "application/json"})
        c.request("GET" if body is None else "POST", path,
                  None if body is None else json.dumps(body), headers)
        r = c.getresponse()
        return r.status, json.loads(r.read()), r.getheader("Set-Cookie")


@unittest.skipIf(linux is None, "optional Linux dependencies not installed")
class LinuxVault(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data, self.keys = Path(tmp.name)/"data", Path(tmp.name)/"keys"
        self.store = linux.open_store(self.data, self.keys, True)
        self.blob = self.store.path/"vault.bin"
        self.master = self.keys/"master.key"

    def test_snapshot_and_isolated_restore(self):
        import hashlib, vault_recovery as recovery
        from vault_data import Store
        from secret_items import edit
        from tg_status import quota_reader
        path = self.data.resolve()/'copy.afu'
        target = self.data.resolve()/'isolated'
        self.store.path = self.store.path.resolve()
        with self.store.locked() as fd:
            vid, state = self.store.load(fd)
            row = edit(state, dict(kind='ssh',api_key='fixture-text-not-a-key',label='test'))
            row.update(allow_ai=True,cli_grant={'fixture':'old'})
            state.update(devices={'old':{}}, gateway_control=dict(enabled=True, auto_official=True),
                         tools={'test':'old'})
            self.store.save(fd,vid,state)
        before = self.blob.read_bytes()
        sha = recovery.snapshot(self.store,path)
        self.assertEqual(sha, hashlib.sha256(before).hexdigest())
        self.assertEqual(path.read_bytes(), before)
        self.assertNotIn(b'fixture-text-not-a-key',before)
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertEqual(recovery.restore(path,self.store.codec,sha,target),1)
        copy = Store(target,self.store.codec)
        with copy.locked() as fd:
            ident, restored = copy.load(fd)
        self.assertEqual(vid,ident)
        self.assertEqual(restored['devices'],{})
        self.assertNotIn('tools',restored)
        self.assertFalse(any(restored['gateway_control'].values()))
        out = restored['secrets'][row['id']]
        self.assertTrue(out['secret'] == row['secret'])
        self.assertFalse(out['allow_ai'])
        self.assertTrue(out['paused'])
        self.assertNotIn('cli_grant',out)
        self.assertEqual(quota_reader(copy)()['total'],0)
        self.assertEqual(self.blob.read_bytes(),before)
        with self.assertRaises(FileExistsError):
            recovery.restore(path,self.store.codec,sha,target)
        with self.assertRaises(FileExistsError):
            recovery.snapshot(self.store,path)

    def test_mixed_snapshot_retry_and_report(self):
        import vault_recovery as recovery, v5_state as vs
        import tg_status, secret_items
        from vault_data import item_from_record, Store, PublicFields
        from asset_types import quota_counts
        self.store.path = self.store.path.resolve()
        with self.store.locked() as fd:
            vid, state = self.store.load(fd)
            key = item_from_record(dict(provider='other',label='Demo',base_url='https://api.deepseek.com',
                                        api_key='disposable-fixture-test'))
            acct = item_from_record(dict(kind='account',provider='other',label='Demo account'))
            state['items'] = {row['id']:row for row in (key,acct)}
            vs.upgrade(state)
            key.update(allow_ai=True,watch=True,quota=dict(state='available',display='summary'))
            key['quota_v5'].update(state='available',remaining=7,unit='CNY',checked_at=vs.now(),vendor='deepseek')
            secret_items.edit(state,dict(kind='ssh',api_key='synthetic-only-ssh'))
            secret_items.edit(state,dict(kind='password',api_key='synthetic-only-password'))
            self.store.save(fd,vid,state)
        cc = {name:dict(item_id=None) for name in ('claude','codex')}
        view = vs.item_view(key,cc,PublicFields([key]))
        self.assertEqual(tg_status.quota_reader(self.store)(),quota_counts([view]))
        self.assertEqual(quota_counts([view])['positive'],1)
        path = self.data.resolve()/'mixed.afu'
        sha = recovery.snapshot(self.store,path)
        failed = self.data.resolve()/'incomplete'
        def unavailable(action, ident, payload):
            if action == 'seal':
                raise VaultError('fixture')
            return self.store.codec(action,ident,payload)
        with self.assertRaises(VaultError):
            recovery.restore(path,unavailable,sha,failed)
        self.assertFalse((failed/'vault.bin').exists())
        with self.assertRaises(FileExistsError):
            recovery.restore(path,self.store.codec,sha,failed)
        new = self.data.resolve()/'retry'
        self.assertEqual(recovery.restore(path,self.store.codec,sha,new),4)
        store = Store(new,self.store.codec)
        with store.locked() as fd:
            _, restored = store.load(fd)
        for table in ('items','secrets'):
            self.assertEqual(set(restored[table]),set(state[table]))
            for ident, row in restored[table].items():
                old = state[table][ident]
                self.assertEqual(row['kind'],old['kind'])
                self.assertTrue(row.get('secret')==old.get('secret') and row.get('key')==old.get('key'))
                self.assertTrue(row['paused'] and not row['allow_ai'] and not row['watch'])
        self.assertEqual(path.read_bytes(),self.blob.read_bytes())

    def test_snapshot_wrong_key_tampering_and_permissions(self):
        import hashlib, vault_recovery as recovery
        self.store.path = self.store.path.resolve()
        path = self.data.resolve()/'sample.afu'
        target = self.data.resolve()/'isolated'
        sha = recovery.snapshot(self.store,path)
        other = linux.open_store(self.data.parent/'other', self.data.parent/'otherkey',True)
        with self.assertRaises(VaultError):
            recovery.restore(path,other.codec,sha,target)
        with self.assertRaises(VaultError):
            recovery.restore(path,self.store.codec,'0'*64,target)
        path.chmod(0o644)
        with self.assertRaises(VaultError):
            recovery.verified(path,self.store.codec,sha)
        path.chmod(0o600)
        link = path.with_name('link')
        link.symlink_to(path)
        with self.assertRaises(OSError):
            recovery.verified(link,self.store.codec,sha)
        altered = bytearray(path.read_bytes())
        altered[-1] ^= 1
        path.write_bytes(altered)
        with self.assertRaises(VaultError):
            recovery.restore(path,self.store.codec,hashlib.sha256(altered).hexdigest(),target)
        self.assertFalse(target.exists())
        with self.assertRaises(VaultError):
            recovery.snapshot(self.store,self.store.path/'snapshot.afu')

    def test_roundtrip(self):
        self.assertEqual(self.master.stat().st_mode & 0o777, 0o600)
        for _ in range(2):
            with self.store.locked() as fd:
                vid, state = self.store.load(fd)
                state["fixture"] = "synthetic-private-value"
                before = self.blob.read_bytes()
                self.store.save(fd, vid, state)
                self.assertNotEqual(before, self.blob.read_bytes())
                self.assertNotIn(b"synthetic-private-value", self.blob.read_bytes())
        store = linux.open_store(self.data, self.keys, True)
        with store.locked() as fd:
            self.assertEqual(store.load(fd)[1]["fixture"], state["fixture"])

    def test_key_missing_wrong_or_public(self):
        blob = self.blob.read_bytes()
        self.master.chmod(0o644)
        with self.assertRaises(VaultError):
            linux.open_store(self.data, self.keys)
        self.master.chmod(0o600)
        self.master.write_bytes(os.urandom(32))
        with self.assertRaises(VaultError):
            linux.open_store(self.data, self.keys, True)
        self.master.unlink()
        with self.assertRaises(OSError):
            linux.open_store(self.data, self.keys, True)
        self.assertFalse(self.master.exists())
        self.assertEqual(self.blob.read_bytes(), blob)

    def test_incomplete_or_overlapping(self):
        with self.assertRaises(VaultError):
            linux.open_store(self.data, self.data, True)
        self.blob.unlink()
        with self.assertRaises(OSError):
            linux.open_store(self.data, self.keys, True)
        self.assertFalse(self.blob.exists())

    def test_binding(self):
        raw = bytearray(self.blob.read_bytes())
        for i in (4, -1):
            other = raw.copy()
            other[i] = (ord("a") if raw[i] != ord("a") else ord("b"))
            self.blob.write_bytes(other)
            with self.assertRaises(VaultError):
                linux.open_store(self.data, self.keys, True)
            self.assertEqual(self.blob.read_bytes(), other)

    def test_policy(self):
        self.assertIs(linux.service(self.store).proxy(), upstream.DIRECT_HTTPS)
        for bad in ("http://example.ts.net", "https://x.y.ts.net/", "https://x.y.ts.net.evil", "https://x@y.ts.net"):
            with self.assertRaises(VaultError):
                linux.private_url(bad)
        for ip in ("127.0.0.1", "169.254.169.254", "10.0.0.1", "100.64.0.1"):
            answer = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443))]
            with patch.object(socket, "getaddrinfo", return_value=answer), self.assertRaises(ValueError):
                upstream.provider_https("test.invalid", upstream.DIRECT_HTTPS, time.monotonic()+10)
        with patch.object(upstream, "DiodosHTTPS") as proxy:
            upstream.provider_https("test.invalid", 7890, 0)
            proxy.assert_called_once_with("test.invalid", 7890, 0)

    def test_web_and_gateway(self):
        with linux.running(self.store, 0, gateway_port=0, refresh_prices=False) as srv:
            port = srv.server_port
            self.assertEqual(srv.server_address[0], "127.0.0.1")
            self.assertEqual(request(port, "/api/overview")[0], 401)
            self.assertEqual(request(port, "/api/overview", Host="unknown.invalid")[0], 403)
            code = dict(code=web.new_code(self.data, short=True))
            self.assertEqual(request(port, "/api/login", code, Origin="https://other.invalid")[0], 403)
            status, reply, cookie = request(port, "/api/login", code)
            self.assertEqual(status, 200)
            self.assertIsNone(cookie)
            self.assertEqual(request(port, "/api/login", code)[0], 401)
            auth = {"X-KV-Session": reply["token"]}
            status, data, _ = request(port, "/api/overview", **auth)
            self.assertEqual(status, 200)
            self.assertIn("items", data)
            self.assertEqual(request(port, "/api/pair", {}, **auth)[0], 409)
            status, owner, _ = request(port, "/v5/gateway/status", **auth)
            self.assertEqual(status, 200)
            self.assertIsNone(owner['route_health'])
            self.assertEqual(len(owner['ledger_week']), 7)
            self.assertTrue(all(not row for row in owner['ledger_week'].values()))
            gw = self.store.gateway_session
            self.assertFalse(gw.live())
            self.assertTrue(gw.embedded)
            self.assertEqual(gw.addresses[0][0], "127.0.0.1")
            self.assertEqual(request(gw.port, "/v1/models")[0], 503)
            self.assertEqual(request(port, "/api/logout", {}, **auth)[0], 200)
            self.assertEqual(request(port, "/api/overview", **auth)[0], 401)
        self.assertFalse((self.store.path/"gw.stop").exists())

    def test_profile_restart(self):
        ids = {}
        def auth(srv):
            status, reply, _ = request(srv.server_port, "/api/login", dict(code=web.new_code(self.data)))
            self.assertEqual(status, 200)
            return {"X-KV-Session": reply["token"]}

        with linux.running(self.store, 0) as srv:
            headers = auth(srv)
            for kind in ('ssh', 'nezha', 'quark_cookie', 'drive115_cookie'):
                body = dict(kind=kind, api_key='fixture-only-'+kind)
                if kind == 'nezha':
                    body['base_url'] = 'https://panel.example.invalid'
                if kind == 'ssh':
                    body.update(username='fixture', fields=dict(host='host.invalid', panel='test', node_id='9'))
                status, reply, _ = request(srv.server_port, '/api/do', dict(path='/v2/items', body=body), **headers)
                self.assertEqual(status, 200, reply)
                self.assertNotIn('fixture-only-', json.dumps(reply))
                ids[reply['item']['id']] = kind
        self.assertNotIn(b'fixture-only-', self.blob.read_bytes())
        with linux.running(linux.open_store(self.data, self.keys), 0) as srv:
            headers = auth(srv)
            status, overview, _ = request(srv.server_port, '/api/overview', **headers)
            self.assertEqual(status, 200)
            self.assertNotIn('fixture-only-', json.dumps(overview))
            self.assertEqual({i['id']:i['kind'] for i in overview['items']}, ids)
            for ident, kind in ids.items():
                status, reply, _ = request(srv.server_port, '/api/reveal', dict(id=ident, action='show'), **headers)
                self.assertEqual(status, 200)
                self.assertTrue(reply['api_key'] == 'fixture-only-'+kind)

    def test_web_crud_across_restart(self):
        def signin(srv):
            status, reply, _ = request(srv.server_port, "/api/login", dict(code=web.new_code(self.data)))
            self.assertEqual(status, 200)
            return {"X-KV-Session": reply["token"]}

        value = "a disposable note for a round trip"
        with linux.running(self.store, 0) as srv:
            auth = signin(srv)
            create = dict(path="/v2/items", body=dict(kind="note", label="Test note", note=value))
            status, reply, _ = request(srv.server_port, "/api/do", create, **auth)
            self.assertEqual(status, 200)
            ident = reply["item"]["id"]
            self.assertNotIn(value, json.dumps(reply))
            self.assertNotIn(value.encode(), self.blob.read_bytes())
            change = dict(path="/v2/items/"+ident+"/update", body={"label":"Renamed note"})
            self.assertEqual(request(srv.server_port, "/api/do", change, **auth)[0], 200)
        reopened = linux.open_store(self.data, self.keys)
        with linux.running(reopened, 0) as srv:
            auth = signin(srv)
            port = srv.server_port
            status, overview, _ = request(port, "/api/overview", **auth)
            self.assertEqual(status, 200)
            self.assertTrue(any(x["id"] == ident and x["label"] == "Renamed note" for x in overview["items"]))
            self.assertNotIn(value, json.dumps(overview))
            status, reply, _ = request(port, "/api/reveal", dict(id=ident, action="show"), **auth)
            self.assertEqual(status, 200)
            self.assertTrue(reply["api_key"] == value)
            delete = dict(path="/v2/items/"+ident+"/delete", body={"confirm":ident})
            self.assertEqual(request(port, "/api/do", delete, **auth)[0], 200)
            self.assertNotIn(ident, [x["id"] for x in request(port, "/api/overview", **auth)[1]["items"]])

    def test_ssh_forward_host_and_origin(self):
        with linux.running(self.store, 0) as srv:
            port = srv.server_port
            host = "127.0.0.1:18878"
            body = dict(code=web.new_code(self.data, short=True))
            self.assertEqual(request(port, "/api/login", body, Host=host)[0], 403)
            self.assertEqual(request(port, "/api/login", body, Host="127.0.0.1:18879")[0], 403)
            status, reply, _ = request(port, "/api/login", body, Host=host, Origin="http://"+host)
            self.assertEqual(status, 200)
            self.assertEqual(request(port, "/api/overview", Host=host, **{"X-KV-Session":reply["token"]})[0], 200)

    def test_secure_cookie(self):
        host = "vault.example.ts.net"
        url = "https://" + host
        with linux.running(self.store, 0, url) as srv:
            port = srv.server_port
            body = dict(code=web.new_code(self.data))
            status, reply, cookie = request(port, "/api/login", body, Host=host, Origin=url)
            self.assertEqual(status, 200)
            self.assertNotIn("token", reply)
            for flag in ("HttpOnly", "Secure", "SameSite=Strict"):
                self.assertTrue(flag in cookie)
            auth = dict(Host=host, Cookie=cookie.split(";")[0], Origin=url)
            self.assertEqual(request(port, "/api/overview", **auth)[0], 200)
            if importlib.util.find_spec("segno"):
                status, response, _ = request(port, "/api/pair", {}, **auth)
                self.assertEqual(status, 200)
                self.assertTrue(response["qr"].startswith("data:image/png;base64,"))
