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
if __name__=='__main__':
    unittest.main(verbosity=2)
