#!/usr/bin/env python3
"""Isolated fixture checks. No credentials, network, owner sessions or external vault reads."""
import json, subprocess, sys
import contextlib, unittest, time
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
import asset_types as at,secret_items as si,mcp_server as mcp
from vault import HttpError
from vault_data import PublicFields
from unittest import TestCase
email='owner@example.invalid'
def fake(prefix=''):
    return prefix+'X'*44
def grant(row):
    row['allow_ai']=True
def add(s,name,v,**kw):
    return si.edit(s,dict(kind='token',service=name,api_key=v,**kw))
def view(x):return si.view(x,PublicFields([]))
class TestCredential(TestCase):
    def setUp(self):self.s={'items':{},'secrets':{},'devices':{'d':{'label':'普通设备'}}}
    def test_github_pat(self):
        for prefix,kind in [('ghp_','经典 PAT'),('github_pat_','精细权限 PAT')]:
            x=add(self.s,'github',fake(prefix))
            self.assertTrue(at.sensitive(x));self.assertEqual(view(x)['credential_type'],kind)
            self.assertNotIn(x['secret'],str(view(x)));self.assertFalse(si.ai_info(x)['ai_allowed']);self.assertEqual(si.ai_env(x),{})
            grant(x)
            e=si.ai_env(x)
            self.assertEqual(e['GH_TOKEN'],x['secret']);self.assertEqual(e['GITHUB_TOKEN'],x['secret'])
            self.assertNotIn('CLOUDFLARE_API_TOKEN',e)
            self.assertNotIn(x['secret'],mcp.mask('ok '+x['secret'],e.values()))
            with patch.object(mcp,'table_rows',return_value=[]):
                names=mcp.ways({x['id']:x})[x['id']][1];self.assertIn('GH_TOKEN',names);self.assertNotIn(x['secret'],str(names))
            f=Mock(return_value=(200,{},b'{"login":"test"}'));self.assertTrue(si.examine(x,f)[0]);self.assertEqual(f.call_args.args[:3],('api.github.com','GET','/user'))
    def test_cf_bearer(self):
        for prefix,account in [('cfut_',''),('cfat_','a'*32),('','')]:
            x=add(self.s,'cloudflare',fake(prefix),account=account)
            self.assertEqual(si.ai_env(x),{});grant(x);e=si.ai_env(x)
            self.assertEqual(e['CLOUDFLARE_API_TOKEN'],x['secret'])
            self.assertEqual(e.get('CLOUDFLARE_ACCOUNT_ID',''),account)
            self.assertNotIn('CLOUDFLARE_API_KEY',e)
            f=Mock(return_value=(200,{},b'{"success":true,"result":{"status":"active"}}'))
            self.assertTrue(si.examine(x,f)[0])
            role='accounts/'+account if account else 'user'
            self.assertEqual(f.call_args.args[:3],('api.cloudflare.com','GET','/client/v4/'+role+'/tokens/verify'))
            self.assertEqual(set(f.call_args.args[3]),{'Authorization'})
    def test_global(self):
        for v in ['a'*37,fake('cfk_')]:
            x=add(self.s,'cloudflare_global',v,username=email)
            self.assertEqual(x['service'],'other');self.assertTrue(x['sensitive'])
            self.assertEqual(view(x)['service'],'cloudflare_global')
            self.assertEqual(view(x)['masked_key'],'••••')
            self.assertFalse(si.due(x,time.time()))
            self.assertTrue(si.auto(x));grant(x)
            self.assertFalse(si.ai_info(x)['ai_allowed']);self.assertEqual(si.ai_env(x),{})
            f=Mock(return_value=(200,{},json.dumps(dict(success=True,result=dict(email=email))).encode()))
            r=si.examine(x,f);self.assertTrue(r[0]);self.assertNotIn(email,str(r))
            self.assertEqual(f.call_args.args[:3],('api.cloudflare.com','GET','/client/v4/user'))
            self.assertEqual(set(f.call_args.args[3]),{'X-Auth-Email','X-Auth-Key'})
            data=si.assistant_views(self.s,[view(x)])
            self.assertNotIn(v,str(data));self.assertNotIn(email,str(data))
            f.return_value=(200,{},b'{"success":true,"result":{"email":"another@example.invalid"}}')
            self.assertFalse(si.examine(x,f)[0])
    def test_reject_confusion(self):
        for service,key,kw in [('cloudflare_global','a'*37,{}),('cloudflare_global',fake('cfut_'),{'username':email}),('cloudflare_global','a'*37,{'username':'fake\r\nx@evil.invalid'}),('cloudflare',fake('cfk_'),{}),('cloudflare','a'*37,{}),('cloudflare',fake('ghp_'),{}),('github',fake('cfut_'),{}),('cloudflare',fake('cfat_'),{}),('cloudflare',fake('cfut_'),dict(account='a'*32))]:
            with self.assertRaises(HttpError):add(self.s,service,key,**kw)
        self.assertFalse(self.s['secrets'])
    def test_owner_required(self):
        x=add(self.s,'cloudflare_global','a'*37,username=email)
        srv=NS(store=NS(locked=contextlib.nullcontext,load=lambda fd:(1,self.s)))
        for owner,body in [(False,dict(probe=True)),(True,dict(allow_ai=True)),(True,dict(allow_cli=True))]:
            with patch.object(si,'owner',return_value=owner),patch.object(si,'require_device',return_value='d'),self.assertRaises(HttpError) as e:
                si.handle(srv,'/v2/items/'+x['id']+'/update',None,body)
            self.assertEqual(e.exception.status,403)
    def test_revoke(self):
        x=add(self.s,'github',fake('ghp_'));grant(x)
        self.assertTrue(si.ai_env(x));y=si.edit(self.s,dict(api_key=fake('github_pat_')),x)
        self.assertFalse(si.ai_info(y)['ai_allowed']);self.assertEqual(si.ai_env(y),{})
        grant(y);y['allow_ai']=False
        self.assertFalse(si.ai_env(y))
    def test_legacy_global(self):
        for key in ['b'*40,fake('cfk_')]:
            x=dict(kind='token',service='cloudflare',secret=key,allow_ai=True)
            self.assertFalse(si.auto(x));self.assertFalse(si.ai_info(x)['ai_allowed']);self.assertFalse(si.ai_env(x))
    def test_unique(self):
        with self.assertRaises(mcp.Refused):
            mcp.find({'items':[dict(id='a',label='work'),dict(id='b',label='work')]},'work',{})
    def test_runtime_child(self):
        # Confirm native names work in a child without writing the value or printing its contents.
        for service,prefix,name in [('github','github_pat_','GH_TOKEN'),('cloudflare','cfut_','CLOUDFLARE_API_TOKEN')]:
            x=add(self.s,service,fake(prefix));grant(x)
            env=si.ai_env(x)
            assert name in si.ENV
            proc=subprocess.run([sys.executable,'-I','-B','-c','import os,sys; assert os.environ[sys.argv[1]]==os.environ["AFU_SECRET"]',name],env=env,capture_output=True)
            self.assertEqual(proc.returncode,0);self.assertFalse(proc.stdout);self.assertFalse(proc.stderr)
class LocalProfiles(TestCase):
    def setUp(self):
        self.state = dict(items={}, secrets={}, devices={'d':dict(label='test')})

    def add(self, kind, **options):
        return si.edit(self.state, dict(kind=kind, api_key='isolated-example-'+kind, **options))

    def test_no_access_even_with_legacy_grant(self):
        for kind in at.LOCAL_KINDS:
            x = self.add(kind, **({'base_url':'https://panel.invalid:8443/'} if kind=='nezha' else {}))
            self.assertFalse(x['allow_ai'])
            if kind != 'ssh':
                self.assertEqual(x['kind'], 'password')
            x['allow_ai'] = True
            self.assertEqual(si.ai_env(x), {})
            self.assertFalse(si.auto(x))
            self.assertFalse(si.due(x, time.time()))
            y = view(x)
            self.assertEqual(y['kind'], kind)
            self.assertTrue(y['sensitive'])
            self.assertFalse(y['gateway'])
            self.assertEqual(y['check']['state'], 'manual')
            self.assertNotIn(x['secret'], json.dumps(y))
            data = si.assistant_views(self.state, [y])
            self.assertNotIn(x['secret'], str(data))
            self.assertNotIn('panel.invalid', str(data))
            x = si.edit(self.state, dict(label='changed'), x)
            self.assertEqual(view(x)['kind'], kind)
            self.assertFalse(x['allow_ai'])
            with self.assertRaises(HttpError):
                si.edit(self.state, dict(kind='token'), x)

    def test_profile_permissions(self):
        srv = NS(store=NS(locked=contextlib.nullcontext, load=lambda fd:(1,self.state)))
        x = self.add('drive115_cookie')
        url = '/v2/items/'+x['id']+'/update'
        for boss, body in [(False,dict(label='test')), (True,dict(allow_ai=True)), (True,dict(allow_cli=True)),
                           (True,dict(probe=True)), (True,dict(mcp_take='example'))]:
            with patch.object(si,'owner',return_value=boss), patch.object(si,'require_device',return_value='d'):
                with self.assertRaises(HttpError) as err:
                    si.handle(srv, url, None, body)
                self.assertEqual(err.exception.status,403)
        with patch.object(si,'owner',return_value=False):
            self.assertFalse(si.reveal_allowed(srv.store,self.state,'d',x,NS()))
        with patch.object(si,'owner',return_value=True):
            self.assertFalse(si.reveal_allowed(srv.store,self.state,'d',x,NS(mcp=True)))

    def test_panel_metadata(self):
        for address in ('', 'http://panel.invalid', 'https://name@panel.invalid', 'https://panel.invalid?x=1',
                        'https://panel.invalid:65536', 'https://panel.invalid/x', 'https://panel.invalid#fragment'):
            with self.assertRaises(HttpError):
                self.add('nezha',base_url=address)
        for bad in (dict(node_id='1'), dict(panel='home', node_id='abc'), dict(port='65536')):
            with self.assertRaises(HttpError):
                self.add('ssh',fields=bad)
        x = self.add('ssh',username='demo',fields=dict(panel='home',node_id='54',port='22'))
        self.assertEqual(view(x)['fields']['node_id'],'54')
        self.assertNotIn('home',str(si.assistant_views(self.state,[view(x)])))
        with self.assertRaises(HttpError):
            self.add('quark_cookie',base_url='https://elsewhere.invalid')

    def test_quota_snapshot(self):
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        def key(value, days=0, **extra):
            return dict(kind='api_key',label='sensitive-data',quota=dict(state='available',remaining=value,
                        checked_at=(now-timedelta(days=days)).isoformat(),**extra))
        rows = [key(1),key(0),key(False),key(100,2),key(0,stale=True),key(0,unlimited=True),
                key(100,-1),dict(kind='password'),dict(kind='api_key')]
        expected = dict(total=8,positive=1,zero=1,unknown=3,stale=3)
        self.assertEqual(at.quota_counts(rows,now),expected)
        self.assertEqual(at.quota_counts([dict(kind='api_key',quota_v5=x.get('quota')) for x in rows if x['kind']=='api_key'],now),expected)
        with patch.object(mcp,'overview',return_value=dict(items=rows)):
            out = mcp.credential_inventory({})
            self.assertNotIn('sensitive-data',str(out))
            self.assertEqual(out['模型钥匙额度快照']['未知'],3)

    def test_dual_quota_source(self):
        from datetime import datetime, timezone
        import tg_status
        now = datetime.now(timezone.utc).isoformat()
        rows = []
        for n in (7, 0, None):
            data = dict(state='available', checked_at=now, remaining=n)
            rows.append(dict(kind='api_key', quota=dict(state='available',display='legacy'), quota_v5=data))
        rows.append(dict(kind='api_key',quota=rows[0]['quota_v5'],quota_v5=dict(state='unknown')))
        rows.append(dict(kind='api_key',quota={},quota_v5=dict(rows[0]['quota_v5'],stale=True)))
        store = NS(locked=contextlib.nullcontext,load=lambda fd:(1,dict(items=dict(enumerate(rows)))))
        counts = tg_status.quota_reader(store)()
        visible = [dict(kind=x['kind'],quota=x['quota_v5']) for x in rows]
        with patch.object(mcp,'overview',return_value=dict(items=visible)):
            out = mcp.credential_inventory({})['模型钥匙额度快照']
        self.assertEqual(counts,dict(total=5,positive=1,zero=1,unknown=2,stale=1))
        self.assertEqual([counts[k] for k in ('total','positive','zero','stale','unknown')],
                         [out[k] for k in ('共','有余量','读数为零','旧或待确认','未知')])

    def test_provider_expiry(self):
        from datetime import datetime, timezone, timedelta
        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026,12,28,0,tzinfo=timezone.utc)
        def row(a,b):
            return dict(kind='api_key',expires_at=a,quota=dict(expires_at=b))
        rows = [row(None,'2026-12-28T00:00:00Z'),row('invalid','2027-01-04T08:00:00+08:00'),
                row('2027-02-01T00:00:00Z','2026-12-29T00:00:00Z'),
                row('2026-12-26T00:00:00Z','2027-02-01T00:00:00Z'),
                row('2027-01-04T00:00:01Z','bad'),row(None,'2026-12-28')]
        with patch.object(mcp,'overview',return_value=dict(items=rows)),patch('datetime.datetime', Frozen):
            bucket=mcp.credential_inventory(dict(days=7))['按类型']['模型钥匙']
        self.assertEqual(bucket,dict(总数=6,已过期=2,即将到期=2,期限外=1,日期未知=1))

    def test_inventory_fixed_output(self):
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        rows = [dict(kind='ssh',label='must-not-appear',expires_at=(now+timedelta(days=d)).isoformat())
                for d in (-2, 1, 20)]
        rows += [dict(kind='drive115_cookie',expires_at='invalid'),dict(kind='must-not-appear')]
        fn = next(t['run'] for t in mcp.TOOLS if t['name']=='credential_inventory')
        with patch.object(mcp,'overview',return_value=dict(items=rows)):
            out = fn(dict(days=7))
            self.assertNotIn('must-not-appear',str(out))
            self.assertEqual(out['按类型']['SSH 私钥'],dict(总数=3, 已过期=1, 即将到期=1, 期限外=1, 日期未知=0))
            self.assertEqual(out['按类型']['115 网盘 Cookie']['日期未知'],1)
            for bad in (dict(days=True),dict(days=0),dict(days=366),dict(url='x')):
                with self.assertRaises(mcp.Refused):
                    fn(bad)


if __name__=='__main__':
    unittest.main(verbosity=2)
