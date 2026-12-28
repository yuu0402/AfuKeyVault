"""Inventory fails closed when a new provider has no explicit metering policy."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import asset_types
import secret_items
import usage_sources as u
import usage_meter as meter
import v5_checks as checks
import v5_state as state

ID = 'd'*32
NOW = 1800000000
EXAMPLES = {
    'ali-team': {'Success':True,'Data':{'SubscriptionEndTime':1850000000000,'Items':[
        {'SeatType':'standard','TotalSeats':3,'AssignedSeats':2,'SeatRemainingCredits':0,'SeatCredits':100},
        {'SeatType':'max','SeatRemainingCredits':2}]}},
    'ali-wallet': {'Success':True,'Data':{'Currency':'CNY','AvailableAmount':'-2.30','AvailableCashAmount':'0'}},
    'tc-plan': {'Response':{'ProductType':'personal','PackageStatus':'active','TotalCredits':'780',
                            'TotalUsed':'32.613264','ExpireTime':'2027-07-31T12:00:00Z','PeriodEndDate':'2027-04-01'}},
    'tc-hy': {'ProductType':'personal-hunyuan','PackageStatus':'unpurchased'},
    'tc-wallet': {'Response':{'RealBalance':1234}},
    've-wallet': {'ResponseMetadata':{'Action':'QueryBalanceAcct'},'Result':{
        'AccountID':'PRIVATE','AvailableBalance':'77.01','CashBalance':'83.01','ArrearsBalance':'1.01'}},
    'aws-limit': {'Quota':{'ServiceCode':'bedrock','QuotaCode':'L-ABC12345','Value':50}},
    'bce-month': {'billBeginTime':u.options('bce-month',{},NOW)[4]+'-01',
                  'data':{'serviceType':'all','productType':'all','financePrice':'15.6','cash':12}}
}


def config(mode):
    d = dict(source='cloud-cli',profile='readonly',mode=mode)
    if mode.startswith('tc-') and mode!='tc-wallet':
        d['region']='ap-guangzhou'
    if mode=='aws-limit':
        d.update(region='us-east-1',quota='L-ABC12345')
    return d


class Sources(unittest.TestCase):
    def test_inventory(self):
        self.assertEqual(set(state.OFFICIAL.values()),set(u.MODEL)-{'relay','unknown'})
        self.assertEqual(set(asset_types.TITLES)|{'account','api_key'},u.TYPES)
        services={k for row in u.SERVICES.values() for k in row.split()}
        self.assertEqual(services|set(asset_types.PLATFORMS),set(asset_types.NAMES)|{'other'})
        self.assertEqual(set(secret_items.SERVICES),services|set(asset_types.PLATFORMS))
        self.assertEqual(set(asset_types.PLATFORMS),set('fofa shodan censys zoomeye quake hunter netlas binaryedge daydaymap onyphe fullhunt criminalip leakix'.split()))
        self.assertEqual(set(state.SUPPLIERS),set('anthropic ark codex deepseek fofa gemini glm hunyuan minimax moonshot new-api openai openrouter other qianfan qwen spark'.split()))
        self.assertEqual(set(EXAMPLES),set(sum(u.EXTERNAL.values(),())))
        for host,name in state.OFFICIAL.items():
            cap=u.capability(dict(kind='api_key',base_url='https://'+host))
            self.assertEqual(cap['vendor'],name)
            self.assertTrue(cap['detail'])
        for kind in asset_types.TITLES:
            for service in asset_types.ALLOWED.get(kind,'other').split():
                self.assertTrue(u.capability(dict(kind=kind,service=service))['mode'])
        self.assertEqual(u.capability(dict(kind='token',service='cloudflare',cf_global=True))['mode'],'仅手动')

    def test_subscriptions_are_not_paid_probes(self):
        for suffix in ('tokenhub.tencentmaas.com/plan/v3','tokenhub.tencentmaas.com/plan/anthropic',
                       'qianfan.baidubce.com/v2/tokenplan/personal','qianfan.baidubce.com/v2/tokenplan/team',
                       'qianfan.baidubce.com/v2/coding','qianfan.baidubce.com/anthropic/tokenplan/team',
                       'token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1','coding.dashscope.aliyuncs.com/v1'):
            row=dict(kind='api_key',source='v5',provider='other',base_url='https://'+suffix)
            self.assertEqual(state.canon(row['base_url'],'other'),row['base_url'])
            self.assertFalse(state.testable(row))
            self.assertFalse(state.watching(row))
            self.assertEqual(checks.query(row,None)['state'],'unsupported')
            with self.assertRaises(ValueError):
                checks.validate_target(row)

    @patch('usage_sources.subprocess.run')
    def test_cloud_queries(self, run):
        for name,modes in u.EXTERNAL.items():
            for mode in modes:
                with self.subTest(mode=mode):
                    run.return_value=subprocess.CompletedProcess([],0,json.dumps(dict(EXAMPLES[mode],debug='PRIVATE')).encode())
                    with patch.dict(os.environ,{'AWS_SECRET_ACCESS_KEY':'PRIVATE','HTTP_PROXY':'PRIVATE'}):
                        value=u.read(config(mode),name,NOW,NOW)
                    self.assertNotIn('PRIVATE',str(value)+str(run.call_args))
                    self.assertEqual(run.call_args.args[0][-2:],['--profile','readonly'])
                    self.assertEqual(run.call_args.kwargs['timeout'],12)
                    self.assertNotIn('shell',run.call_args.kwargs)
                    self.assertTrue(value['report']['rows'])
                    doc=dict(source='usage-export',vendor=name,mode=mode,rows=value['report']['rows'],at=value['at'])
                    self.assertEqual(u.exported(doc,name,NOW)['report'],value['report'])

    def test_finance_and_scope(self):
        def get(k):
            return u.project(k,EXAMPLES[k],config(k),NOW)
        self.assertEqual(get('tc-wallet'),[['账户可用','12.34','CNY']])
        self.assertEqual(get('ali-wallet')[0][1],'-2.30')
        self.assertEqual(get('ali-team')[0][1],'0')
        self.assertIn(['总额减已用','747.386736','Credits'],get('tc-plan'))
        self.assertEqual(get('tc-hy'),[['本套餐状态','未购买','']])
        self.assertEqual(len(get('ve-wallet')),3)
        self.assertEqual(u.project('bce-cash',{'cashBalance':0},{},NOW)[0][1],'0')
        self.assertIn('全产品应付',get('bce-month')[0][0])
        self.assertIn('上限',get('aws-limit')[0][0])
        with self.assertRaises(ValueError):
            u.project('tc-hy',EXAMPLES['tc-plan'],{},NOW)
        with self.assertRaises(ValueError):
            u.project('aws-limit',EXAMPLES['aws-limit'],{'quota':'L-DIFFERNT'},NOW)

    def test_reject_bad_numbers_and_errors(self):
        for bad in (None,False,True,'','NaN','1e12',float('inf'),2**53):
            with self.assertRaises(ValueError):
                u.project('tc-wallet',{'RealBalance':bad},{},NOW)
        for bad in ({'Error':{'Message':'PRIVATE'}},{'Success':False},{'error':'PRIVATE'}):
            with self.assertRaises(ValueError):
                u.project('ali-wallet',dict(EXAMPLES['ali-wallet'],**bad),{},NOW)
        with self.assertRaises(u.Unavailable):
            u.project('ali-team',{'Success':True,'Data':{'Items':[]}},{},NOW)

    @patch('usage_sources.subprocess.run')
    def test_fail_closed(self, run):
        d=config('tc-plan')
        for doc,name in [(d,'qwen'),(dict(d,profile='--profile'),'hunyuan'),(dict(d,region='../x'),'hunyuan'),
                         (dict(d,key='PRIVATE'),'hunyuan'),(dict(d,endpoint='other'),'hunyuan')]:
            with self.assertRaises(u.Unavailable):
                u.query(doc,name,NOW)
        run.assert_not_called()
        for exc in (FileNotFoundError('PRIVATE'),subprocess.TimeoutExpired('PRIVATE',12)):
            run.side_effect=exc
            with self.assertRaises(u.Unavailable) as reason:
                u.query(d,'hunyuan',NOW)
            self.assertNotIn('PRIVATE',str(reason.exception))
        self.assertNotEqual(u.vendor({'kind':'api_key','base_url':'https://qianfan.baidubce.com.fake.invalid/v2'}),'qianfan')

    def test_rate_windows(self):
        d={'x-ratelimit-limit-requests':'100','x-ratelimit-remaining-requests':'0','x-ratelimit-reset-requests':'2m59.56s',
           'x-ratelimit-limit-tokens':'500','x-ratelimit-remaining-tokens':'123','x-ratelimit-reset-tokens':'30ms',
           'authorization':'PRIVATE'}
        for name in ('Groq','OpenAI'):
            rows=u.rates(name,d.get,NOW)
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[0]['reset'],u.utc(NOW+179))
            self.assertEqual(rows[0]['remaining'],0)
            self.assertNotIn('PRIVATE',str(rows))
        self.assertEqual(u.rates('relay',d.get,NOW),[])
        a={'anthropic-ratelimit-input-tokens-limit':'100','anthropic-ratelimit-input-tokens-remaining':'90',
           'anthropic-ratelimit-input-tokens-reset':u.utc(NOW+45)}
        self.assertEqual(u.rates('Anthropic',a.get,NOW)[0]['reset'],u.utc(NOW+45))
        self.assertIsNone(u.reset('PRIVATE',NOW))

    def test_developer_windows(self):
        headers={'ratelimit':'"api";r=0;t=12','ratelimit-policy':'"fixed window";"api";q=100;w=60'}
        for name in ('cloudflare','huggingface'):
            rate=u.service_rates(name,headers,NOW)
            self.assertEqual(rate,[dict(unit='requests',total=100,remaining=0,reset=u.utc(NOW+12))])
        self.assertFalse(u.service_rates('cloudflare_global',headers,NOW))
        self.assertFalse(u.service_rates('cloudflare',{'ratelimit':'"unrelated";r=1;t=2', 'ratelimit-policy':'"api";q=3'},NOW))
        self.assertEqual(u.service_rates('gitlab',{'ratelimit-limit':'100','ratelimit-remaining':'32'},NOW)[0]['remaining'],32)
        row=dict(service='cloudflare',secret='synthetic')
        ok=secret_items._cloudflare(row,lambda *a:(200,headers,b'{"success":true,"result":{"status":"active"}}'))
        self.assertTrue(ok[0])
        self.assertEqual(row['rate']['windows'][0]['remaining'],0)
        self.assertNotIn('official_member',row)

    def test_spark_package_and_rebinding(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            path=root/(ID+'.package.json')
            path.write_text(json.dumps(dict(source='quota-snapshot',mode='package',vendor='spark',
                                             data=dict(unit='Tokens',remaining=0,total=100,secret='PRIVATE'))))
            path.chmod(0o600)
            m=meter.Meter(root)
            m.collect({ID:(None,'spark')})
            row=dict(kind='api_key',base_url='https://spark-api-open.xf-yun.com/v1')
            for target,owner,expected in ((row,True,True),(row,False,False),(dict(row,watch=False),True,False),
                                          (dict(row,base_url='https://api.openai.com'),True,False)):
                item=dict(id=ID,kind='api_key')
                m.present([item],{ID:target},owner)
                self.assertEqual('usage_reports' in item,expected)
                if expected:
                    self.assertEqual(item['usage_reports'][0]['report']['rows'][0],['剩余','0','Tokens'])
                self.assertNotIn('PRIVATE',str(item))

    @patch('usage_sources.subprocess.run')
    def test_multiple_sources_partial_errors(self, run):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            for mode in ('ali-wallet','ali-team'):
                f=root/(ID+'.'+mode+'.json')
                f.write_text(json.dumps(config(mode)))
                f.chmod(0o600 if mode=='ali-wallet' else 0o644)
            run.return_value=subprocess.CompletedProcess([],0,json.dumps(EXAMPLES['ali-wallet']).encode())
            m=meter.Meter(root)
            row=dict(kind='cloud',service='aliyun')
            m.tick({ID:row})
            for _ in range(200):
                if not m.busy:
                    break
                time.sleep(.01)
            run.assert_called_once()
            item=dict(id=ID,kind='cloud')
            m.present([item],{ID:row},True)
            self.assertIn('0600',item['usage_reports'][0]['reason'])
            self.assertIn('report',item['usage_reports'][1])
            self.assertNotIn('activity_usage',item)

    def test_docker_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'usage'
            doc=dict(source='usage-export',vendor='hunyuan',mode='tc-wallet',at=u.utc(time.time()),
                     rows=[['账户可用','12.34','CNY']])
            u.receive(root,ID,doc)
            path=root/(ID+'.tc-wallet.json')
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            for bad in (dict(doc,at=u.utc(time.time()+500)),dict(doc,rows=[['private','1','CNY']]),dict(doc,key='PRIVATE')):
                with self.assertRaises(ValueError):
                    u.receive(root,ID,bad)
            path.unlink()
            path.symlink_to(root/'missing')
            with self.assertRaises(PermissionError):
                u.receive(root,ID,doc)
