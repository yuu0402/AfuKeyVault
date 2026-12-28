"""Loopback checks for gateway retries, reservations and settlement."""
import http.client
import json
import time
import unittest
from contextlib import closing

import test_gateway_bot as fixtures


class NoUsageVendor(fixtures.Vendor):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.seen.append(body['model'])
        data = json.dumps(dict(
            id='fixture', object='chat.completion', model=body['model'],
            choices=[dict(index=0, finish_reason='stop',
                          message=dict(role='assistant', content='hello'))],
        )).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipIf(fixtures.linux is None, 'requires Linux package dependencies')
class GatewayResilience(unittest.TestCase):
    def setUp(self):
        # Compose the fixture without inheriting its test methods.
        self.plane = fixtures.DataPlane()
        self.addCleanup(self.plane.doCleanups)
        self.plane.setUp()
        self.peer = self.plane.peer
        self.book = self.plane.s.book

    def assert_single_estimate(self):
        rows = self.book.db.execute('SELECT phase, amount, upper FROM cost').fetchall()
        self.assertEqual(len(rows), 1, rows)
        phase, amount, upper = rows[0]
        self.assertGreater(upper, 0)
        self.assertEqual((phase, amount), ('estimated', upper))

    def test_503_after_post_never_replays_on_spare_line(self):
        self.plane.add_line('b')
        self.peer.codes = [503, 200]
        with closing(http.client.HTTPConnection(*self.plane.addr, timeout=5)) as client:
            client.request('POST', '/v1/chat/completions',
                           json.dumps(self.plane.body), self.plane.auth)
            response = client.getresponse()
            reply = json.loads(response.read())
            self.assertEqual(response.status, 502, reply)
            self.assertEqual(response.getheader('x-should-retry'), 'false')
        self.assertEqual(len(self.peer.seen), 1)
        self.assertEqual(self.peer.codes, [200])
        self.assert_single_estimate()

    def test_success_without_usage_charges_full_reservation(self):
        self.peer.RequestHandlerClass = NoUsageVendor
        status, reply, _ = self.plane.chat()
        self.assertEqual(status, 200, reply)
        self.assertEqual(reply['choices'][0]['message']['content'], 'hello')
        self.assertEqual(len(self.peer.seen), 1)
        self.assert_single_estimate()

    def test_both_lines_limited_block_next_post_without_debit(self):
        self.plane.add_line('b')
        self.peer.codes = [429, 429, 200]
        self.assertEqual(self.plane.chat()[0], 429)
        self.assertEqual(len(self.peer.seen), 2)
        self.assertEqual(self.plane.chat()[0], 429)
        self.assertEqual(len(self.peer.seen), 2)
        rows = self.book.db.execute('SELECT account, phase, amount FROM cost').fetchall()
        self.assertCountEqual(rows, [('a', 'actual', 0), ('b', 'actual', 0)])

    def test_success_settles_existing_hold_in_place(self):
        book = self.book
        query = 'SELECT id, phase, amount, upper FROM cost'

        class ObservingVendor(fixtures.Vendor):
            def send_response(self, code, message=None):
                # The POST has arrived, but no response bytes have been sent yet.
                self.server.before_reply = book.db.execute(query).fetchall()
                super().send_response(code, message)

        self.peer.RequestHandlerClass = ObservingVendor
        self.assertEqual(self.plane.chat()[0], 200)
        self.assertEqual(len(self.peer.before_reply), 1)
        rid, phase, amount, upper = self.peer.before_reply[0]
        self.assertEqual((phase, amount), ('held', upper))
        self.assertGreater(upper, 12)
        self.assertEqual(book.db.execute(query).fetchall(), [(rid, 'actual', 12, upper)])
        self.assertEqual(book.report(time.time())['pending'], 0)
