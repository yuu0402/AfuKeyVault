#!/usr/bin/env python3
"""Offline browser regression: only synthetic public views; no real API, storage or clipboard."""
from pathlib import Path
from playwright.sync_api import sync_playwright
import sys, subprocess
here = Path(__file__).resolve().parent
web = here.parent / "web"
script = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else web/'app.js'
subprocess.run(['node','--check',str(script)],check=True)
def item(i, kind, service='other', state='manual', label=None, **extra):
    view = dict(state=state, word=state, balance=dict(text='', state='unknown'), why='', history=[], rank=1,
                vendor='Anthropic' if kind=='api_key' else service, copy=False, flagship=False)
    check = dict(state={'good':'ok','dead':'bad'}.get(state,state), reason='')
    return dict(id=i, kind=kind, service=service, label=label or i, base_url='', check=check, view=view,
                tags=[], fields={}, models=[], username='', note='', masked_key='', **extra)
def login(i, kind, name, expired=False):
    u = dict(name=name, vendor=name.lower(), plan='Plus' if expired else 'Pro',
             state='expired' if expired else 'ok', word='登录过期' if expired else '能用', reason='模拟数据',
             windows=[] if expired else [dict(name='5 小时',used=23,remaining=77,model=''),dict(name='本周',used=0,remaining=100,model='')])
    return item(i,kind,state='dead' if expired else 'good',account_usage=u)
def snapshot(items):
    groups, counts = {}, dict(good=0)
    for x in items:
        v=x['view']
        g=groups.setdefault(v['vendor'],dict(name=v['vendor'],money={},counts=dict(good=0),total=0))
        g['total']+=1
        if x['kind']=='api_key':
            for counter in (g['counts'],counts):
                counter[v['state']]=counter.get(v['state'],0)+1
    return dict(items=items,summary=dict(total=len(items),ai_total=sum(counts.values()),counts=counts,vendors=list(groups.values())))
accounts = [login('work','other','Codex'),login('old','api_key','Claude',True),
            item('cli','token',label='Gemini CLI 登录'),item('custom','other'),login('second','api_key','Claude')]
accounts[3]['tags']=['AI账号:Example']
key=item('key','api_key',state='good',label='Claude API Key')
others=[item('gh0','token','github','dead'),item('gh1','token','github','good',label='工作库'),
        item('fo','platform','fofa',sensitive=True),item('no','platform','shodan','dead'),
        item('lab','token','gitlab','good'),item('cf','token','cloudflare','good'),item('note','note',label='Claude 登录笔记')]
mixed=accounts+[key]+others
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='chrome',headless=True,args=['--disable-background-networking'])
    for width in [390,1280,320]:
        page=b.new_page(viewport={'width':width,'height':900},service_workers='block')
        page.set_default_timeout(3500)
        errors=[]; unexpected=[]
        page.on('pageerror',lambda e: errors.append(str(e)+' '+str(e.stack)))
        def reply(r):
            req=r.request
            path=req.url.removeprefix('https://fixture.invalid')
            files={'/':web/'index.html','/app.js':script,'/style.css':web/'style.css'}
            if req.method!='GET': unexpected.append((path,req.method));return r.abort()
            if path in files: return r.fulfill(path=files[path])
            if path=='/api/overview': return r.fulfill(json=snap)
            if path not in ['/v5/gateway/status','/v5/insights','/favicon.ico','/manifest.webmanifest','/icon-180.png','/icon-512.png']: unexpected.append(path)
            return r.fulfill(status=404,json={})
        page.route('**/*',reply)
        def load(items,legacy=False):
            global snap
            snap=snapshot(items)
            if legacy: del snap['summary']['ai_total']
            page.goto('https://fixture.invalid/')
            page.wait_for_load_state('networkidle')
            assert not errors,errors
            assert not unexpected,unexpected
        loc=page.locator
        js=page.evaluate
        def check():
            assert not errors,errors
            assert not unexpected,unexpected
        old=login('oldcl','other','Claude')
        w=old['account_usage']
        w.update(cause='temporary',stale=True,last_success_at='2026-01-02T03:04:05Z',
                 reason='刚才没查成：暂时无法查询，数字是上次查到的',
                 windows=[dict(name='5 小时',used=100,remaining=0,model='')])
        old['membership']=dict(total=100,remaining=0,unit='%',sources={'remaining':'official'})
        load([old])
        result=js("""() => {
          const x=byId('oldcl'), u=x.account_usage, detail=usagePart(x).innerText || usagePart(x).textContent;
          const stale={...x,account_usage:null,kind:'platform',service:'other',check:{state:'bad',cause:'rate_limited'}};
          const ago=new Date(Date.now()-10000).toISOString();
          const win=win=>({...x,account_usage:{...u,stale:false,cause:'ok',last_success_at:new Date().toISOString(),windows:[win]}});
          const ended=win({name:'5 小时',used:100,resets_at:ago});
          const missing=win({name:'5 小时'});
          const almost=win({name:'5 小时',used:99.99});
          const full=win({name:'5 小时',used:100});
          const model=win({name:'单模型',used:100,model:'demo'});
          const z=win({name:'每周',used:0});
          const multi={kind:'platform',service:'other',membership:{remaining:1,total:100,unit:'次',balances:{'次':1,'积分':93}}};
          return {
            staleFlag:!spent(x)&&!trouble(x)&&!detail.includes('用完了')&&detail.includes('上次')&&usageState(x).dot!=='good',
            reset:!spent(ended)&&!usagePart(ended).textContent.includes('用完了')&&usagePart(ended).textContent.includes('待更新'),
            missing:!usageSide(missing).text.includes('重置')&&usagePart(missing).textContent.includes('暂无读数'),
            near:usageSide(almost).text!=='100%'&&!spent(almost),
            full:usageState(full).dot==='arrears'&&usagePart(full).textContent.includes('用完了'),
            model:usageState(model).dot!=='arrears'&&!spent(model),
            zero:usageSide(z).text==='0%'&&!spent(z),
            rate:!spent(stale)&&!trouble(stale)&&otherSide(stale).faint,
            multi:!trouble(multi)&&!spent(multi)&&otherSide(multi).small.includes('另有'),
            single:!!trouble({kind:'platform',membership:{remaining:0,total:20}}),
            manual:!!trouble({...stale,membership:{remaining:0,total:20,sources:{remaining:'manual'}}}),
            gh:!trouble({kind:'token',service:'github',membership:{remaining:0,total:10,sources:{remaining:'official'}}})
          };
        }""")
        print('Quota assertions',width,result,flush=True)
        assert all(result.values()),result
        summary=loc('.overview-sync')
        assert summary.count()==1 and '同步' in summary.inner_text()
        assert js("Array.from(document.querySelectorAll('.overview-sync,.front,.signins')).every(el=>el.scrollWidth<=el.clientWidth+1)")
        reads=[]
        def refuse(r):
            reads.append(r.request.method)
            r.fulfill(status=403,json={'error':'invalid_origin','message':'页面来源不匹配'})
        page.route('**/api/overview',refuse)
        summary.locator('button').click()
        loc('.banner').wait_for()
        assert '来源' in loc('.banner').inner_text() and '上次' in loc('.banner').inner_text()
        assert js("byId('oldcl').id==='oldcl'") and reads==['GET'],reads
        page.unroute('**/api/overview',refuse)
        def invalid(r): r.fulfill(status=200,content_type='text/html',body='not an overview')
        page.route('**/api/overview',invalid)
        js('load(true)')
        assert '格式' in loc('.banner').inner_text() and js("!!byId('oldcl')")
        page.unroute('**/api/overview',invalid)
        def offline(r): r.abort()
        page.route('**/api/overview',offline)
        js('load(true)')
        assert '内网' in loc('.banner').inner_text()
        page.unroute('**/api/overview',offline)
        loc('.banner button').click()
        loc('.banner').wait_for(state='detached')
        assert js("!!byId('oldcl')") and '同步' in summary.inner_text()
        # A second successful read must win even if the first resolves later.
        assert js("""async () => {
          const real=window.fetch, queued=[];
          window.fetch=(url,opts)=>url==='/api/overview'?new Promise(resolve=>queued.push(resolve)):real(url,opts);
          const snap=label=>new Response(JSON.stringify({...data,items:data.items.map(x=>({...x,label}))}));
          try {
            const a=load(true), b=load(true);
            queued[1](snap('newer')); await b;
            queued[0](snap('older')); await a;
            return byId('oldcl').label==='newer';
          } finally {window.fetch=real;}
        }""")
        def logged_out(r): r.fulfill(status=401,json={'message':'请登录'})
        page.route('**/api/overview',logged_out)
        js('load(true)')
        assert js("!data && !app.querySelector('.front') && !!app.querySelector('.login')")
        page.unroute('**/api/overview',logged_out)
        check()
        print('PASS',width,'px: cached quota, expiry, partial quotas, overview GET, 403, HTML response, offline, retry',flush=True)
        sh=item('sh','platform','shodan','good', membership=dict(remaining=0,unit='次',balances={'次':0,'扫描积分':3,'解锁次数':2}))
        cli=item('cli','token',label='Gemini CLI 登录',activity_usage=dict(source='Gemini CLI',period='上次会话',at='2021-03-04T02:23:00Z',requests=0,tokens=456))
        gem=item('gem','api_key',state='good',provider='gemini')
        load([sh,cli,gem])
        checks=js("""() => {
          const f=otherFields('token',null,{service:'cloudflare_global'});
          const mail=f.view.querySelector('[aria-label="Cloudflare 注册邮箱"]');
          const key=f.view.querySelector('[aria-label="Global API Key"]');
          key.value='a'.repeat(37);
          const missing=!!f.read().wrong;
          mail.value='test@example.invalid';
          const ok=f.read().body;
          const cf=otherFields('token',null,{service:'cloudflare'});
          cf.secret.value='cfat_'+'Z'.repeat(44);
          const needs=!!cf.read().wrong;
          cf.view.querySelector('[aria-label="账户 ID"]').value='b'.repeat(32);
          const result=cf.read().body;
          const gh=otherFields('token',null,{service:'github'});
          gh.secret.value='github_pat_'+'X'.repeat(24);
          const tok=gh.read().body;
          const locked=guardPart({kind:'token',service:'cloudflare_global',ai_allowed:false,ai_source:'unavailable'});
          const gate=guardPart({kind:'token',service:'github',ai_allowed:false,ai_source:'default'});
          return [missing,ok.service==='cloudflare_global',ok.username===mail.value,!ok.account,needs,result.account.length===32,tok.service==='github',!locked.querySelector('button'),gate.querySelector('button').getAttribute('aria-checked')==='false',providerEnv(tok).includes('GH_TOKEN')];
        }""")
        assert all(checks),checks
        print('PASS',width,'px: GitHub / Cloudflare token / Global Key, owner gate and required fields')
        assert js("() => { data.client_activity=[{source:'Codex',requests:332,input:52005610,output:104563,at:new Date().toISOString()}];const el=clientPart();document.querySelector('.front-col').append(el);return el.textContent.includes('52,005,610') && el.scrollWidth<=el.clientWidth+1 }")
        assert js("""() => {
          const saved=data.client_activity, at=new Date().toISOString();
          data.agy_enabled=false;data.google_usage=[{google:true,source:'Antigravity',period:'本机登录',at,windows:[
            {group:'Gemini',window:'5 小时',fraction:0,reset:new Date(Date.now()+86400000).toISOString()},
            {group:'Gemini',window:'每周',fraction:.653},{group:'Claude / GPT',window:'每周',fraction:null},
            {group:'其他',window:'每日',fraction:1,reset:'2022-01-01T00:00:00Z'}]},
            {google:true,source:'AI Studio',period:'项目共享',at,project:'sample-project',requests:0,
            readings:[{label:'a'.repeat(225),value:0,kind:'上限',at}]},
            {google:true,source:'Vertex AI',reason:'权限不足'}];
          const el=clientPart();document.querySelector('.front-col').append(el);
          el.querySelector('details').open=true;
          const t=el.textContent, card=coveragePanel().textContent, good=el.scrollWidth<=el.clientWidth+1;
          const tpl=sourcePart({...byId('gem'),usage_capability:{vendor:'Gemini',mode:'需绑定'}}).textContent;
          el.remove();delete data.agy_enabled;delete data.google_usage;data.client_activity=saved;
          return good && ['Antigravity','剩余 0%','剩余 65.3%','Claude / GPT','未知','等待刷新','权限不足',
              '52,005,610','AI Studio','上限','0 次'].every(w=>t.includes(w)) &&
              !t.includes('NaN') && card.includes('开启自动查询') && card.includes('Vertex AI') && tpl.includes('google-projects.json');
        }""")
        print('PASS',width,'px: Antigravity windows, Studio quota and Vertex status')

        assert js("!trouble(byId('sh')) && !spent(byId('sh')) && !quotaOfPlan(byId('sh')).low")
        assert js("quotaOfPlan({membership:{remaining:0,total:100}}).out && !quotaOfPlan({service:'shodan',membership:{remaining:0}}).out")
        assert js("!trouble({kind:'platform',check:{state:'bad',cause:'other'}}) && !!trouble({kind:'platform',check:{state:'bad',cause:'rejected'}})")
        assert js("meterPart(byId('gem')).textContent.includes('Key UID') && meterPart({...byId('gem'),usage_owner_required:true}).textContent.includes('所有者')")
        assert js("meterPart({...byId('gem'),provider:'other',usage_paused:true}).textContent.includes('已关闭')")
        assert js("!amount({...byId('gem'),activity_usage:byId('cli').activity_usage})")
        assert js("""async () => {
          const url='https://ark.cn-beijing.volces.com/api/plan/v3';
          const x={...byId('gem'),base_url:url,provider:'ark',activity_usage:null};
          const a={product:'agent-plan',tier:'medium',periods:[{label:'5h',percent:100,reset_at:'2021-01-01T01:00:00Z'},
            {label:'weekly',percent:0,used:0,total:1000},{label:'monthly',percent:99.99}]};
          const y={...x,activity_usage:{at:new Date().toISOString(),ark:a}};
          const el=meterPart(y);document.querySelector('.front-col').append(el);
          const s=el.innerText;
          const ok=el.scrollWidth<=el.clientWidth+1;el.remove();
          const form=meterPart(x), input=form.querySelector('input');
          const dt=new DataTransfer();
          dt.items.add(new File([JSON.stringify({viewer:{name:'PRIVATE'},items:[{model:'doubao-seed-1-6',
             free_usage:{remaining:0},resource_packs:[{type:'FreeInference',remaining:-3}]}]})],'ark.json'));
          input.files=dt.files;input.dispatchEvent(new Event('change'));
          for(let i=0;i<50 && !form.textContent.includes('剩余');i++) await new Promise(r=>setTimeout(r,10));
          return ok && s.includes('重置时间') && s.includes('已用 0%') && s.includes('99.99%') &&
            s.includes('AFP') && !s.includes('100%') && !amount(y) && guessOfficial('',url,'')[1]===url &&
            !meterPart({...x,usage_owner_required:true}).querySelector('input') &&
            form.textContent.includes('剩余 -3') && form.textContent.includes('剩余 0') && !form.textContent.includes('PRIVATE');
        }""")
        print('PASS',width,'px: Ark windows, expiry, file preview, privacy and resource packs')
        assert js("""() => {
          const at=new Date().toISOString(), url='https://tokenhub.tencentmaas.com/plan/v3';
          const c={mode:'需绑定',detail:'云账户与套餐',vendor:'hunyuan',sources:['tc-plan','tc-wallet']};
          const x={...byId('gem'),id:'a'.repeat(32),base_url:url,usage_capability:c,activity_usage:null,
            usage_reports:[{mode:'tc-plan',at,source:'云端查询',report:{rows:[['累计已用','0','Credits']]}},
                           {mode:'tc-wallet',reason:'需核对登录'}],
            response_rates:{at,windows:[{unit:'requests',total:30,remaining:0,reset:'2001-01-01T00:00:00Z'}]}};
          const el=sourcePart(x); document.querySelector('.front-col').append(el);
          el.querySelector('details').open=true;
          const ok=el.scrollWidth<=el.clientWidth+1 && el.textContent.includes('0 Credits') &&
            el.textContent.includes('已过重置时间') && el.textContent.includes('需核对登录') &&
            el.textContent.includes('.tc-plan.json') && usageStatus(x)==='需核对' &&
            !sourcePart({...x,usage_owner_required:true}) && !sourcePart({...x,usage_paused:true}) &&
            guessOfficial('',url,'')[1]===url && !planHome('https://tokenhub.tencentmaas.com.invalid/plan/v3');
          el.remove();
          const list=data.items; data.items=[x,{...x,id:'b',usage_reports:[],response_rates:null,view:{balance:{}}}];
          const panel=coveragePanel();data.items=list;
          return ok && panel.textContent.includes('共 2 条') && panel.textContent.includes('待绑定') && panel.textContent.includes('需核对');
        }""")
        print('PASS',width,'px: usage coverage, numeric zero, partial errors, plan URL and owner gate')
        assert js("""() => {
          const g={installed:true,enabled:true,state:'ready',tools:[{active:true}],models_total:2,
             models:{auto:'auto'},channel_totals:{total:2,tested:1},telegram:'online'};
          const el=gatewayCheck(g); document.querySelector('.front-col').append(el);
          const ok=el.scrollWidth<=el.clientWidth+1 && el.textContent.includes('仍需客户端实测') &&
            el.textContent.includes('轮询正常') && el.textContent.includes('含失败') &&
            gatewayCheck({...g,unread:true}).textContent.includes('不能判断') &&
            gatewayCheck({...g,models:{},models_total:0}).textContent.includes('冷却') &&
            gatewayCheck({...g,tools:[]}).textContent.includes('先给工具发钥匙') &&
            gatewayCheck({...g,telegram:'conflict'}).textContent.includes('Webhook');
          el.remove(); return ok;
        }""")
        print('PASS',width,'px: gateway readiness and private bot state')
        assert js("""() => {
          const entries=Object.fromEntries(Array.from({length:7}, (_,i)=>['2026-12-2'+i,{}]));
          entries['2026-12-21']={USD:{actual:10000,estimated:300,held:4}, CNY:{actual:20000,estimated:0,held:0}};
          entries['2026-12-22']={USD:{actual:500,estimated:200,held:0}};
          const g={ledger_week:entries}, el=ledgerWeek(g);
          document.querySelector('.front-col').append(el); el.open=true;
          const ok=el.scrollWidth<=el.clientWidth+1 && el.textContent.includes('USD 已计量 0.010500') &&
            el.textContent.includes('CNY 已计量 0.020000') && el.textContent.includes('估算 0.000500') &&
            el.textContent.includes('预占 0.000004') && el.textContent.includes('无记录') &&
            !ledgerWeek({...g,unread:true}) && ledgerWeek({ledger_week:null}).textContent.includes('不可读');
          el.remove(); return ok;
        }""")
        print('PASS',width,'px: seven-day owner ledger')
        assert js("""() => {
          const route_health={healthy:0, standby:1, cooling:3, busy:2, untested:8, blocked:5};
          const g={installed:true,enabled:true,state:'ready',tools:[{active:true}],telegram:'online',route_health};
          const el=gatewayCheck(g);
          document.querySelector('.front-col').append(el); el.querySelector('details').open=true;
          const ok=el.scrollWidth<=el.clientWidth+1 && el.textContent.includes('仅剩备用渠道') &&
            el.textContent.includes('冷却 3') && el.textContent.includes('/health') &&
            !gatewayCheck({...g,unread:true}).textContent.includes('仅剩备用') &&
            !gatewayCheck({...g,enabled:false}).textContent.includes('仅剩备用');
          el.remove();return ok;
        }""")
        print('PASS',width,'px: route health')
        assert js("""() => {
          for (const kind of ['nezha','quark_cookie','drive115_cookie','ssh']) {
            const f=otherFields(kind,null,{});
            f.secret.value='fixture-only';
            if (kind==='nezha') {
              if (!f.read().wrong) return false;
              f.view.querySelector('[aria-label="面板地址"]').value='https://panel.example.invalid';
            }
            if (kind==='ssh') f.view.querySelector('[aria-label="登录用户名"]').value='demo';
            else if (f.secret.type!=='password') return false;
            const b=f.read().body;
            if (!b || b.kind!==kind || b.api_key!=='fixture-only' || (kind==='ssh' && b.username!=='demo')) return false;
            if (!KEPT(kind).includes('仅所有者') || guardPart({kind,ai_allowed:false,ai_source:'unavailable'}).querySelector('button')) return false;
          }
          return true;
        }""")
        print('PASS',width,'px: sealed profiles')
        z=loc('.front .quick-keys').inner_text()
        assert '用完' not in z and all(x in z for x in ['查询积分 0','扫描积分 3','解锁次数 2']),z
        info=loc('.front .signins').inner_text()
        assert '0 次' in info and '上次会话' in info,info
        loc('.signins [data-id="cli"] button').click()
        text=js('sheet.textContent'); assert '456' in text and '旧数据' in text and 'Gemini CLI' in text,text
        js('closeDetail()');check()
        sh['check']['owner_required']=True
        load([sh,cli,gem])
        assert not js("checkable(byId('sh'))")
        loc('.quick-keys [data-plat="platform:shodan"] .line-open').click()
        text=js('sheet.textContent'); assert '所有者权限' in text and '去官方查一次' not in text and '扫描积分' in text and '用完' not in text,text
        check()
        print('PASS',width,'px Gemini, Shodan, owner, rejected vs unknown, separate counters')
        load(mixed)
        home=loc('.front')
        assert home.count()==1, loc('body').inner_text()[:600]
        info=home.locator('.signins').inner_text()
        assert all(x in info for x in ['Codex','Claude','Gemini','Example','23%','0%','登录过期','Pro']),info
        assert not loc('.signins .copy').count()
        assert js('core().map(x=>x.id)')==['key'] and js('goodKeys()')==1
        assert js('keyVendors().map(g=>[g.total,g.counts.good])')==[[1,1]]
        assert js('otherEntries().length')==len(others)
        assert js('entries().filter(x=>matches(x,{}, "Codex")).map(x=>x.id)')==['work']
        assert js("entries().filter(x=>matches(x,{cat:'signin'},'')).length")==5
        assert js("catOf(byId('note'))==='misc' && catOf(byId('key'))==='ai'")
        assert js("data.items.map(x=>[x.id,x.kind,x.service])")==[[x['id'],x['kind'],x['service']] for x in mixed]
        assert js("Array.from(document.querySelectorAll('.front .part')).every(el=>el.scrollWidth<=el.clientWidth+1)")
        assert js("""() => {const a=document.querySelector('.signins').getBoundingClientRect(), b=document.querySelector('.quick-keys').getBoundingClientRect(); return a.bottom<=b.top+1 || b.left>=a.right}""")
        assert loc('.quick-keys [data-plat]').count()==4
        assert not loc('[data-plat="platform:shodan"] .copy').count()
        loc('.quick-keys .more-toggle').click()
        assert loc('.quick-keys [data-plat]').count()==5
        assert not loc('[data-plat="platform:shodan"] .copy').count()
        js("window.copies=[];copySecret=x=>window.copies.push(x.id);void 0")
        for k in ['token:github','platform:fofa']:
            loc('.quick-keys [data-plat="'+k+'"] .copy').click()
        assert js("window.copies")==['gh1','fo']
        loc('.signins [data-id="work"] button').click()
        check()
        assert js("openId==='work' && !sheet.hidden")
        js('closeDetail()')
        loc('.signins h2 button').click()
        check()
        assert loc('.signins .row').count()==5 and loc('.by-vendor').count()==0
        loc('.signins [data-id="old"] button').click()
        check()
        assert js("selected==='old'")
        js("closeDetail();go('home')")
        loc('.quick-keys [data-plat="token:github"] .line-open').click()
        check()
        assert js("pushed.plat==='token:github'")
        js("pop()")
        loc('.quick-keys [data-plat="platform:fofa"] .line-open').click()
        check()
        assert js("openId==='fo'")
        js("closeDetail();go('all')")
        assert loc('.signins .row').count()==5
        assert loc('.by-vendor [data-id="work"]').count()==0
        js("go('report')")
        check()
        sample=[login('c'+str(n),'other','Codex') for n in range(4)] + [login('a'+str(n),'api_key','Claude',True) for n in range(5)]
        load(sample+[key])
        assert '5 个登录过期' in loc('.signins h2').inner_text()
        assert 'Claude' in loc('.signins').inner_text() and 'Codex' in loc('.signins').inner_text()
        assert js('core().length===1 && goodKeys()===1')
        assert js('Math.min(...Array.from(document.querySelectorAll(".front .part")).map(x=>x.getBoundingClientRect().top)) < 230')
        loc('.signins h2 button').click()
        assert loc('.signins .row').count()==9
        future=login('future','other','NewAI')
        future['account_usage'].update(state='waiting',word='未测出',windows=[])
        load([future,item('api','other',label='Gemini CLI API Key'),item('record','account',label='Cursor')])
        assert 'NewAI' in loc('.signins').inner_text() and '未测出' in loc('.signins').inner_text()
        assert js("catOf(byId('api'))==='misc' && catOf(byId('record'))==='signin'")
        assert '%' not in loc('.signins').inner_text()
        load(accounts)
        assert loc('.front .signins').count()==1 and not loc('.front .whole-lot,.front .others').count()
        load(others)
        assert loc('.front .quick-keys').count()==1 and not loc('.front .signins').count()
        load([others[-1]])
        assert loc('.front .others').count()==1
        load([key])
        assert loc('.usable').count()==1 and not loc('.signins,.quick-keys').count()
        load([key],True)
        assert loc('.usable').count()==1
        load([])
        assert not loc('.front .signins,.front .quick-keys').count()
        check()
        print('PASS',width,'px: mixed, account-only, service-only, key-only, legacy, empty; details, groups, copy dispatch stub, report, search, counts')
        page.close()
    b.close()
