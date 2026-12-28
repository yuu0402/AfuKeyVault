"""Inventory, passive rate windows and opt-in cloud meters; no access to stored keys."""
import argparse
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

# An explicit decision for every provider; adding one requires an inventory test.
MODEL = {
    'glm':'余额、编程套餐或资源包', 'deepseek':'账户余额', 'moonshot':'余额或 Kimi Code 窗口',
    'minimax':'余额或套餐窗口', 'router':'账户和 Key 上限', 'Gemini':'Google 监控请求数 / 回执',
    'qwen':'云账户余额 / Token Plan 团队席位', 'hunyuan':'云账户余额 / TokenHub 个人版',
    'ark':'方舟套餐、模型包 / 云账户余额', 'qianfan':'百度云月账单 / 现金快照',
    'spark':'调用回执 / 分模型资源包快照', 'bedrock':'区域服务上限',
    'OpenAI':'响应限速窗口 / 回执', 'Anthropic':'响应限速窗口 / 回执',
    'Groq':'请求与 Token 限速窗口', 'Mistral':'回执', 'NVIDIA':'回执', 'Perplexity':'回执',
    'xAI':'回执 / 自备快照', 'stepfun':'回执', 'InternAI':'回执', 'silicon':'回执',
    'FOFA':'独立平台条目', 'relay':'兼容面板或回执', 'unknown':'未识别来源',
}
DIRECT = {'glm','deepseek','moonshot','minimax','router'}
RATES = {'OpenAI','Anthropic','Groq'}
CLOUD = {'aliyun':'qwen','tencent':'hunyuan','aws':'bedrock','volcengine':'ark'}
EXTERNAL = {
    'qwen':('ali-team','ali-wallet'), 'hunyuan':('tc-plan','tc-hy','tc-wallet'),
    'ark':('ve-wallet',), 'bedrock':('aws-limit',), 'qianfan':('bce-month',),
}
SERVICES = {
    '身份或有效期':'aws telegram slack discord',
    '接口频率':'github gitlab cloudflare huggingface',
    '仅手动':'cloudflare_global dnspod feishu dingtalk wecom other',
    '手动核对':'stripe',
    '云读数':'aliyun tencent volcengine',
    '不适用':'postgres mysql redis mongodb',
}
TYPES = set('nezha quark_cookie drive115_cookie api_key account token cloud membership other password payment dns bot webhook email ssh certificate vps database license totp recovery note platform'.split())
EXCLUDED = set('note email ssh certificate vps database totp recovery webhook'.split())
SIZE = 262144


class Unavailable(Exception):
    pass


def vendor(r):
    if r.get('kind') == 'cloud':
        return CLOUD.get(r.get('service'), 'unknown')
    if r.get('kind') != 'api_key':
        return 'unknown'
    from v5_state import official
    try:
        u = urlsplit(r.get('base_url') or '')
        if u.scheme != 'https' or u.query or u.fragment or u.hostname != u.netloc:
            return 'unknown'
        return official(u.hostname) or 'relay'
    except ValueError:
        return 'unknown'


def capability(r):
    import asset_types
    kind, service = r.get('kind'), r.get('service')
    if kind == 'platform' or service in asset_types.PLATFORMS:
        return dict(mode='独立平台', detail='以该平台详情的实际读数为准')
    if kind == 'api_key' or (kind == 'cloud' and service in CLOUD):
        name = vendor(r)
        mode = ('官方查询' if name in DIRECT else '需绑定' if name in EXTERNAL or name == 'Gemini'
                else '响应读数' if name in RATES else '面板或回执' if name == 'relay' else '回执或快照')
        return dict(mode=mode, detail=MODEL[name], vendor=name, sources=list(EXTERNAL.get(name, ())))
    if asset_types.display_kind(r) in asset_types.LOCAL_KINDS:
        return dict(mode='仅保管', detail='不登录、不探测，只按手填日期提醒到期')
    if kind in EXCLUDED:
        return dict(mode='不适用', detail='没有可归属的服务用量')
    if kind in ('membership','license'):
        return dict(mode='手动记录', detail='订阅、数量或到期时间')
    mode = next((k for k, values in SERVICES.items() if service in values.split()), '仅手动')
    if r.get('cf_global'):
        mode = '仅手动'
    return dict(mode=mode, detail='不作为账户余额')


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec='seconds')


def reset(text, now):
    if not isinstance(text, str) or not 0 < len(text) <= 48:
        return None
    try:
        if re.fullmatch(r'(?:[0-9]{1,8}(?:\.[0-9]{1,6})?(?:ms|[dhms])){1,5}', text):
            units = {'d':86400,'h':3600,'m':60,'s':1,'ms':.001}
            t = now + sum(float(n)*units[u] for n,u in re.findall(r'([0-9.]+)(ms|[dhms])', text))
        else:
            value = datetime.fromisoformat(text.replace('Z','+00:00'))
            if not value.tzinfo:
                return None
            t = value.timestamp()
        if now < t <= now+32*86400:
            return utc(t)
    except (ValueError, OverflowError, OSError):
        pass


def rates(name, header, now):
    """Only consume numeric response metadata during existing API calls."""
    if name not in RATES:
        return []
    out = []
    for unit in ('requests','tokens','input-tokens','output-tokens'):
        key = 'anthropic-ratelimit-'+unit+'-{}' if name == 'Anthropic' else 'x-ratelimit-{}-'+unit
        raw = [header(key.format(k), '') for k in ('limit','remaining','reset')]
        if not all(isinstance(v,str) and re.fullmatch('[0-9]{1,15}', v) for v in raw[:2]):
            continue
        limit, left = map(int, raw[:2])
        if 0 < limit and left <= limit:
            out.append(dict(unit=unit, total=limit, remaining=left, reset=reset(raw[2],now)))
    return out


def service_rates(name, headers, now):
    if not isinstance(headers,dict):
        return []
    if name=='gitlab':
        raw=[headers.get('ratelimit-'+k,'') for k in ('limit','remaining')]
        if all(isinstance(x,str) and re.fullmatch('[0-9]{1,12}',x) for x in raw):
            n,left=map(int,raw)
            ts=headers.get('ratelimit-reset','')
            end=utc(int(ts)) if isinstance(ts,str) and re.fullmatch('[0-9]{10}',ts) else None
            if 0<n and left<=n:
                return [dict(unit='requests',total=n,remaining=left,reset=end)]
        return []
    if name not in ('cloudflare','huggingface'):
        return []
    def parts(key):
        text=headers.get(key)
        if not isinstance(text,str) or len(text)>2048:
            return {}
        data={}
        for part in text.split(',')[:8]:
            tokens=[s.strip().strip('"') for s in part.split(';')]
            if tokens[0]=='fixed window':
                tokens=tokens[1:]
            if not tokens or not re.fullmatch('[a-zA-Z0-9_-]{1,64}',tokens[0]):
                continue
            data[tokens[0]]={s[0]:int(s[2:]) for s in tokens[1:] if re.fullmatch('[qrtw]=[0-9]{1,12}',s)}
        return data
    policy=parts('ratelimit-policy')
    out=[]
    for key,d in parts('ratelimit').items():
        total=policy.get(key,{}).get('q',0)
        if 0<total and 0<=d.get('r',-1)<=total and 0<=d.get('t',-1)<=86400*31:
            out.append(dict(unit='requests',total=total,remaining=d['r'],reset=utc(now+d['t'])))
    return out


def number(v, *, signed=False):
    if type(v) is Decimal and v.is_finite() and -12<=v.as_tuple().exponent<=15:
        v = format(v,'f')
    if type(v) not in (str,int,float,Decimal) or not re.fullmatch(r'-?(?:0|[1-9]\d{0,15})(?:\.\d{1,12})?',str(v)):
        raise ValueError
    n = Decimal(str(v))
    if abs(n) >= 2**53 or (not signed and n < 0):
        raise ValueError
    return format(n,'f')


def date(value):
    if type(value) is int and 0 < value <= 253402300799000:
        return utc(value/1000)
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)?)?',value):
        raise ValueError
    datetime.fromisoformat(value.replace('Z','+00:00'))
    return value


def options(mode, cfg, now):
    args = {
        'ali-team':['aliyun','modelstudio','GetSubscriptionStats','--version','2026-02-10','--region','cn-beijing'],
        'ali-wallet':['aliyun','bssopenapi','QueryAccountBalance','--region','cn-hangzhou'],
        've-wallet':['ve','billing','QueryBalanceAcct','--region','cn-beijing','--output','json'],
        'tc-wallet':['tccli','billing','DescribeAccountBalance','--output','json'],
        'bce-month':['bce','finance','QueryMonthlyProductBill','--billMonth',
                     datetime.fromtimestamp(now,timezone(timedelta(hours=8))).strftime('%Y-%m'),'--output','json'],
    }
    if mode in ('tc-plan','tc-hy','aws-limit'):
        region = cfg.get('region')
        if not isinstance(region,str) or not re.fullmatch('[a-z]{2}-[a-z]+(?:-[a-z]+)?(?:-[1-9])?',region):
            raise Unavailable('请明确指定服务地域')
        if mode == 'aws-limit':
            code = cfg.get('quota')
            if not isinstance(code,str) or not re.fullmatch('L-[A-Z0-9]{8}',code):
                raise Unavailable('请核对 Bedrock 的配额代码')
            return ['aws','service-quotas','get-service-quota','--service-code','bedrock',
                    '--quota-code',code,'--region',region,'--output','json','--no-cli-pager']
        return ['tccli','tokenhub','DescribeTokenPlanPersonalPackage','--version','2026-03-22',
                '--ProductType','personal' if mode=='tc-plan' else 'personal-hunyuan',
                '--region',region,'--output','json']
    return args[mode]


def project(mode, raw, cfg, now):
    """Only explicitly named fields cross to the vault. Never add accounts together."""
    if not isinstance(raw,dict) or raw.get('Error') or raw.get('error') or raw.get('Success') is False:
        raise ValueError
    out = []
    def add(label, value, unit='', signed=False):
        out.append([label,number(value,signed=signed),unit])
    def stamp(label, value):
        if value is not None:
            out.append([label,date(value),''])
    if mode.startswith('ali-'):
        if raw.get('Success') is not True:
            raise ValueError
        d = raw['Data']
        if mode == 'ali-wallet':
            unit = d['Currency']
            if unit not in ('CNY','JPY','USD'):
                raise ValueError
            add('账户可用',d['AvailableAmount'],unit,True)
            if 'AvailableCashAmount' in d:
                add('现金',d['AvailableCashAmount'],unit,True)
        else:
            seen = set()
            for seat in d['Items']:
                typ = seat['SeatType']
                if typ not in ('standard','pro','max') or typ in seen:
                    raise ValueError
                seen.add(typ)
                add(typ+' 剩余',seat['SeatRemainingCredits'],'Credits')
                for key,label,unit in [('SeatCredits',' 总额','Credits'),('TotalSeats',' 席位','席'),('AssignedSeats',' 已分配','席')]:
                    if key in seat:
                        add(typ+label,seat[key],unit)
                stamp(typ+' 刷新',seat.get('SeatRefreshTime'))
            if not seen:
                raise Unavailable('未返回席位，请核对团队订阅和权限')
            stamp('订阅截止',d.get('SubscriptionEndTime'))
    elif mode.startswith('tc-'):
        d = raw.get('Response',raw)
        if d.get('Error'):
            raise ValueError
        if mode == 'tc-wallet':
            add('账户可用',Decimal(number(d['RealBalance'],signed=True))/100,'CNY',True)
        else:
            if d['ProductType'] != ('personal' if mode=='tc-plan' else 'personal-hunyuan'):
                raise ValueError
            status = dict(active='生效中',processing='处理中',failed='创建失败',isolated='隔离或欠费',
                          destroyed='已销毁',used_up='本套餐用尽',stopped='已停止',unpurchased='未购买')
            out.append(['本套餐状态',status[d['PackageStatus']],''])
            for k,label in [('TotalCredits','总额度'),('TotalUsed','累计已用'),('CycleCredits','单周期额度')]:
                if k in d and d[k] not in (None,''):
                    add(label,d[k],'Credits')
            if 'TotalCredits' in d and 'TotalUsed' in d and d['PackageStatus']=='active':
                add('总额减已用',Decimal(number(d['TotalCredits']))-Decimal(number(d['TotalUsed'])),'Credits',True)
            stamp('当前周期截止',d.get('PeriodEndDate') or None)
            stamp('订阅到期',d.get('ExpireTime') or None)
    elif mode == 'bce-month':
        month = options(mode,cfg,now)[4]
        d = raw['data']
        if date(raw['billBeginTime'])[:7]!=month or d.get('serviceType')!='all' or d.get('productType')!='all':
            raise ValueError
        add(month+' 全产品应付',d['financePrice'],'CNY',True)
        if 'cash' in d:
            add('现金支付',d['cash'],'CNY',True)
    elif mode == 've-wallet':
        meta = raw['ResponseMetadata']
        if meta.get('Error') or meta['Action']!='QueryBalanceAcct':
            raise ValueError
        d = raw['Result']
        for k,label in [('AvailableBalance','可用余额'),('CashBalance','现金'),('ArrearsBalance','欠费')]:
            if k in d:
                add(label,d[k],'CNY',True)
    elif mode == 'aws-limit':
        d = raw['Quota']
        if d['ServiceCode']!='bedrock' or d['QuotaCode']!=cfg['quota']:
            raise ValueError
        add(cfg['quota']+' 上限',d['Value'])
    elif mode == 'bce-cash':
        add('百度云现金',raw['cashBalance'],'CNY',True)
    elif mode == 'package':
        if raw.get('unit') not in ('Tokens','Credits','次','积分','CNY','USD','字符','分钟'):
            raise ValueError
        for k,label in [('remaining','剩余'),('total','总额'),('used','已用')]:
            if k in raw:
                add(label,raw[k],raw['unit'],k=='remaining')
        if out:
            stamp('重置时间',raw.get('reset'))
            stamp('到期时间',raw.get('expiry'))
    if not out:
        raise Unavailable('服务商未返回可读数值')
    return out


def query(cfg, name, now):
    mode, profile = cfg.get('mode'),cfg.get('profile')
    if mode not in EXTERNAL.get(name,()) or not isinstance(profile,str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,62}',profile):
        raise Unavailable('用量来源与官方地址不匹配，或未指定只读配置名')
    fields = {'source','mode','profile'}
    if mode in ('tc-plan','tc-hy','aws-limit'):
        fields.add('region')
    if mode=='aws-limit':
        fields.add('quota')
    if set(cfg)!=fields:
        raise Unavailable('请核对模板字段，不要写入密钥、地址或命令')
    args = options(mode,cfg,now)
    env = {k:os.environ[k] for k in ('HOME','PATH','LANG','TMPDIR') if k in os.environ}
    env.update(AWS_EC2_METADATA_DISABLED='true',AWS_PAGER='')
    try:
        p = subprocess.run(args+['--profile',profile],env=env,stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=12)
    except FileNotFoundError:
        raise Unavailable('服务环境未安装 '+args[0]+'，可从宿主机导入快照') from None
    except subprocess.TimeoutExpired:
        raise Unavailable('查询超时，请检查服务端网络') from None
    except OSError:
        raise Unavailable('无法执行官方 CLI，请检查安装权限') from None
    if p.returncode:
        raise Unavailable('查询未成功，请检查 CLI 版本、配置名、只读权限、地域与网络')
    if len(p.stdout)>SIZE:
        raise ValueError
    return project(mode,json.loads(p.stdout,parse_float=Decimal),cfg,now)


def read(doc, name, now, mtime):
    mode = doc.get('mode')
    if doc['source']=='cloud-cli':
        rows = query(doc,name,now)
        at = now
    else:
        if doc.get('vendor')!=name or name in ('unknown','FOFA'):
            raise Unavailable('快照与当前服务商不符')
        if mode not in EXTERNAL.get(name,()) and mode!='package' and not (mode=='bce-cash' and name=='qianfan'):
            raise ValueError
        at = mtime
        if 'at' in doc:
            t = datetime.fromisoformat(date(doc['at']).replace('Z','+00:00'))
            if not t.tzinfo or t.timestamp()>now+60:
                raise ValueError
            at = t.timestamp()
        if mode=='aws-limit':
            options(mode,doc,at)
        rows = project(mode,doc['data'],doc,at)
    return dict(source='云端查询' if doc['source']=='cloud-cli' else '导入快照',
                period='套餐或账单',at=utc(at),report=dict(vendor=name,mode=mode,rows=rows))


def receive(root, ident, doc):
    """Only accept a projected, locally produced snapshot. No CLI invocation on import."""
    if not re.fullmatch('[a-f0-9]{32}',ident) or doc.get('source')!='usage-export':
        raise ValueError
    value = exported(doc,doc['vendor'],time.time())
    mode = value['report']['mode']
    root.mkdir(mode=0o700,exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
        raise PermissionError
    path = root/(ident+'.'+mode+'.json')
    if os.path.lexists(path):
        s = path.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_uid!=os.getuid() or s.st_size>SIZE or s.st_mode & 0o077:
            raise PermissionError
        old = json.loads(path.read_bytes())
        if old.get('source')!='usage-export' or old.get('mode')!=mode or old.get('vendor')!=doc['vendor'] or old['at']>doc['at']:
            raise PermissionError
    with tempfile.NamedTemporaryFile(mode='w',dir=root,delete=False) as temp:
        tmp=Path(temp.name)
        json.dump(doc,temp,allow_nan=False)
    try:
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def exported(doc,name,now):
    if set(doc)!={'source','vendor','mode','at','rows'} or doc['vendor']!=name or doc['mode'] not in EXTERNAL.get(name,()):
        raise ValueError
    t = datetime.fromisoformat(date(doc['at']).replace('Z','+00:00'))
    if not t.tzinfo or t.timestamp()>now+60 or utc(t.timestamp())!=doc['at']:
        raise ValueError
    rows = doc['rows']
    if not isinstance(rows,list) or not 1<=len(rows)<=24:
        raise ValueError
    # Fixed display vocabulary, never user or account names.
    for label,v,unit in rows:
        if not re.fullmatch(r'(?:账户可用|现金|可用余额|欠费|订阅截止|本套餐状态|总额度|累计已用|单周期额度|总额减已用|当前周期截止|订阅到期|现金支付|[0-9]{4}-[0-9]{2} 全产品应付|L-[A-Z0-9]{8} 上限|(?:standard|pro|max) (?:剩余|总额|席位|已分配|刷新))',label):
            raise ValueError
        if unit not in ('','CNY','USD','JPY','Credits','席'):
            raise ValueError
        if label=='本套餐状态':
            if v not in ('生效中','处理中','创建失败','隔离或欠费','已销毁','本套餐用尽','已停止','未购买'):
                raise ValueError
        elif label.endswith(('截止','刷新','到期')):
            date(v)
        else:
            number(v,signed=True)
    return dict(at=doc['at'],source='宿主机快照',period='套餐或账单',report=dict(vendor=name,mode=doc['mode'],rows=rows))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--receive',metavar='ITEM_ID')
    parser.add_argument('--mode',choices=sorted(m for modes in EXTERNAL.values() for m in modes))
    parser.add_argument('--profile')
    parser.add_argument('--region')
    parser.add_argument('--quota')
    a=parser.parse_args()
    if a.receive is not None:
        b=sys.stdin.buffer.read(SIZE+1)
        if len(b)>SIZE or a.mode:
            raise ValueError
        receive(Path('/state/data/usage'),a.receive,json.loads(b))
        return
    if not a.mode:
        parser.error('--mode or --receive required')
    cfg={k:v for k,v in vars(a).items() if v is not None}
    name=next(n for n,m in EXTERNAL.items() if a.mode in m)
    now=time.time()
    rows=query(dict(cfg,source='cloud-cli'),name,now)
    doc=dict(source='usage-export',at=utc(now),vendor=name,mode=a.mode,rows=rows)
    exported(doc,name,now)
    print(json.dumps(doc,ensure_ascii=False))


if __name__=='__main__':
    try:
        main()
    except Unavailable as e:
        sys.exit(str(e))
    except Exception:
        sys.exit('查询或导入未成功，请核对绑定、数据格式、时间及权限。')
