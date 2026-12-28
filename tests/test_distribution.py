"""Exercise the real web handler on a random loopback port using only temporary storage."""
from pathlib import Path
import hashlib
import http.client
import json
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import production, web, relay_bridge, mcp_server

class Distribution(unittest.TestCase):
    def test_web(self):
        with tempfile.TemporaryDirectory() as d:
            stub = SimpleNamespace(journal=Mock())
            srv = web.start(stub, folder=d, port=0)
            self.assertIsNotNone(srv)
            try:
                for method,path,expected in [('GET','/',200),('GET','/app.js',200),('GET','/manifest.webmanifest',200),
                                             ('GET','/api/overview',401),('POST','/api/overview',403)]:
                    c = http.client.HTTPConnection(*srv.server_address,timeout=4)
                    try:
                        c.request(method,path)
                        response = c.getresponse()
                        data = response.read()
                        self.assertEqual(response.status,expected)
                        if expected==200:
                            self.assertEqual(data,(web.ROOT/'web'/web.FILES[path][0]).read_bytes())
                        if expected==403:
                            self.assertEqual(json.loads(data)['error'],'invalid_origin')
                    finally:
                        c.close()
            finally:
                srv.shutdown()
                srv.server_close()
    def test_components(self):
        root=Path(__file__).resolve().parents[1]
        self.assertEqual(web.ROOT,root)
        self.assertEqual(web.APP,production.APP)
        self.assertEqual(mcp_server.FOLDER,web.APP)
        self.assertEqual(web.APP.name,'local.afukeyvault.web')
        self.assertTrue((root/'tools/启动.py').is_file())
        r=root/'relay_engine'
        parts=[(str(p.relative_to(r)),hashlib.sha256(p.read_bytes()).hexdigest()) for p in sorted(r.rglob('*')) if p.is_file()]
        self.assertEqual(hashlib.sha256(json.dumps(parts).encode()).hexdigest(),relay_bridge.TREE)
        sys.path.insert(0,str(root/'gateway_live'))
        try:
            import forward
            self.assertEqual(len(forward.SHA),64)
            self.assertIn(forward.SHA,(root/'tools/gateway.sh').read_text())
        finally:
            sys.path.pop(0)
