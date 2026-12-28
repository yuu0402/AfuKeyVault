"""Offline, opt-in assistant intake. Nothing from a free-form label is public."""
import re
from urllib.parse import urlsplit, parse_qs, unquote
import asset_types as at

import report
import secret_items
import text_import as ti
import v5_state as vs
import vault_write
from asset_insights import authenticated
from vault import HttpError, require_device
from vault_data import VaultError

USER = re.compile(r'(?i)(?:用户名|账户|帐号|账号|邮箱|\buser(?:name)?|\bemail|\blogin)\s*[:：=]\s*([^\s,，;；]+)')
PASSWORD = re.compile(r'(?im)(?:密码|口令|\bpassword|\bpasswd|\bpwd)[ \t]*[:：=] ?(\S+)$')
NOTE = re.compile(r'(?i)^\s*(?:备注|说明|note)\s*[:：=]\s*(.+)$')
TOKEN = re.compile(r'(?<![^\s:=：])(ghp_|github_pat_|glpat-|hf_)[A-Za-z0-9_-]{16,}(?=\s|$)')
PLATFORM = {'ghp_': 'github', 'github_pat_': 'github', 'glpat-': 'gitlab', 'hf_': 'huggingface'}
UNKNOWN = '缺少明确的类型、地址或对应关系'


def _legacy(block):
    # Only the line ending terminates a password. Never treat punctuation as a delimiter.
    if re.search(r'[\r\v\f\x1c-\x1e\x85\u2028\u2029]', block) or any(
            re.search(r'(?i)(?:密码|口令|\bpassword|\bpasswd|\bpwd)\s*[:：=]', line)
            and not PASSWORD.search(line) for line in block.split('\n')):
        yield None, '密码边界不明确'
        return
    if ti.NON_MODEL.search(block) or secret_items.recon(block):
        yield None, '不支持的凭据类型'
        return
    lines, pending = [], []
    for line in block.splitlines():
        if pending and not (USER.search(line) or PASSWORD.search(line)):
            yield None, '账号或密码缺失'
            pending = []
        if USER.search(line) or PASSWORD.search(line):
            if not pending and lines and ti.URL.fullmatch(lines[-1].strip()):
                pending.append(lines.pop())
            pending.append(line)
            joined = '\n'.join(pending)
            users, passwords = USER.findall(joined), PASSWORD.findall(joined)
            if not (users and passwords):
                continue
            # Reject ambiguous multi-word values rather than silently truncating passwords.
            if any(m.end() < len(joined) and joined[m.end()] in ',，;；' for m in USER.finditer(joined)):
                yield None, '账号边界不明确'
                pending = []
                continue
            if passwords and re.search(r'(?i)[,，;；](?:备注|说明|note|密码|口令|password|passwd|pwd|user(?:name)?|账号)[:：=]', passwords[0]):
                yield None, '密码边界不明确'
                pending = []
                continue
            rest = USER.sub('', PASSWORD.sub('', joined))
            urls = ti.URL.findall(rest)
            if ti.URL.sub('', rest).strip(' \t\n,，;；'):
                yield None, '账号、密码或说明的边界不明确'
                pending = []
                continue
            if len(users) == len(passwords) == 1 and len(urls) <= 1 and not ti.PREFIX.search(joined):
                url = urls[0] if urls else ''
                if url and '://' not in url:
                    url = 'https://' + url
                parts = urlsplit(url)
                if not url or (parts.scheme == 'https' and parts.hostname and not parts.username
                               and not parts.query and not parts.fragment):
                    yield dict(kind='password', username=users[0], api_key=passwords[0], base_url=url), '网站账号'
                else:
                    yield None, '登录地址不明确'
            else:
                yield None, '账号和密码无法唯一配对'
            pending = []
            continue
        for token in TOKEN.finditer(line):
            service = PLATFORM[token[1]]
            yield dict(kind='token', api_key=token[0], service=service), report.SERVICES[service]
        rest = TOKEN.sub('', line)
        if rest.strip() and not (rest != line and re.fullmatch(r'(?i)\s*(?:github|gitlab|huggingface|hf|token|令牌)?[：:=\s]*', rest)):
            lines.append(rest)
    if pending:
        yield None, '账号或密码缺失'
    if not lines:
        return
    api = ti.parse('\n'.join(lines))
    if not api:
        yield None, UNKNOWN
    for item in api:
        key, url = item['key'], item['url']
        if item['reason'] == ti.LOGIN_HOME:
            yield None, item['reason']
            continue
        if not key or not url or not re.search(r'''(?:^|[\s:=：'"`])''' + re.escape(key) +
                                               r'''(?=$|[\s'"`])''', block):
            yield None, UNKNOWN
            continue
        host = vs.site(dict(base_url=url))
        expected = ti.official_address(key)
        if expected and urlsplit(expected).hostname != host:
            yield None, '钥匙格式与网址不一致'
            continue
        vendor = vs.official(host)
        provider = 'openrouter' if vendor == 'router' else vendor if vendor in vs.SUPPLIERS else item['provider']
        yield dict(kind='api_key', base_url=url, api_key=key, provider=provider, watch=False), \
            report.VENDORS.get(vendor, vendor) if vendor else '中转站'


CLOUD = {'aws_access_key_id': ('aws','aws_secret_access_key'),
         'alibaba_cloud_access_key_id': ('aliyun','alibaba_cloud_access_key_secret'),
         'tencentcloud_secret_id': ('tencent','tencentcloud_secret_key'),
         'volcengine_access_key_id': ('volcengine','volcengine_secret_access_key')}
HOOKS = {'open.feishu.cn': ('feishu','/open-apis/bot/v2/hook/'),
         'oapi.dingtalk.com': ('dingtalk','/robot/send?access_token='),
         'qyapi.weixin.qq.com': ('wecom','/cgi-bin/webhook/send?key='),
         'hooks.slack.com': ('slack','/services/'), 'discord.com': ('discord','/api/webhooks/')}
ASSIGN = r'[ \t]*[:：=][ \t]*'
ENV = re.compile(r'(?i)(?:export +)?([a-z_]+)'+ASSIGN+r'([!-~]{8,200})')


def asset(kind, key, service='other', **extra):
    return dict(kind=kind, api_key=key, service=service, **extra), at.NAMES.get(service, at.TITLES[kind])


def typed(line):
    def match(pattern):
        return re.fullmatch(pattern, line, re.I)
    m = match(r'(?:telegram(?: bot)?(?: token)?'+ASSIGN+r')?([0-9]{6,16}:[A-Za-z0-9_-]{30,})')
    if m:
        return asset('bot',m[1],'telegram')
    m = match(r'(?:slack(?: bot)?(?: token)?'+ASSIGN+r')?(xoxb-[\w-]{16,})')
    if m:
        return asset('bot',m[1],'slack')
    m = match(r'(discord|飞书|钉钉|企业微信)(?: bot|机器人)?(?: token|令牌|密钥)?'+ASSIGN+r'([\w.\-]{15,})')
    if m:
        return asset('bot',m[2],{'飞书':'feishu','钉钉':'dingtalk','企业微信':'wecom'}.get(m[1],'discord'))
    m = match(r'(?:stripe(?:_secret_key| key)?'+ASSIGN+r')?((?:sk|rk)_(test|live)_[a-z0-9]{16,})')
    if m:
        return asset('payment',m[1],'stripe',fields={'environment':m[2]})
    m = match(r'cloudflare(?:[ _-]api)?[ _-]?(?:token|key|令牌)'+ASSIGN+r'([\w.-]{12,})')
    if m:
        return asset('token',m[1],'cloudflare')
    m = match(r'(cloudflare|dnspod)(?: dns)?(?: token| key|令牌)?'+ASSIGN+r'([\w.-]{12,})')
    if m:
        return asset('dns',m[2],m[1].lower())
    m = match(r'([a-z0-9]+|鹰图|钟馗之眼)(?:[ _-]?(?:api[ _-]?)?(?:key|token|密钥|令牌))?'+ASSIGN+r'([!-~]{8,200})')
    if m:
        name = {'鹰图':'hunter','钟馗之眼':'zoomeye'}.get(m[1],m[1].lower())
        if name in at.PLATFORMS:
            return asset('platform',m[2],name)
    m = match(r'(?:DATABASE_URL'+ASSIGN+r')?((postgres(?:ql)?|mysql|mongodb(?:\+srv)?|rediss?)://\S+)')
    if m:
        u = urlsplit(m[1]); db = u.scheme.split('+')[0].replace('postgresql','postgres').replace('rediss','redis')
        if u.hostname and u.password:
            return asset('database',m[1],db,username=unquote(u.username or ''),fields=dict(host=u.hostname,
                         port=str(u.port or ''),database=unquote(u.path.lstrip('/'))))
        return None, '数据库连接串不完整'
    m = match(r'(webhook'+ASSIGN+r')?(https://\S+)')
    if m:
        u = urlsplit(m[2]); name, path = HOOKS.get(u.hostname,('other',''))
        if u.hostname and not u.username and (m[1] or path and (u.path+'?'+u.query).startswith(path)):
            return asset('webhook',m[2],name)
    if line.startswith('otpauth://totp/'):
        u = urlsplit(line); q = parse_qs(u.query)
        if len(q.get('secret',[]))==1 and re.fullmatch('[A-Za-z2-7]{16,}=*', q['secret'][0]):
            return asset('totp',q['secret'][0],username=unquote(u.path[1:]),
                         fields={k:q[k][0] for k in ('issuer','digits','period','algorithm') if k in q})
        return None, '两步验证参数不完整'
    m = match(r'(?:totp|2fa|两步验证种子)'+ASSIGN+r'([a-z2-7]{16,}=*)')
    if m:
        return asset('totp',m[1])
    m = match(r'(?:vps[ :：]+)?([\w.-]+)@([\w.-]+)(?::(\d+))? +(?:密码|password|pwd)[:：=] ?(\S+)')
    if m and (line.lower().startswith('vps') or m[1]=='root'):
        return asset('vps',m[4],username=m[1],fields=dict(host=m[2],port=m[3] or ''))
    m = match(r'(?:邮箱授权码|app password)[ :：]+([^\s@]+@[^\s@]+) +([\w-]{8,})')
    if m:
        return asset('email',m[2],username=m[1])
    m = match(r'(?:恢复码|recovery codes?)'+ASSIGN+r'([\w-]{6,}(?:[ ,，]+[\w-]{6,})*)')
    if m:
        return asset('recovery',m[1])
    m = match(r'(?:序列号|软件序列号|license|serial)(?: +([\w.-]+))?'+ASSIGN+r'([A-Z0-9-]{8,})')
    if m:
        return asset('license',m[2],fields={'product':m[1] or ''})
    m = match(r'(?:其他|other)'+ASSIGN+r'(\S+)')
    if m:
        return asset('other',m[1])
    m = match(r'(?:会员|订阅|membership)'+ASSIGN+r'([\w.-]+)(?: +([\w.-]+))?(?: +(?:到期|expires_at)[:：=](\S+))?')
    if m:
        if m[2] and re.match(r'(?i)password|密码|口令|token|key|授权码',m[2]):
            return None, '会员只记录订阅信息'
        return asset('membership','',fields={'service_name':m[1]},membership={'tier':m[2]},expires_at=m[3])


def blocks(text):
    buf, end = [], None
    for line in text.replace('\r\n','\n').split('\n'):
        if not end and not line.strip():
            if buf:
                yield buf
            buf = []
        elif end:
            buf[-1].append(line)
            if line.strip() == end:
                end = None
        elif NOTE.match(line) and NOTE.match(line)[1].strip().startswith('-----BEGIN '):
            header = NOTE.match(line)[1].strip()
            end = header.replace('BEGIN ', 'END ', 1)
            buf.append([header])
        elif line.strip().startswith('-----BEGIN '):
            end = line.strip().replace('BEGIN ', 'END ', 1)
            buf.append([line.strip()])
        else:
            words = line.split()
            if len(words)>1 and not PASSWORD.search(line) and not NOTE.match(line) and all(
                    TOKEN.fullmatch(w) or re.fullmatch(r'(?:sk-proj-|sk-ant-|(?:sk|rk)_(?:test|live)_|xoxb-|[0-9]{6,16}:)[a-zA-Z0-9_-]{16,}',w)
                    for w in words):
                buf.extend(words)
            else:
                buf.append(line)
    if buf:
        yield buf


def parse_block(lines):
    pending = []
    it = enumerate(lines)
    for idx_pos, raw in it:
        result = None
        if isinstance(raw,list):
            pem = '\n'.join(raw)
            m = re.fullmatch(r'-----BEGIN (CERTIFICATE|(?:OPENSSH |RSA |EC |ENCRYPTED )?PRIVATE KEY)-----\n([A-Za-z0-9+/=\n]{24,})\n-----END \1-----',pem)
            result = asset('certificate' if m[1]=='CERTIFICATE' else 'ssh',pem) if m else (None,'私钥或证书边界不明确')
        elif NOTE.match(raw):
            result = asset('note', NOTE.match(raw)[1])
        elif not re.search(r'[\r\v\f\x1c-\x1e\x85\u2028\u2029]', raw):
            line = raw.lstrip(' \t')
            m = ENV.fullmatch(line)
            if m and m[1].lower() in CLOUD:
                service, field = CLOUD[m[1].lower()]
                result = None, '云密钥对未配齐'
                if idx_pos+1 < len(lines) and isinstance(lines[idx_pos+1],str):
                    pair = ENV.fullmatch(lines[idx_pos+1].strip())
                    if pair and pair[1].lower()==field:
                        next(it)
                        result = asset('cloud',pair[2],service,username=m[2])
            else:
                try:
                    result = typed(line)
                except ValueError:
                    result = None, UNKNOWN
                if not result and not PASSWORD.search(raw) and (at.MATERIAL.search(line) or secret_items.recon(line) or
                      re.match(r'^(会员|订阅|授权码|邮箱授权码|其他[:：]|license[:：])',line,re.I)):
                    result = None, '类型或字段不完整'
        if not result:
            pending.append(raw)
            continue
        if pending:
            yield from _legacy('\n'.join(pending)); pending = []
        yield result
    if pending:
        yield from _legacy('\n'.join(pending))


def suggestions(block):
    hint = ' '.join(x if isinstance(x,str) else x[0] for x in block)
    if secret_items.recon(hint):
        return ['platform','membership']
    if re.search(r'(?i)cloud|aws|access.key|云密钥|AKID|LTAI',hint):
        return ['cloud','token']
    if re.search(r'(?i)otp|2fa|恢复码|两步',hint):
        return ['totp','recovery']
    if re.search('BEGIN ',hint):
        return ['ssh','certificate']
    if re.search(r'(?i)bot|webhook|discord|slack|telegram|飞书|钉钉|企业微信',hint):
        return ['bot','webhook','token']
    if USER.search(hint) or PASSWORD.search(hint):
        return ['password','vps','email']
    return ['api_key','token','other']


def intake(state, text, save, boss=False):
    results = []
    groups = blocks(text)
    for i, block in enumerate(groups, 1):
        try:
            found = list(parse_block(block))
        except (ValueError, TypeError, HttpError, VaultError, RecursionError):
            found = [(None, UNKNOWN)]
        for body, vendor in found:
            vs.require(len(results) < 100)
            entry = dict(block=i, status='uncertain')
            results.append(entry)
            if body is None:
                entry.update(reason='请确认：'+vendor, candidates=suggestions(block))
                continue
            kind, secret = body['kind'], body['api_key']
            tail = secret[-4:] if kind in ('api_key', 'token') and len(secret) >= 16 else ''
            entry.update(kind=kind, vendor=vendor, tail=tail)
            category = {'api_key':'模型钥匙', **at.TITLES}[kind]
            label = vendor if vendor != '中转站' else vs.site(body)
            if kind == 'membership':
                label = body['fields']['service_name']
            if kind == 'password' and body['base_url']:
                label = urlsplit(body['base_url']).hostname
            body.update(label=label + ' · ' + (tail or str(len(state.get('secrets', {})) + 1)),
                        tags=list(dict.fromkeys([ti.TAG, category, vendor])))
            try:
                if kind == 'api_key':
                    if any(r.get('key') == secret and (not r.get('base_url') or
                           vault_write.place(r['base_url']) == vault_write.place(body['base_url']))
                           for r in state['items'].values()):
                        entry.update(status='duplicate')
                        continue
                    vs.edit(state, body)["gateway_origin"] = "ai"
                else:
                    row = secret_items.edit(state, body)
                    row["gateway_origin"] = "ai"
                    if not boss and secret_items.auto(row):
                        row['paused'] = True
            except (ValueError, VaultError, HttpError) as exc:
                if getattr(exc, 'code', None) == 'duplicate':
                    entry.update(status='duplicate')
                else:
                    entry.update(reason='请确认：未通过校验或容量不足', candidates=suggestions(block))
                continue
            entry.update(status='added' if save else 'preview')
    return tally(results, save)


def tally(results, save):
    statuses = [r['status'] for r in results]
    return dict(preview=not save, added=statuses.count('added'), would_add=statuses.count('preview'),
                duplicates=statuses.count('duplicate'), uncertain=statuses.count('uncertain'), items=results)


def receive(store, auth, body):
    vs.fields(body, {'text', 'save'}, {'text'})
    text, save = body['text'], body.get('save', False)
    vs.require(isinstance(text, str) and text.strip() and type(save) is bool)
    with store.locked() as fd:
        vid, state = store.load(fd)
        authenticated(state, auth)  # same grant as adding an item; recheck under the write lock
        try:
            device = require_device(state,auth)
            if state['devices'][device]['label'].startswith('AI 接入'):
                # "Already there" would confirm a guess, and so would a last free place left untaken. What a preview
                # tells the assistant depends on its own text alone; saving also says what could not be kept.
                result = intake(dict(version=1, items={}, devices={}), text, save)
                fresh = False
                if save:
                    kept = intake(state, text, save, False)
                    fresh = kept['added']
                    result = tally([a if r['status'] == 'duplicate' else r for r, a in zip(kept['items'], result['items'])], save)
            else:
                result = intake(state, text, save, secret_items.owner(store,state,device))
                fresh = save and result['added']
            if state['devices'][device]['label'].startswith('AI 接入'):
                for item in result['items']:
                    if item.get('kind') not in (None,'api_key','token','note'):
                        for key in ('kind','vendor','tail'):
                            item.pop(key,None)
            if fresh:
                vault_write.commit(store, fd, vid, state)
            return result
        except Exception:
            # A parser, upstream validator or backup failure may quote its input.
            raise HttpError(400) from None
