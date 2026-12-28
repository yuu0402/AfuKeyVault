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
    def agy(self):
        buckets = [dict(window='weekly', remaining_fraction=0, reset_time=m.stamp(T+60)),
                   dict(window='5h', remaining_fraction=.653, reset_time='bad')]
        groups = [dict(name='Gemini Models', buckets=buckets),
                  dict(name='Claude and GPT models', buckets=[dict(window='weekly')])]
        return dict(status='SUCCESS', response='private', usage=dict(total_tokens=99),
                    command=dict(name='usage', data=dict(groups=groups)))

    def test_agy_whitelist(self):
        doc = self.agy()
        result = m.agy_report(doc, T, 'test')
        self.assertNotIn('private', str(result))
        self.assertNotIn('tokens', str(result))
        a,b,c = result['windows']
        self.assertEqual((a['group'],a['window'],a['fraction'],a['reset']),('Gemini','每周',0,m.stamp(T+60)))
        self.assertEqual((b['window'],b['fraction'],b['reset']),('5 小时',.653,None))
        self.assertEqual((c['group'],c['fraction']),('Claude / GPT',None))
        for n in (False, -1, 1.1, '0', None, float('nan')):
            doc['command']['data']['groups'][0]['buckets'][0]['remaining_fraction']=n
            self.assertIsNone(m.agy_report(doc,T,'test')['windows'][0]['fraction'])
        with self.assertRaises(m.Unavailable):
            m.agy_report(dict(doc,status='FAILED'),T,'test')
        with self.assertRaises(ValueError):
            m.snapshot(doc,T)

    def test_agy_invocation(self):
        exe = self.p/'.local/bin/agy'
        exe.parent.mkdir(parents=True)
        exe.touch(mode=0o700)
        def proc(data):
            return NS(returncode=0, stdout=data)
        # Docker mounts /tmp noexec. Model both permission outcomes for the simulated executable.
        with patch.object(m.Path,'home',return_value=self.p), patch.object(m.subprocess,'run') as run, patch.object(m.os,'access',return_value=False) as access:
            self.assertIn('reason',m.local_agy()[0])
            access.assert_called_once_with(exe,m.os.X_OK)
            run.assert_not_called()
            access.return_value=True
            help_text = proc('  usage  查看用量'.encode())
            run.side_effect=[help_text,proc(json.dumps(self.agy()).encode())]
            self.assertEqual(m.local_agy()[0]['windows'][0]['fraction'],0)
            self.assertEqual(run.call_args.args[0],[str(exe),'usage','--json'])
            self.assertEqual(run.call_args.kwargs['stdin'],m.subprocess.DEVNULL)
            run.side_effect=[proc(b'no subcommand')]
            self.assertIn('reason',m.local_agy()[0])
            self.assertEqual(run.call_count,3)
            run.side_effect=[help_text,m.subprocess.TimeoutExpired('agy',25)]
            self.assertIn('超时',m.local_agy()[0]['reason'])
            exe.chmod(0o777)
            self.assertIn('reason',m.local_agy()[0])
            self.assertEqual(run.call_count,5)

    def test_agy_collection(self):
        with patch.dict(m.os.environ,AFU_AGY_USAGE=''):
            w=m.Meter(local_clients=True)
        w.root=self.p/'absent'
        r=m.agy_report(self.agy(),T,'test')
        with patch.object(m,'local_agy',return_value=[r]) as local,patch.object(m,'client_activity',return_value=[]):
            w.poll_agy()
            local.assert_not_called()
            w.poll_agy(True)
            for _ in range(100):
                if not w.agy_busy: break
                time.sleep(.01)
            w.poll_agy()
            self.assertEqual(w.google_view()['google_usage'],[r])
            self.assertEqual(w.client_view(),[])
            w.poll_agy(False)
            self.assertNotIn('google_usage',w.google_view())
            w.local_clients=False
            w.poll_agy(True)
            local.assert_called_once()
            w.root=self.p
            file=self.p/'antigravity.json'
            file.write_text(json.dumps(self.agy()))
            file.chmod(0o644)
            w.collect([])
            self.assertIn('0600',w.google_view()['google_usage'][0]['reason'])
            file.chmod(0o600)
            w.collect([])
            self.assertEqual(w.google_view()['google_usage'][0]['period'],'文件快照')
            self.assertNotIn('private',str(w.google_view()))

            w.local_clients=True
            w.agy_enabled=True
            w.agy_results=[m.missing('Antigravity','unavailable')]
            self.assertEqual(w.google_view()['google_usage'][1]['period'],'文件快照')
            w.agy_results=[r]
            self.assertEqual(w.google_view()['google_usage'],[r])

    def test_agy_owner_toggle(self):
        activity=NS(local_clients=True,host_cli=True,poll_agy=Mock())
        state=dict(devices={'d':dict(label='普通')})
        store=NS(locked=contextlib.nullcontext,load=lambda fd:('vid',state))
        api=NS(online=True,store=store,activity=activity)
        h=NS(path='/v5/antigravity',command='POST',guard=Mock(),headers=Message(),assistant=False,
             server=NS(api=api),body=lambda:{'enabled':True},session=lambda:('auth','d'),answer=Mock())
        with patch.object(web,'require_device',return_value='d'),patch.object(si,'owner',return_value=False) as owner:
            web.Handler.handle_one(h)
            self.assertEqual(h.answer.call_args.args[1],403)
            owner.return_value=True
            h.assistant=True
            web.Handler.handle_one(h)
            self.assertEqual(h.answer.call_args.args[1],403)
            h.assistant=False
            h.body=lambda:{'enabled':1}
            web.Handler.handle_one(h)
            self.assertEqual(h.answer.call_args.args[1],400)
            activity.poll_agy.assert_not_called()
            h.body=lambda:{'enabled':True}
            web.Handler.handle_one(h)
            activity.poll_agy.assert_called_once_with(True)
            self.assertEqual(h.answer.call_args.args[0],{'ok':True})

    def test_latest_unlimited(self):
        limit=self.quota_page(True,-1)
        limit['timeSeries'][0]['points'].append(dict(interval=dict(endTime=m.stamp(T-86400)),value=dict(int64Value='100')))
        _,f=call({},limit,{})
        with patch.object(m,'google_session',side_effect=f):
            r=m.project_report(DOC['project'],'vertex',T,float('inf'))
        self.assertEqual(r['readings'],[])
        self.assertIn('reason',r)

    def quota_page(self, limit, n, host='aiplatform.googleapis.com'):
        label = dict(quota_metric=host+'/test',limit_name='per-minute',method='generate')
        metric = dict(type='serviceruntime.googleapis.com/quota/'+('limit' if limit else 'rate/net_usage'),labels=label)
        r = dict(type='consumer_quota',labels=dict(project_id=DOC['project'],service=host,location='global'))
        points = [dict(interval=dict(startTime=m.stamp(T-60),endTime=m.stamp(T)),value=dict(int64Value=str(n)))]
        return dict(timeSeries=[dict(resource=r,metric=metric,metricKind='GAUGE' if limit else 'DELTA',points=points)])

    def test_studio_and_vertex(self):
        vertex = page(7)
        labels = vertex['timeSeries'][0]['resource']['labels']
        labels['service']='aiplatform.googleapis.com'
        del labels['credential_id']
        client,f=call(vertex,self.quota_page(True,250),self.quota_page(False,0),page(9),{},403)
        with patch.object(m,'google_session',side_effect=f):
            a=m.project_report(DOC['project'],'vertex',T,float('inf'))
            b=m.project_report(DOC['project'],'studio',T,float('inf'))
        self.assertEqual((a['requests'],b['requests']),(7,9))
        self.assertEqual([r['value'] for r in a['readings']],[250,0])
        self.assertNotIn('remaining',str(a))
        self.assertEqual(b['readings'],[])
        self.assertIn('权限',str(b['notes']))
        self.assertNotIn('credential_id',str(client.get.call_args_list))
        self.assertIn('generativelanguage.googleapis.com',str(client.get.call_args))
        self.assertIn('aiplatform.googleapis.com',str(client.get.call_args_list[0]))

    def test_quota_reject_partial(self):
        wrong=self.quota_page(False,15)
        wrong['timeSeries'][0]['points'][0]['interval']['startTime']=m.stamp(T-180)
        client,f=call(page(3),dict(self.quota_page(True,100),nextPageToken='another'),429,wrong)
        with patch.object(m,'google_session',side_effect=f):
            r=m.project_report(DOC['project'],'vertex',T,float('inf'))
        self.assertIn('reason',r)
        self.assertEqual(r['readings'],[])
        self.assertNotIn('requests',r)
        self.assertIn('限流',r['reason'])
        self.assertNotIn('100',r['reason'])

    def test_project_bindings(self):
        path=self.p/'google-projects.json'
        spec=dict(project=DOC['project'],services=['studio','vertex'])
        with patch.object(m,'google_session',side_effect=m.Unavailable('需要授权')) as session:
            for bad in [[spec,spec],[dict(spec,project='../file')],[dict(spec,services=['other'])],[dict(spec,key='private')]]:
                path.write_text(json.dumps(dict(projects=bad)))
                path.chmod(0o600)
                r=m.google_file(path,float('inf'))
                self.assertIn('reason',r[0])
                self.assertNotIn('private',str(r))
            session.assert_not_called()
            path.write_text(json.dumps(dict(projects=[spec])))
            w=m.Meter(self.p)
            w.collect([])
            self.assertEqual([x['source'] for x in w.google_view()['google_usage']],['AI Studio','Vertex AI'])
            self.assertEqual(session.call_count,2)
            self.assertIn('授权',str(w.google_view()))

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
            w.google=[m.agy_report(self.agy(),T,'test')]
            def projected():
                data=api.Service.dispatch_v2(srv,'GET','/v2/overview',None,{},time.monotonic()+5)
                self.assertEqual('client_activity' in data,owner.return_value)
                self.assertEqual('google_usage' in data,owner.return_value)
                if owner.return_value:
                    self.assertEqual(data['google_usage'][0]['source'],'Antigravity')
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
