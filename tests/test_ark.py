"""Synthetic Ark CLI responses, no account, no inference, no internet."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import ark_usage as ark
import usage_meter as meter
import v5_checks as checks
import v5_state as state

BASE = 'https://ark.cn-beijing.volces.com/api/'
ID = 'a' * 32
PLAN = dict(source='ark', product='coding-plan', profile='demo')
ROW = dict(kind='api_key', provider='ark', source='v5', base_url=BASE+'coding/v3')
ITEM = dict(product='coding-plan', subscribed=True, periods=[
    dict(label='session', percent=100), dict(label='weekly', percent=0),
    dict(label='monthly', percent=12.25, reset_at='2027-04-01T00:00:00+08:00')])
MODEL = dict(model='doubao-seed-1-6', free_usage=dict(remaining=0, total=10, consumed=10),
             resource_packs=[dict(remaining=-1, type='FreeInference'),dict(remaining=2, type='DataPermission')])


def reply(*items, profile='demo'):
    doc = dict(viewer=dict(profile=profile, user_id='PRIVATE'), items=items)
    return subprocess.CompletedProcess([], 0, json.dumps(doc).encode())


class Ark(unittest.TestCase):
    def test_plan_addresses(self):
        for suffix in ('coding', 'coding/v3', 'plan', 'plan/v3'):
            row = dict(ROW, base_url=BASE+suffix)
            self.assertEqual(state.canon(row['base_url']+'/', 'ark'), row['base_url'])
            self.assertTrue(state.api_prefix(row).startswith('/api/'+suffix))
            self.assertFalse(state.testable(row))
            self.assertFalse(state.watching(row))
            with self.assertRaises(ValueError):
                checks.validate_target(row)
        self.assertTrue(state.testable(dict(ROW, base_url=BASE+'v3')))
        self.assertIsNone(ark.scope(dict(ROW, base_url=BASE.replace('.com/', '.com.invalid/'))))

    @patch('ark_usage.subprocess.run')
    def test_cli_minimal_projection(self, run):
        run.return_value = reply(dict(ITEM, private='PRIVATE'))
        with patch.dict(os.environ, {'ARK_API_KEY':'PRIVATE'}):
            out = ark.read(PLAN, 'coding-plan', time.time())
        self.assertEqual(run.call_args.args[0], ['arkcli','--profile','demo','--format','json',
                                               'usage','plan','--product','coding-plan'])
        self.assertNotIn('PRIVATE', str(run.call_args))
        self.assertNotIn('PRIVATE', str(out))
        a,b,c = out['ark']['periods']
        self.assertEqual(a, {'label':'session','percent':100})
        self.assertEqual(b['percent'], 0)
        self.assertEqual(c['reset_at'], '2027-03-31T16:00:00+00:00')
        self.assertNotIn('remaining_requests', out)

    def test_team(self):
        x = dict(product='agent-plan-team', tier='medium', periods=[dict(label='5h', used=0,total=1500)])
        with patch('ark_usage.subprocess.run', return_value=reply(ITEM,x)):
            self.assertEqual(ark.read(dict(PLAN,product=x['product']), 'agent-plan', 0)['ark'], x)

    def test_model(self):
        with patch('ark_usage.subprocess.run', return_value=reply(MODEL)) as run:
            doc = dict(source='ark', profile='demo', model=MODEL['model'])
            out = ark.read(doc, 'model', 0)
            self.assertEqual(run.call_args.args[0][-5:], ['balance','--type','free-quota','--model',doc['model']])
            self.assertEqual(out['ark'], MODEL)
            with self.assertRaises(ark.Unavailable):
                ark.read(dict(doc,model='different'), 'cloud', 0)

    def test_no_false_zero(self):
        for x in (dict(ITEM, subscribed=False),dict(ITEM, error='PRIVATE'),dict(ITEM, periods=[])):
            with self.assertRaises(ark.Unavailable) as why:
                ark.project(dict(items=[x]), 'product', PLAN['product'])
            self.assertNotIn('PRIVATE',str(why.exception))
        for val in (False, -1, 101, float('nan'), '0'):
            with self.assertRaises(ValueError):
                ark.window(dict(label='weekly', percent=val))

    @patch('ark_usage.subprocess.run')
    def test_fail_closed(self, run):
        for doc in (dict(PLAN, profile='--x'), dict(PLAN, key='PRIVATE'), dict(PLAN, model='x')):
            with self.assertRaises((ValueError,ark.Unavailable)):
                ark.read(doc,'cloud',0)
        with self.assertRaises(ark.Unavailable):
            ark.read(PLAN,'agent-plan',0)
        run.assert_not_called()
        run.return_value = reply(ITEM,profile='other')
        with self.assertRaises(ark.Unavailable):
            ark.read(PLAN,'cloud',0)
        for err in (FileNotFoundError(), subprocess.TimeoutExpired('PRIVATE', 15)):
            run.side_effect = err
            with self.assertRaises(ark.Unavailable) as why:
                ark.read(PLAN,'cloud',0)
            self.assertNotIn('PRIVATE',str(why.exception))

    @patch('ark_usage.subprocess.run',return_value=reply(ITEM))
    def test_meter_owner_and_scope(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root/(ID+'.json')
            f.write_text(json.dumps(PLAN))
            f.chmod(0o600)
            rows = {ID:ROW}
            m = meter.Meter(root)
            m.tick(rows)
            for _ in range(200):
                if not m.busy:
                    break
                time.sleep(.01)
            run.assert_called_once()
            for row,owner,expected in ((ROW,True,True), (ROW,False,False), (dict(ROW,watch=False),True,False),
                                      (dict(ROW,base_url=BASE+'v3'),True,False)):
                item = dict(id=ID,kind='api_key')
                m.present([item], {ID:row}, owner)
                self.assertEqual('activity_usage' in item, expected)
                if expected:
                    self.assertIn('ark',item['activity_usage'])
            m.collect({ID:None})
            run.assert_called_once()
            f.chmod(0o644)
            m.collect({ID:'cloud'})
            self.assertIn('0600', m.values[ID]['reason'])
            run.assert_called_once()

    def test_docker_import(self):
        t = time.time()
        data = dict(source='ark-snapshot', model=MODEL['model'], items=[MODEL], at=meter.stamp(t))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'usage'
            f = root/(ID+'.json')
            raw = json.dumps(data).encode()
            ark.receive(root, ID, raw)
            ark.receive(root, ID, raw)
            self.assertEqual(meter.read_one(f,t,'cloud')['ark'],MODEL)
            self.assertEqual(f.stat().st_mode & 0o777,0o600)
            for bad in (dict(data,viewer='PRIVATE'),dict(data,at=meter.stamp(t+90))):
                with self.assertRaises(ValueError):
                    ark.receive(root, ID, json.dumps(bad).encode())
            f.write_text('{"source":"google"}')
            with self.assertRaises(PermissionError):
                ark.receive(root, ID, raw)
            f.unlink()
            f.symlink_to(root/'absent')
            with self.assertRaises(PermissionError):
                ark.receive(root,ID,raw)
