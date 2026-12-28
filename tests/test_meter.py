#!/usr/bin/env python3
ROOT = None
import json, tempfile, sqlite3, time, threading, unittest, contextlib
from email.message import Message
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
import usage_meter as m
import web, vault, secret_items as si, v5_api as api
ID='a'*32
T=1800000000
DOC=dict(project='project-one',uid='11111111-1111-1111-1111-111111111111')
def page(n):
    r=dict(type='consumed_api',labels=dict(project_id=DOC['project'],credential_id='apikey:'+DOC['uid'],service='generativelanguage.googleapis.com'))
    return dict(timeSeries=[dict(metricKind='DELTA',metric=dict(type='serviceruntime.googleapis.com/api/request_count'),resource=r,points=[dict(value={'int64Value':str(n)})])])
def call(*data):
    client=Mock();client.get.side_effect=[NS(status_code=d) if type(d) is int else NS(status_code=200,json=lambda d=d:d) for d in data]
    return client,lambda:contextlib.nullcontext(client)
class Usage(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=ROOT); self.addCleanup(tmp.cleanup)
        self.p=m.Path(tmp.name); self.f=self.p/(ID+'.json')
    def test_google(self):
        c,f=call(dict(page(2),nextPageToken='more'),page(7))
        self.assertEqual(m.monitoring(DOC,T,f)['requests'],9)
        a,b=c.get.call_args_list; self.assertEqual(b.kwargs['params']['pageToken'],'more')
        self.assertNotIn('pageToken',a.kwargs['params']);self.assertFalse(a.kwargs['allow_redirects'])
        self.assertEqual(a.args[0],'https://monitoring.googleapis.com/v3/projects/project-one/timeSeries')
        self.assertIn('apikey:'+DOC['uid'],a.kwargs['params']['filter']);self.assertEqual(a.kwargs['params']['interval.startTime'],m.stamp(T-86400))
        self.assertEqual(m.monitoring(DOC,T,call(page(0))[1])['requests'],0)
    def test_google_no_fake_zero_or_partial(self):
        for doc,text in ((401,'授权'),(403,'权限'),(429,'限流'),({},'暂无'),(dict(page(1),executionErrors=[{'error':'private'}]),'部分')):
            with self.assertRaisesRegex(m.Unavailable,text): m.monitoring(DOC,T,call(doc)[1])
        wrong=page(9); wrong['timeSeries'][0]['resource']['labels']['credential_id']='other'
        with self.assertRaises(ValueError): m.monitoring(DOC,T,call(wrong)[1])
        with self.assertRaises(ValueError): m.monitoring(dict(DOC,project='../wrong'),T,Mock())
        with self.assertRaisesRegex(m.Unavailable,'分页'): m.monitoring(DOC,T,call(*[dict(page(2),nextPageToken='x')]*12)[1])
    def test_snapshots(self):
        one=dict(api=dict(totalRequests=2),tokens=dict(total=17))
        stats=dict(models={'private':one,'b':one})
        for d in [dict(stats=stats),dict(metrics=stats),dict(stats=dict(metrics=stats))]:
            r=m.snapshot(dict(d,response='private'),T);self.assertEqual((r['requests'],r['tokens']),(4,34)); self.assertNotIn('private',str(r))
        self.assertEqual(m.snapshot(dict(prompt_eval_count=3,eval_count=8),T)['output'],8)
        for d in [dict(usage=dict(totalTokens=10)),dict(usage=dict(tokens=dict(input_tokens=6,output_tokens=4))),dict(usageMetadata=dict(totalTokenCount=10)),dict(usage=dict(total_tokens=10)),dict(usage=dict(prompt_tokens=7,completion_tokens=3)),dict(usage=dict(input_tokens=2,output_tokens=4,cache_read_input_tokens=3,cache_creation_input_tokens=1)),dict(source='snapshot',period='day',tokens=10,requests=0)]:
            self.assertEqual(m.snapshot(d,T)['tokens'],10)
        for n in (None,False,-1,1.5,'1',2**53):
            with self.assertRaises(ValueError): m.snapshot(dict(usage=dict(total_tokens=n)),T)
    def test_cc_switch(self):
        db=self.p/'test.db'; doc={'app':'gemini','provider_id':'p'}
        with contextlib.closing(sqlite3.connect(db)) as c:
            c.execute('create table proxy_request_logs(app_type, provider_id, status_code, data_source, created_at, input_tokens, output_tokens)')
            c.executemany('insert into proxy_request_logs values (?,?,?,?,?,?,?)', [('gemini','p',200,'proxy',T,11,3),('gemini','p',201,'proxy',T-30,2,4),('other','p',200,'proxy',T,1,2),('gemini','p',400,'proxy',T,1,2),('gemini','p',200,'proxy',T-86400,1,2),('gemini','p',200,'import',T,1,2),('gemini','q',200,'proxy',T,1,2)]);c.commit()
        before=db.read_bytes(); r=m.cc_usage(doc,T,db);self.assertEqual((r['requests'],r['input'],r['output']),(2,13,7));self.assertEqual(before,db.read_bytes())
        with self.assertRaises(m.Unavailable): m.cc_usage(doc,T+86401,db)
    def test_clients(self):
        db=self.p/'test.db'
        with contextlib.closing(sqlite3.connect(db)) as c:
            c.execute('create table proxy_request_logs(data_source, status_code, created_at, input_tokens, output_tokens)')
            c.executemany('insert into proxy_request_logs values (?,?,?,?,?)',[('session_log',200,T,7,5),('session_log',200,T,4,1),('session_log',200,T-86400,1,1),('proxy',200,T,50,70),('codex_session',400,T,1,1),('gemini_session',200,T,1,None)])
            c.commit()
        rows=m.client_activity(T,db)
        self.assertEqual(rows,[m.result('Claude','近 24 小时',T, requests=2,input=11,output=6)])
        w=m.Meter(self.p,local_clients=True)
        with patch.object(m,'client_activity',return_value=rows):w.collect([])
        self.assertEqual(w.client_view(),rows)
    def test_access(self):
        w=m.Meter(self.p);x=dict(id=ID,kind='api_key');w.values[ID]=dict(tokens=23)
        a,b,c=dict(x),dict(x,account_usage={'windows':[]}),dict(x,directory_entry=True)
        w.present([a,b,c],{},True);self.assertEqual(a['activity_usage']['tokens'],23)
        for z in b,c: self.assertNotIn('activity_usage',z)
        w.present([x],{ID:dict(watch=False)},True);self.assertTrue(x['usage_paused']);self.assertNotIn('activity_usage',x)
        z=dict(id=ID,kind='platform',check={'state':'ok'});w.present([z],{},False);self.assertTrue(z['check']['owner_required']); self.assertNotIn('activity_usage',z)
        x=dict(id=ID,kind='api_key',runs=[dict(ok=True,at=m.stamp(T),input_tokens=0,output_tokens=9),dict(ok=False,at=m.stamp(T),input_tokens=1,output_tokens=1)])
        w.values={}; w.present([x],{},True);self.assertEqual(x['activity_usage']['output'],9)
    def test_tick(self):
        w=m.Meter(self.p); self.f.write_text('{"usage":{"total_tokens":44}}'); rows={ID:dict(kind='token'),'b'*32:dict(kind='api_key',watch=False),'../foo':dict(kind='other')}
        with patch.object(m,'read_one',wraps=m.read_one) as once:
            w.tick(rows);w.tick(rows)
            for _ in range(200):
                if not w.busy: break
                time.sleep(.01)
            self.assertEqual(w.values[ID]['tokens'],44);once.assert_called_once()
        self.f.unlink(); w.collect([ID]); self.assertEqual(w.values,{})
        self.f.symlink_to(self.p/'absent');w.collect([ID]);self.assertIn('reason',w.values[ID])
        self.p.chmod(0o755);w.collect([ID]);self.assertIn('0700',w.values[ID]['reason'])
    def test_watcher(self):
        rows={ID:dict(kind='account')};state={'settings':{},'items':{},'secrets':rows}
        srv=NS(batch=threading.Lock(),store=NS(locked=contextlib.nullcontext,load=lambda fd:('vid',state)),activity=Mock(),stop=threading.Event(),busy_until={});srv.stop.set()
        with patch.object(api,'upgrade'),patch.object(api,'duplicate_groups',return_value={}):api.OnlineService.refresh_due(srv)
        srv.activity.tick.assert_called_once_with(rows)
    def test_overview(self):
        import report
        w=m.Meter(self.p); w.values[ID]=dict(tokens=456,source='Gemini CLI',period='上次会话',at=m.stamp(T))
        state=dict(devices={'d':dict(label='普通')},items={},sources={},secrets={},last_daily_run=None)
        srv=NS(store=NS(locked=contextlib.nullcontext,load=lambda fd:('v',state)),activity=w,online=True,local_only=False,version='5',settings_view=lambda s:{},switch_status=lambda s:{},reader=NS(hosts=lambda:[]))
        def views(*args):return [dict(id=ID,kind='token',label='Gemini CLI 登录',service='other',sensitive=False,check=dict(state='manual',reason=''),log=[],tags=[],base_url='',fields={},provider='other')]
        with contextlib.ExitStack() as stack:
            for obj,k,v in [(api,'require_device','d'),(api,'upgrade',None),(api,'alerts',([],None)),(api,'add_probe_now',None),(si,'yaoshi',None),(si,'paired',False)]:
                stack.enter_context(patch.object(obj,k,return_value=v))
            stack.enter_context(patch.object(si,'views',side_effect=views))
            owner=stack.enter_context(patch.object(si,'owner',return_value=True))
            w.clients=[{'source':'Codex','input':5}]
            def projected():
                data=api.Service.dispatch_v2(srv,'GET','/v2/overview',None,{},time.monotonic()+5)
                self.assertEqual('client_activity' in data,owner.return_value)
                return data['items']
            items,_=report.annotate(projected());self.assertEqual(items[0]['activity_usage']['tokens'],456)
            owner.return_value=False; x=projected()[0];self.assertTrue(x['usage_owner_required']);self.assertNotIn('activity_usage',x)
            state['devices']['d']['label']='AI 接入 测试';self.assertNotIn('activity_usage',projected()[0])
    def test_owner(self):
        state={'devices':{'d':dict(label='普通')},'secrets':{ID:dict(kind='platform')},'items':{}}
        srv=NS(store=NS(locked=contextlib.nullcontext,load=lambda fd:('v',state)))
        with patch.object(si,'require_device',return_value='d'),patch.object(si,'owner',return_value=False),self.assertRaises(vault.HttpError) as caught:
            si.handle(srv,'/v2/items/'+ID+'/check',None,{'what':['models','quota']})
        self.assertEqual((caught.exception.status,caught.exception.code),(403,'owner_required'))
    def test_guard(self):
        h=NS(headers=Message(),server=NS(folder=self.p),local=lambda:False);h.headers['Host']='my.invalid'
        with patch.object(web,'settings',return_value='https://my.invalid'):
            with self.assertRaises(vault.HttpError) as caught: web.Handler.guard(h,True)
            self.assertEqual(caught.exception.code,'invalid_origin')
            h.headers['Origin']='https://my.invalid'; h.headers['X-KV']='1'; web.Handler.guard(h,True)
            h.headers['Host']='second.invalid'
            with self.assertRaises(vault.HttpError) as caught: web.Handler.guard(h,False)
            self.assertEqual(caught.exception.code,'invalid_host')
    def test_http(self):
        for status,text,cause in [(403,'今日无权限','other'),(403,'daily quota access denied','other'),(429,'daily limit exceeded','quota_daily'),(403,'当日额度已用完','quota_daily'),(401,'','rejected'),(429,'','rate_limited')]:
            self.assertEqual(si._refused(status,text.encode())[1],cause)
        self.assertNotIn('不接受从这个地址',web.WORDS[403])
if __name__=='__main__':unittest.main(verbosity=2)
