"""Owner-only gateway reporting using synthetic SQLite rows and a fixed Beijing clock."""
from datetime import date, datetime
import json
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import tg_status as tg
from test_gateway_bot import message


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE cost(day, pool, phase, amount, account)')
        self.db.executemany('INSERT INTO cost VALUES(?,?,?,?,?)', [
            ('2026-12-25','USD','actual',1000000,'old'),
            ('2026-12-26','USD','actual',2,'private'),
            ('2026-12-31','USD','actual',13,'private'),
            ('2026-12-31','USD','actual',7,'private'),
            ('2026-12-31','USD','estimated',30,'private'),
            ('2026-12-31','CNY:deepseek','held',51,'private'),
            ('2027-01-01','USD','estimated',1,'private'),
            ('2027-01-02','USD','actual',3000000,'future')])
        self.db.commit()
        self.db.execute('PRAGMA query_only=ON')
        self.today = date(2027,1,1)
        self.session = SimpleNamespace(
            book=SimpleNamespace(db=self.db, report=lambda t: dict(today=[],pending=0)),
            live=lambda:False, running=threading.Event(), limits={}, lock=threading.RLock())

    def test_week_and_yesterday(self):
        data = tg.week(self.session,self.today)
        self.assertEqual(len(data),7)
        self.assertEqual(data['2026-12-30'],{})
        self.assertNotIn('private', json.dumps(data))
        self.assertEqual(data['2026-12-31']['USD'],dict(actual=20,estimated=30,held=0))
        week = tg.digest(data)
        self.assertNotIn('2027-01-02',week)
        self.assertNotIn('2026-12-25',week)
        self.assertIn('USD 合计：已计量 0.000022 · 估算 0.000031',week)
        self.assertIn('CNY 合计：已计量 0.000000 · 估算 0.000000 · 预占 0.000051',week)
        yesterday = tg.digest(data, yesterday=True)
        self.assertIn('2026-12-31',yesterday)
        self.assertNotIn('2027-01-01',yesterday)
        self.assertIn('USD 0.000050',yesterday)

    def test_no_data_not_zero(self):
        self.assertIn('无法统计',tg.digest(tg.week(None,self.today)))
        self.db.close()
        self.assertIsNone(tg.week(self.session,self.today))

    def test_schedule_optional_and_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)/'telegram.json'
            def save(hour):
                cfg.write_text(json.dumps(dict(token='12345:'+'f'*35,user_id=42,daily_hour=hour)))
                cfg.chmod(0o600)
            for hour in (-1,24,True,'8',None):
                save(hour)
                with self.assertRaises(ValueError):
                    tg.config(cfg)
            save(0)
            self.assertEqual(tg.config(cfg)[2],0)

    def test_report_is_opt_in_and_private(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)/'telegram.json'
            for opt in (False,True,1,'yes'):
                cfg.write_text(json.dumps(dict(token='12345:'+'f'*35,user_id=42,quota_report=opt)))
                cfg.chmod(0o600)
                if type(opt) is not bool:
                    with self.assertRaises(ValueError):
                        tg.config(cfg,options=True)
                else:
                    self.assertIs(tg.config(cfg,options=True)[3],opt)
        read = Mock(return_value=dict(total=3,positive=1,zero=1,unknown=1,stale=0,label='never-show'))
        wrong = message('/report')
        wrong['message']['from']['id'] = 11
        for req in [wrong,message('/report extra'),message('/start')]:
            with patch.object(tg,'call',side_effect=[[req],{}]):
                tg.Monitor('fixture',42,None,threading.Event(),reader=read).step()
        read.assert_not_called()
        with patch.object(tg,'call',side_effect=[[message('/report')],{}]) as wire:
            tg.Monitor('fixture',42,None,threading.Event(),reader=read).step()
            read.assert_called_once()
            text = wire.call_args.args[2]['text']
            self.assertIn('读数为零 1',text)
            self.assertNotIn('never-show',text)
        self.assertIn('未开启', tg.quota_report(None))
        read.return_value['zero'] = 'never-show'
        self.assertIn('无法读取',tg.quota_report(read))
        read.side_effect = ValueError('never-show')
        self.assertNotIn('never-show',tg.quota_report(read))

    def test_read_only_commands(self):
        for command in ('/week','/yesterday'):
            msg = message(command)
            with patch.object(tg,'call',side_effect=[[msg],{}]) as wire:
                monitor = tg.Monitor('fixture',42,self.session,threading.Event())
                monitor.step()
                text = wire.call_args.args[2]['text']
                self.assertIn('昨日' if command=='/yesterday' else '近 7 日',text)
                self.assertNotIn('private',text)
                self.assertLess(len(text),4096)
            self.assertIsNone(tg.command(msg,43,msg['message']['date']))

    def test_midnight_digest_coalesces_and_does_not_repeat(self):
        before = datetime(2026,12,31,23,59,58,tzinfo=tg.BEIJING)
        after = datetime(2027,1,1,0,0,8,tzinfo=tg.BEIJING)
        with patch.object(tg,'local_time',return_value=before) as clock, patch.object(
                tg,'call',side_effect=[[],[message('/week')],{},[],[]]) as wire:
            monitor = tg.Monitor('fixture',42,self.session,threading.Event(),0)
            monitor.step()
            clock.return_value = after
            monitor.step()
            monitor.step()
            tg.Monitor('fixture',42,self.session,threading.Event(),0).step()
            sends = [c.args[2] for c in wire.call_args_list if c.args[1]=='sendMessage']
            self.assertEqual(len(sends),1)
            self.assertIn('昨日网关账本',sends[0]['text'])
            self.assertIn('近 7 日',sends[0]['text'])
            self.assertEqual(sends[0]['chat_id'],42)

    def test_default_does_not_schedule(self):
        with patch.object(tg,'call',return_value=[]) as wire:
            monitor = tg.Monitor('fixture',42,self.session,threading.Event())
            monitor.last_tick = datetime(2025,1,1,tzinfo=tg.BEIJING)
            monitor.step()
            self.assertEqual([c.args[1] for c in wire.call_args_list],['getUpdates'])

    def test_daily_and_status_in_one_message(self):
        with patch.object(tg,'local_time',return_value=datetime(2027,1,1,8,0,2,tzinfo=tg.BEIJING)), patch.object(
                tg,'call', side_effect=[[message('/status')], {}]) as wire:
            monitor = tg.Monitor('fixture',42,self.session,threading.Event(),8)
            monitor.last_tick = datetime(2027,1,1,7,59,59,tzinfo=tg.BEIJING)
            monitor.step()
            body = wire.call_args.args[2]['text']
            self.assertEqual(body.count('昨日网关账本'),1)
            self.assertEqual(body.count('聚合网关：'),1)
