"""Loopback routing regressions using the synthetic gateway data plane."""
import time
import unittest

import test_gateway_bot as fixtures


@unittest.skipIf(fixtures.linux is None, 'requires Linux package dependencies')
class RouteSafetyTests(unittest.TestCase):
    def setUp(self):
        self.plane = fixtures.DataPlane()
        self.addCleanup(self.plane.doCleanups)
        self.plane.setUp()
        self.s = self.plane.s

    def fail_a_once(self):
        row = self.s.rows['a']
        model = self.plane.model
        with self.s.lock:
            self.s.channels.save(row, model, [time.time(), 'failed', 35, 0])
            state, history = self.s.channels.state(
                row, model, self.s.catalog.models[model], time.time())
        self.assertEqual([event[1] for event in history[-2:]], ['ok', 'failed'])
        self.assertEqual(state, 'verified')

    def add_smaller_b(self):
        with self.s.lock:
            self.plane.add_line('b')
            self.s.rows['b']['money'] = self.s.rows['a']['money'] // 10

    def assert_chat_via(self, expected):
        before = len(self.plane.peer.seen)
        code, reply, _ = self.plane.chat()
        self.assertEqual(code, 200, reply)
        self.assertEqual(len(self.plane.peer.seen), before + 1)
        # Both accounts share a wire model. Only the selected wallet should pay.
        charged = [acct for acct in self.s.rows if self.s.book.debit(acct) > 0]
        self.assertEqual(charged, [expected])

    def test_auto_prefers_new_healthy_b_over_larger_last_failed_a(self):
        self.fail_a_once()
        self.add_smaller_b()
        self.assert_chat_via('b')

    def test_auto_keeps_only_verified_channel_after_one_failure(self):
        self.fail_a_once()
        self.assert_chat_via('a')

    def test_auto_skips_rate_limited_account_on_next_request(self):
        self.plane.peer.codes = [429, 200]
        self.assertEqual(self.plane.chat()[0], 429)
        self.assertTrue(self.s.cool(self.s.rows['a'], time.time()))
        self.add_smaller_b()
        self.assert_chat_via('b')

    def test_interrupted_stream_is_not_replayed_on_standby(self):
        self.add_smaller_b()
        self.plane.peer.codes = [200, 200]
        self.plane.peer.truncate = True
        raw = self.plane.stream()
        self.assertIn(b'incomplete_stream', raw)
        self.assertNotIn(b'[DONE]', raw)
        self.assertEqual(len(self.plane.peer.seen), 1)
        self.assertEqual(self.s.book.report(time.time())['pending'], 0)
