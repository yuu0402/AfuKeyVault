"""Check passive health, constrained fallback and alert delivery with disposable data."""
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import test_gateway_bot as fx
import tg_status as tg


class AlertTests(unittest.TestCase):
    def test_restart_preserves_cooldown_only(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            clock = tg.AlertClock(folder)
            clock.save()
            self.assertEqual(clock.path.stat().st_mode & 0o777, 0o600)
            self.assertRegex(clock.path.read_text(), r'^\d+\.\d{3}\n$')
            bot = tg.Monitor('fixture', 42, None, threading.Event(), alert_clock=tg.AlertClock(folder))
            bot.previous = ('ready',)
            with patch.object(tg, 'call', return_value=[]) as wire:
                bot.step()
                self.assertEqual(wire.call_count, 1)
                self.assertEqual(bot.previous, ('ready',))
                bot.last_alert -= 61
                bot.step()
                self.assertEqual(wire.call_args.args[1], 'sendMessage')
                self.assertEqual(bot.previous, ('off',))

    def test_save_cannot_round_into_future(self):
        with tempfile.TemporaryDirectory() as d, patch.object(tg.time, 'time', return_value=1000.0009):
            clock = tg.AlertClock(Path(d))
            clock.save()
            self.assertLessEqual(float(clock.path.read_text()), time.time())
            self.assertLess(time.monotonic()-clock.last(), 1)

    def test_invalid_clock_is_not_authority(self):
        with tempfile.TemporaryDirectory() as d:
            clock = tg.AlertClock(Path(d))
            for value in ('bad', 'nan', str(time.time()+600), '0'):
                clock.path.write_text(value)
                clock.path.chmod(0o600)
                self.assertEqual(clock.last(), -float('inf'))
            clock.path.unlink()
            target = Path(d)/'untouched'
            target.write_text('original')
            clock.path.symlink_to(target)
            self.assertEqual(clock.last(), -float('inf'))
            clock.save()
            self.assertEqual(target.read_text(), 'original')


@unittest.skipIf(fx.linux is None,'requires Linux package dependencies')
class Routes(unittest.TestCase):
    def setUp(self):
        self.p = fx.DataPlane()
        self.addCleanup(self.p.doCleanups)
        self.p.setUp()
        self.s = self.p.s
        self.a = self.s.rows['a']
        self.now = time.time()

    def health(self, delta=0):
        with self.s.lock:
            return self.s.channels.health(self.s,self.now+delta)

    def event(self, name, when=0):
        self.s.channels.save(self.a,self.p.model,[self.now+when,name,40,0])

    def test_explicit_model_two_wallets_and_unrelated_line(self):
        self.p.add_line('b')
        self.p.add_line('c')
        self.s.rows['c'].update(models=['unrelated'], money=900000000)
        self.p.body.update(model=self.p.model)
        self.p.peer.codes = [200]*4
        for i in range(4):
            self.assertEqual(self.p.chat()[0],200)
        self.assertGreater(self.s.book.debit('a'),0)
        self.assertEqual(self.s.book.debit('a'),self.s.book.debit('b'))
        self.assertEqual(self.s.book.debit('c'),0)
        for k in ('a','b'):
            self.s.rows[k]['money'] = 0
        self.assertNotEqual(self.p.chat()[0],200)
        self.assertEqual(len(self.p.peer.seen),4)
        self.assertEqual(self.s.book.debit('c'),0)

    def test_window_and_evidence(self):
        self.assertEqual(self.health()['healthy'],1)
        self.assertEqual(sum(self.health().values()),1)
        self.event('failed')
        self.assertEqual(self.health(119)['standby'],1)
        self.assertEqual(self.health(120)['healthy'],1)
        self.event('failed',1)
        self.assertEqual(self.health(121)['blocked'],1)
        self.event('ok',122)
        self.assertEqual(self.health(123)['healthy'],1)
        self.assertEqual(self.s.book.report(self.now)['today'],[])

    def test_healthy_unaffordable_does_not_remove_standby(self):
        self.event('failed')
        self.p.add_line('b')
        self.s.rows['b']['money'] = 0
        self.assertEqual(self.p.chat()[0],200)
        self.assertGreater(self.s.book.debit('a'),0)
        self.assertEqual(self.s.book.debit('b'),0)

    def test_same_wallet_and_success_restore(self):
        self.event('truncated')
        self.p.add_line('b')
        self.s.rows['b']['account'] = 'a'
        self.assertEqual(self.p.chat()[0],200)
        self.assertEqual(self.s.channels.history['deepseek','b',self.p.model][-1][1],'ok')
        self.assertEqual(len(self.s.channels.history['deepseek','b',self.p.model]),2)
        self.assertEqual(self.health(1)['standby'],1)
        self.event('ok',2)
        self.assertEqual(self.health(3)['healthy'],2)

    def test_auto_prefers_healthy_model_but_keeps_explicit_request(self):
        self.event('failed')
        other = 'deepseek-v4-pro'
        self.a['models'].append(other)
        self.s.channels.save(self.a,other,[time.time(),'ok',40,0])
        with self.s.lock:
            options = self.s.channels.plan(self.s,self.p.body,'demo')
            self.assertEqual(options[0][0]['model'],other)
            explicit = dict(self.p.body,model='official/'+self.p.model)
            self.assertEqual([x[0]['model'] for x in self.s.channels.plan(self.s,explicit,'demo')],[self.p.model])

    def test_busy_expired_and_stopped(self):
        self.s.busy['a'] = 100
        self.assertEqual(self.health()['busy'],1)
        self.a['expires'] = self.now-1
        self.assertEqual(self.health()['blocked'],1)
        self.s.stop()
        self.assertIsNone(self.health())

    def test_private_health_command_and_transition(self):
        bot = tg.Monitor('fixture',42,self.s,threading.Event())
        with patch.object(tg,'call',side_effect=[[fx.message('/health')],{},[],{},[]]) as wire:
            bot.step()
            self.event('failed')
            bot.last_reply -= 5
            bot.step()
            bot.step()
            sent = [call.args[2]['text'] for call in wire.call_args_list if call.args[1]=='sendMessage']
        self.assertEqual(len(sent),2)
        self.assertIn('常规 1',sent[0])
        self.assertIn('备用 1',sent[1])
        self.assertNotIn(self.a['key'],str(sent))
        self.assertNotIn(self.p.model,str(sent))
        self.assertFalse(self.p.peer.seen)
