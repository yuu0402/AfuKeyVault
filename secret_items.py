"""Credentials that are not AI keys: website logins, typed tokens and notes.

They live beside the keys in state["secrets"], so nothing that walks the keys (balances, model tests,
switching) ever sees them. Only tokens with an official, read-only "who am I" endpoint are checked;
a website password is never tried against its site.
"""
import account_usage
import asset_types as at
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from vault import HttpError, require_device
from vault_data import MAX_ITEMS, PublicFields, label
from vault_upstream import provider_https

KINDS = tuple(at.TITLES)
EVERY = 86400          # a clean success is checked again a day later
# Route platform credentials only to the protected platform kind, never to model keys.
PLATFORMS = (r"fofa|shodan|quake\.360|360 ?quake|(?<![a-z])quake(?![a-z])|zoomeye|hunter\.(qianxin|how)|奇安信 ?hunter|"
             r"censys|daydaymap|netlas|binaryedge|onyphe|fullhunt|criminalip|leakix|鹰图|钟馗之眼|零零信安|"
             r"(网络|空间|资产)测绘|测绘(平台|引擎|密钥|令牌| ?key)")
RECON = re.compile(PLATFORMS, re.I)
RECON_NAME = re.compile(PLATFORMS + "|测绘", re.I)
RECON_DETAIL = "测绘账号请用「测绘平台」保存，不能当模型钥匙。"
# What a command run for the assistant finds in its environment. The names are a contract: they never vary by kind.
# Clear inherited provider credentials and endpoint overrides in the private command child.
ENV = frozenset(['GH_TOKEN','GITHUB_TOKEN','GH_HOST','GH_ENTERPRISE_TOKEN','GITHUB_ENTERPRISE_TOKEN',
                 'CLOUDFLARE_API_TOKEN','CLOUDFLARE_ACCOUNT_ID','CLOUDFLARE_API_KEY','CLOUDFLARE_EMAIL',
                 'CLOUDFLARE_API_BASE_URL','CLOUDFLARE_API_HEADERS','CF_API_KEY','CF_API_EMAIL','CF_API_TOKEN',
                 'AFU_SECRET', 'AFU_USERNAME', 'AFU_URL', 'AFU_ACCOUNT_ID'] +
                ['AFU_' + f.upper() for names in at.DETAIL.values() for f in names.split()])
FIELDS = {"kind", "service", "label", "username", "base_url", "note", "api_key", "account", "tags", "expires_at"} | at.EXTRA


def fail(status, code, detail):
    error = HttpError(status)
    error.code, error.detail = code, detail
    raise error


def recon(*names, content=()):
    return any(isinstance(t, str) and RECON_NAME.search(t) for t in names) or \
        any(isinstance(t, str) and RECON.search(t) for t in content)


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso(value):
    return datetime.now(timezone.utc).isoformat(timespec="seconds") if value is None else value


# MARK: the checks. Each answers (ok, cause, words, expires_at)

def _json(raw):
    try:
        doc = json.loads(raw)
        return doc if isinstance(doc, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def _refused(status, raw):
    text = raw[:4000].decode("utf-8", "replace").lower()
    daily = re.search(r"daily.{0,20}(quota|limit)|quota.{0,20}(day|today)|(?:今日|当日).{0,12}(?:额度|配额|次数)", text)
    exhausted = re.search(r"exceed|exhaust|depleted|used up|limit reached|耗尽|用完|已达.{0,6}上限|不足", text)
    if daily and exhausted and status in (403, 429):
        return False, "quota_daily", "对方说今天的额度用完了，明天再测", None
    if status == 403:
        return False, "other", "服务商拒绝读取（HTTP 403），请检查接口权限和访问限制，不能据此判断密钥失效", None
    if status == 401:
        return False, "rejected", "对方不认这个令牌（失效、过期或填错）", None
    if status == 429:
        return False, "rate_limited", "对方说请求太频繁", None
    return False, "other", "对方没有通过（HTTP %d）" % status, None


def scopes(values):
    # An upstream body may echo the token. Only known permission words leave the parser.
    known = at.BROAD | {'read','read:user','user','user:email','public_repo','read:org','read_api',
                        'read_user','read_repository','write_repository','read_registry','write_registry',
                        'workflow','gist','fineGrained','chat:write','channels:read','users:read'}
    return sorted({v.strip() for v in values if isinstance(v,str) and v.strip() in known}) if isinstance(values,list) else []


def _bot(row, fetch):
    slack = row['service'] == 'slack'
    host, method, path, prefix = ('slack.com', 'POST', '/api/auth.test', 'Bearer ') if slack else (
        'discord.com', 'GET', '/api/v10/users/@me', 'Bot ')
    status, headers, raw = fetch(host, method, path, {'Authorization':prefix+row['secret']}, None)
    doc = _json(raw)
    if status == 200 and (doc.get('ok') is True and doc.get('user_id') if slack else doc.get('id') and doc.get('bot') is True):
        row['scopes'] = scopes(headers.get('x-oauth-scopes','').split(','))
        return True, '', '能用', None
    if slack and doc.get('error') in ('invalid_auth','token_revoked','token_expired'):
        return False, 'rejected', '令牌不被接受', None
    return _refused(status, raw)


# Only the owner's own account metadata. No redirect, fallback host, arbitrary path or business API.
_ACCOUNT = {
    'fofa': ('fofa.info', 'GET', '/api/v1/info/my', None),
    'shodan': ('api.shodan.io', 'GET', '/api-info', None),
    'quake': ('quake.360.net', 'GET', '/api/v3/user/info', 'X-QuakeToken'),
    'zoomeye': ('api.zoomeye.ai', 'POST', '/v2/userinfo', 'API-KEY'),
    'fullhunt': ('fullhunt.io', 'GET', '/api/v1/auth/status', 'X-API-KEY'),
    'netlas': ('app.netlas.io', 'GET', '/api/users/current/', 'Authorization'),
}
_FOFA_LEVEL = {0:'注册用户', 1:'普通会员', 2:'高级会员', 3:'企业版', 5:'企业版', 11:'订阅个人',
               12:'订阅专业', 13:'订阅商业版', 20:'红队版', 22:'教育账户'}
_UNKNOWN = (False, 'unverified', '官方账号字段不完整，请手填或点开官网看', None)


def _count(value):
    if isinstance(value, str) and re.fullmatch('[0-9]{1,16}', value):
        value = int(value)
    return value if type(value) is int and 0 <= value <= 2**53-1 else None


def _account_date(value, member, field):
    if isinstance(value, str) and re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        # Preserve precision: UTC midnight is a reminder boundary, not a claimed time of day.
        value = zoned(value + 'T00:00:00Z')
        if value:
            member[field + '_date_only'] = True
    return zoned(value)


def _account(row, fetch):
    name, key = row['service'], row['secret']
    host, method, path, header = _ACCOUNT[name]
    headers = {}
    if header:
        headers[header] = ('Bearer ' if header == 'Authorization' else '') + key
    else:
        path += '?key=' + quote(key, safe='')
    status, _, raw = fetch(host, method, path, headers, None)
    if status != 200:
        return _refused(status, raw)
    doc = _json(raw)
    if doc.get('error'):
        return _UNKNOWN
    member, balances = {}, {}
    tier = expires = None

    def remaining(data, field, unit):
        value = _count(data.get(field))
        if value is not None:
            balances[unit] = value
            if 'remaining' not in member:
                member.update(remaining=value, unit=unit)

    if name == 'fofa':
        if doc.get('error') is not False:
            return _UNKNOWN
        level = _count(doc.get('vip_level'))
        if level is not None:
            tier = _FOFA_LEVEL.get(level, str(level))
        for field, unit in [('remain_api_query','次'), ('fofa_point','积分'), ('remain_api_data','条'), ('fcoin','F币')]:
            remaining(doc, field, unit)
    elif name == 'shodan':
        tier = doc.get('plan')
        remaining(doc, 'query_credits', '次')
        remaining(doc, 'scan_credits', '扫描积分')
        remaining(doc, 'unlocked_left', '解锁次数')
    elif name == 'quake':
        if type(doc.get('code')) is not int or doc['code'] != 0:
            return _UNKNOWN
        data = doc['data']
        remaining(data, 'credit', '月度积分')
        remaining(data, 'persistent_credit', '长效积分')
        roles = [r['fullname'] for r in data.get('role') or [] if isinstance(r, dict) and isinstance(r.get('fullname'), str)]
        if roles:
            tier = '角色：' + '、'.join(roles)
    elif name == 'zoomeye':
        if type(doc.get('code')) is not int or doc['code'] != 60000:
            return _UNKNOWN
        data = doc['data']['subscription']
        tier, expires = data.get('plan'), zoned(data.get('end_date'))
        remaining(data, 'points', '通用积分')
        remaining(data, 'zoomeye_points', 'ZoomEye积分')
    elif name == 'fullhunt':
        if doc.get('status') != 200:
            return _UNKNOWN
        tier = doc['user'].get('plan')
        data = doc['user_credits']
        remaining(data, 'remaining_credits', '积分')
        for field, target in [('total_credits_per_month','total'), ('credits_usage','used')]:
            value = _count(data.get(field))
            if value is not None:
                member.update({target:value}, unit='积分')
    elif name == 'netlas':
        if not isinstance(doc.get('email'), str) or not doc['email']:
            return _UNKNOWN
        expires = _account_date(doc.get('plan_active_until'), member, 'expires_at')
        if type(doc.get('is_recurring')) is bool:
            member['auto_renew'] = doc['is_recurring']
        # The counters endpoint alone is public: authenticate via current/ first on each pass.
        status, _, raw = fetch(host, 'GET', '/api/users/profile_data/', headers, None)
        if status != 200:
            return _refused(status, raw)
        data = _json(raw)
        requests, coins = data.get('requests_left') or {}, data.get('coins') or {}
        remaining(requests, 'remained', '次')
        remaining(coins, 'left', 'Netlas币')
        remaining(data.get('scan_coins') or {}, 'left', '扫描币')
        if member.get('unit') == '次':
            total, reset = _count(requests.get('limit')), requests.get('will_be_updated')
        elif member.get('unit') == 'Netlas币':
            total, reset = _count(coins.get('plan_coins_amount')), coins.get('next_time_coins_will_be_updated')
        else:
            total = reset = None
        if total is not None:
            member['total'] = total
        reset = _account_date(reset, member, 'resets_at')
        if reset:
            member['resets_at'] = reset
    if type(tier) is int and _count(tier) is not None:
        tier = str(tier)
    if isinstance(tier, str) and re.fullmatch(r'[\w .+()：、-]{1,64}', tier) and key not in tier and tier.strip():
        member['tier'] = tier.strip()
    if len(balances) > 1:
        member['balances'] = balances
    if not member and not expires:
        return _UNKNOWN
    row['official_member'] = member
    return True, '', '已读取本人账号信息', expires


def _free_balance(row, fetch):
    status, _, raw = fetch('api.platform.censys.io','GET','/v3/accounts/users/credits',
                           {'Authorization':'Bearer '+row['secret']}, None)
    data = _json(raw).get('result')
    if status == 200 and isinstance(data,dict) and type(data.get('balance')) is int and 0 <= data['balance'] <= 2**53-1:
        row['official_member'] = dict(remaining=data['balance'], unit='积分', tier='Free')
        if zoned(data.get('resets_at')):
            row['official_member']['resets_at'] = zoned(data['resets_at'])
        return True, '', '个人免费账户额度已查到', None
    return _refused(status, raw)


def _rate_hint(row, headers):
    # Keep only counters. This is not a subscription and must not affect health.
    from usage_sources import service_rates
    rate = service_rates(row.get('service'),headers,time.time())
    if rate:
        row['rate'] = dict(windows=rate, at=stamp(time.time()), text='最近响应的接口限速')


def _bearer(host, path, proof):
    def run(row, fetch):
        status, headers, raw = fetch(host, "GET", path, {"Authorization": "Bearer " + row["secret"]}, None)
        doc = _json(raw)
        if status != 200 or not doc.get(proof):
            return _refused(status, raw)
        row['scopes'] = []
        if host in ('gitlab.com','huggingface.co'):
            _rate_hint(row,headers)
        if host == 'gitlab.com':
            if doc.get('revoked') is True or doc.get('active') is False:
                return False, 'rejected', '令牌已撤销或未启用', None
            row['scopes'] = scopes(doc.get('scopes'))
            date = doc.get('expires_at')
            return True, '', '能用', zoned(date+'T00:00:00Z') if isinstance(date,str) else None
        if host == 'api.github.com':
            row['scopes'] = scopes(headers.get('x-oauth-scopes','').split(','))
            plan = doc.get('plan') or {}
            if isinstance(plan,dict) and plan.get('name') in ('free','pro','team','enterprise'):
                row.setdefault('official_member', {})['tier'] = plan['name']
        elif host == 'huggingface.co':
            auth = doc.get('auth') or {}
            role = ((auth.get('accessToken') or {}).get('role') if isinstance(auth,dict) else None)
            row['scopes'] = scopes([role])
            if type(doc.get('isPro')) is bool:
                row.setdefault('official_member', {})['tier'] = 'Pro' if doc['isPro'] else '非 Pro'
        left, limit = headers.get("x-ratelimit-remaining", ""), headers.get("x-ratelimit-limit", "")
        if host == 'api.github.com' and re.fullmatch('[0-9]{1,12}', left) and re.fullmatch('[0-9]{1,12}', limit):
            data = row.setdefault('official_member', {})
            data.update(remaining=int(left), total=int(limit), unit='次')
            for k,field in [('x-ratelimit-used','used'),('x-ratelimit-reset','resets_at')]:
                v = headers.get(k,'')
                if re.fullmatch('[0-9]{1,10}', v):
                    data[field] = stamp(int(v)) if field == 'resets_at' else int(v)
            row["rate"] = dict(text="本小时还能调 %s / %s 次" % (left, limit), at=stamp(time.time()))
        if host == 'api.github.com':
            expires = headers.get("github-authentication-token-expiration")
            try:
                expires = zoned(expires) or datetime.strptime(expires, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).isoformat()
            except (TypeError, ValueError):
                expires = None
            return True, "", "能用", expires
        return True, "", "能用", None
    return run


def global_key(row):
    return row.get('cf_global') is True or row.get('service') == 'cloudflare_global'


def looks_global(value):
    return value.startswith('cfk_') or bool(re.fullmatch('[a-f0-9]{37,45}', value))


def managed(row):
    return row.get('kind') in ('token', 'dns') and row.get('service') in ('github','cloudflare')


def valid_mail(value):
    return bool(re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",value))


def _global_profile(row, fetch):
    # Owner's explicit read-only check. Never retain any fields from the returned profile.
    email = row.get('username', '')
    key = row.get('secret', '')
    if not global_key(row) or not valid_mail(email) or not re.fullmatch(r'(?:cfk_[A-Za-z0-9_-]{40,80}|[0-9a-f]{37,45})', key):
        return False, 'other', '请检查 Cloudflare 邮箱和全局密钥格式', None
    status, _, raw = fetch('api.cloudflare.com','GET','/client/v4/user',
                           {'X-Auth-Email':email,'X-Auth-Key':key},None)
    if status != 200:
        return _refused(status, b'')
    doc = _json(raw)
    result = doc.get('result')
    if doc.get('success') is True and isinstance(result,dict) and str(result.get('email','')).casefold()==email.casefold():
        return True, '', '官方确认邮箱与全局密钥匹配', None
    return False, 'other', '没有确认邮箱与全局密钥匹配', None


def _cloudflare(row, fetch):
    if looks_global(row['secret']):
        return False,'other','请用全局密钥和邮箱单独保存',None
    account = row.get("account", "")
    path = "/client/v4/accounts/%s/tokens/verify" % account if account else "/client/v4/user/tokens/verify"
    status, headers, raw = fetch("api.cloudflare.com", "GET", path, {"Authorization": "Bearer " + row["secret"]}, None)
    doc = _json(raw)
    result = doc.get("result") if isinstance(doc.get("result"), dict) else {}
    if status == 200 and doc.get("success") is True and result.get("status") == "active":
        _rate_hint(row,headers)
        expires = result.get("expires_on")
        return True, "", "能用", expires if isinstance(expires, str) else None
    if status == 200 and result.get("status") in ("disabled", "expired"):
        return False, "rejected", "对方说这个令牌已停用或过期", None
    return _refused(status, raw)


def _telegram(row, fetch):
    if not re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,100}", row["secret"]):
        return False, "rejected", "机器人令牌格式不对", None
    status, _, raw = fetch("api.telegram.org", "GET", "/bot" + row["secret"] + "/getMe", {}, None)
    if status == 200 and _json(raw).get("ok") is True:
        return True, "", "能用", None
    return _refused(status, raw)


def sigv4(key_id, secret, moment):
    """Headers for STS GetCallerIdentity, the one AWS call that needs no permission and costs nothing."""
    host, body = "sts.amazonaws.com", b"Action=GetCallerIdentity&Version=2011-06-15"
    when = datetime.fromtimestamp(moment, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    day, scope = when[:8], when[:8] + "/us-east-1/sts/aws4_request"
    kind = "application/x-www-form-urlencoded"
    signed = "content-type;host;x-amz-date"
    canonical = "\n".join(("POST", "/", "", "content-type:" + kind, "host:" + host, "x-amz-date:" + when, "",
                           signed, hashlib.sha256(body).hexdigest()))
    text = "\n".join(("AWS4-HMAC-SHA256", when, scope, hashlib.sha256(canonical.encode()).hexdigest()))
    key = ("AWS4" + secret).encode()
    for part in (day, "us-east-1", "sts", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
    return host, body, {"Content-Type": kind, "X-Amz-Date": when, "Authorization":
                        "AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s"
                        % (key_id, scope, signed, signature)}


def _aws(row, fetch):
    key_id = row.get("username", "").strip()
    if not re.fullmatch(r"AKIA[A-Z0-9]{12,28}", key_id):
        return False, "rejected", "缺 Access Key ID（要填在账号栏，AKIA 开头）", None
    host, body, headers = sigv4(key_id, row["secret"], time.time())
    status, _, raw = fetch(host, "POST", "/", headers, body)
    if status == 200 and b"GetCallerIdentityResult" in raw:  # XML, or JSON when asked for it
        return True, "", "能用", None
    if status == 403 and (b"InvalidClientTokenId" in raw or b"SignatureDoesNotMatch" in raw):
        return False, "rejected", "AWS 不认这对 ID 和密钥", None
    return _refused(status, raw)


# id: (name shown, check)
SERVICES = {
    "github": ("GitHub", _bearer("api.github.com", "/user", "login")),
    "gitlab": ("GitLab", _bearer("gitlab.com", "/api/v4/personal_access_tokens/self", "id")),
    "cloudflare": ("Cloudflare", _cloudflare),
    "huggingface": ("Hugging Face", _bearer("huggingface.co", "/api/whoami-v2", "name")),
    "aws": ("AWS", _aws),
    "telegram": ("Telegram 机器人", _telegram),
    "slack": ("Slack", _bot), "discord": ("Discord", _bot), "censys": ("Censys", _free_balance),
    "other": ("其他", None),
}


for _key in _ACCOUNT:
    SERVICES[_key] = (at.NAMES[_key], _account)
for _key, _name in at.NAMES.items():
    SERVICES.setdefault(_key, (_name, None))


def at_home(token, host):
    """The last look before the wire, the same rule the keys go by: a sign-in token goes to its own vendor or nowhere."""
    from v5_checks import validate_target
    try:
        validate_target(dict(key=token, base_url="https://" + host))
    except ValueError:
        error = OSError("login token off its own host")
        error.unsent = True
        raise error from None


def login_in(row):
    if global_key(row):
        return None
    """The account sign-in token this entry holds (a bare token or a whole auth.json), or None."""
    if row["kind"] in ("token", "other") and row["service"] == "other":
        return account_usage.find(row.get("secret"))


def login_astray(row, token):
    """Filed with an address that is not its vendor's: somebody else's gateway, so it is left alone."""
    import v5_checks
    url = row.get("url", "").strip()
    return bool(url) and v5_checks.login_astray(dict(key=token, base_url=url if "//" in url else "//" + url))


def ended(token):
    """Whether it says so itself, with nobody asked."""
    until = account_usage.ends(token)
    return bool(until and until <= time.time())


def shown(row):
    """The entry with its sign-in's running windows as its allowance; any other entry as it is."""
    login = login_in(row)
    if not login or login_astray(row, login):
        return row
    return dict(row, official_member=account_usage.member(account_usage.view(row, login)))


def mirror(state):
    """Every entry that holds a sign-in shows what is known about it, whichever of them was asked."""
    keys = [(r, r["key"]) for r in state["items"].values() if r["kind"] == "api_key" and account_usage.vendor(r.get("key"))]
    others = [(r, login) for r in state.get("secrets", {}).values() for login in [login_in(r)] if login]
    account_usage.mirror(state, keys + others, time.time())


def by_hand_once(state, token):
    """The allowance the keys have, one free check by hand a day, from the same book: a Claude token has it wherever it is
    kept. Returns how to give it back when nothing was sent."""
    slot, day = hashlib.sha256(("afu-probe:" + token).encode()).hexdigest(), datetime.now().date().isoformat()
    slots = state["daily_jobs_v7"] = {k:v for k,v in state.get("daily_jobs_v7", {}).items() if v["day"] >= day}
    if "quota" in slots.get(slot, {}).get("what", []):
        fail(429, "daily_limit", "这些项目今天已检查，明天再试。")
    slots[slot] = dict(day=day, what=sorted({"quota", *slots.get(slot, {}).get("what", [])}))

    def give_back(state):
        held = state.get("daily_jobs_v7", {}).get(slot)
        if held and held["day"] == day:
            held["what"] = [x for x in held["what"] if x != "quota"]
    return give_back


def _login(row, fetch, token):
    """Its own usage and nothing else; one that says it has ended is not sent at all."""
    if ended(token):
        found, retry = ("login_expired", [], None), None
    else:
        host, path, headers = account_usage.request(token)
        at_home(token, host)
        try:
            status, heads, raw = fetch(host, "GET", path, headers, None)
            found = account_usage.understand(account_usage.vendor(token), status, _json(raw))
        except Exception as exc:
            heads, found = {}, ("unsent" if getattr(exc, "unsent", False) else "temporary", [], None)
        retry = account_usage.retry_after(heads.get("retry-after"), time.time())
    cause = account_usage.keep(row, token, *found, time.time(), retry)["cause"]
    # "rejected" is this table's word for a credential the vendor no longer takes.
    return cause == "ok", {"ok": "", "login_expired": "rejected"}.get(cause, cause), account_usage.SAID[cause], None


def https(proxy):
    """One HTTPS request. An error with .unsent means no application data was sent."""
    def fetch(host, method, path, headers, body):
        at_home(headers.get("Authorization", "").split(" ")[-1], host)
        try:
            conn = provider_https(host, proxy(), time.monotonic() + 15)
            conn.connect()
        except Exception as exc:
            error = OSError("connect")
            error.unsent = True
            raise error from exc
        try:
            conn.request(method, path, body=body, headers=dict(
                {"User-Agent": "AfuKeyVault/7"}, **headers, Host=host, Accept="application/json", Connection="close"))
            conn.sock and conn.sock.settimeout(15)
            with conn.getresponse() as res:
                return res.status, {k.lower(): v for k, v in res.getheaders()}, res.read(65536)
        finally:
            conn.close()
    return fetch


# A token filed with its own address may belong to a self-hosted site: it is only sent to the vendor when the
# address is the vendor's.
HOMES = {"github": ("github.com",), "gitlab": ("gitlab.com",), "cloudflare": ("cloudflare.com",),
         "aws": ("amazon.com", "amazonaws.com"), "huggingface": ("huggingface.co",), "telegram": ("telegram.org", "t.me")}


HOMES.update(fofa=('fofa.info',), shodan=('shodan.io',), quake=('quake.360.net','quake.360.cn'),
             zoomeye=('zoomeye.ai',), fullhunt=('fullhunt.io',), netlas=('netlas.io',))
HOMES.update(slack=('slack.com',), discord=('discord.com',), censys=('censys.io',))


def elsewhere(row):
    url = row.get("url", "").strip()
    if not url:
        return False
    try:
        host = urlsplit(url if "//" in url else "//" + url).hostname or ""
    except ValueError:
        return True
    return not any(host == d or host.endswith("." + d) for d in HOMES.get(row["service"], ()))


def auto(row):
    if row.get("quota_blocked"):
        return False
    key = row.get('secret','')
    if global_key(row):
        return row.get('cf_global') is True and not row.get('url') and valid_mail(row.get('username',''))
    if key.startswith('cfk_') or (row['service']=='cloudflare' and looks_global(key)):
        return False
    if key.startswith(('cfat_','cfut_')) and row['service']!='cloudflare':
        return False
    if row['service']=='cloudflare' and ((key.startswith('cfat_') and not row.get('account')) or
                                         (key.startswith('cfut_') and row.get('account'))):
        return False
    login = login_in(row)
    if login:
        return not login_astray(row, login)
    for prefix, service in (('ghp_', 'github'), ('github_pat_', 'github'), ('glpat-', 'gitlab'), ('hf_', 'huggingface')):
        if key.startswith(prefix) and service != row['service']:
            return False
    if at.NON_AI.search(key) and not (
            row['service']=='telegram' and re.fullmatch(r'[0-9]{6,16}:[A-Za-z0-9_-]{30,}',key) or
            row['service']=='slack' and re.fullmatch(r'xoxb-[A-Za-z0-9-]{16,}',key)):
        return False
    return row['service'] in at.ALLOWED.get(row['kind'],'').split() and row['kind'] != 'webhook' and SERVICES.get(row["service"], (None, None))[1] is not None \
        and bool(row["secret"]) and not elsewhere(row)


def due(row, moment, state=None):
    if global_key(row) or not auto(row) or row.get("paused"):
        return False
    login = login_in(row)
    if login:  # the token's turn, not the entry's; its own clock only spaces out tries that never left
        seconds = ((state or {}).get("settings") or {}).get("refresh_minutes", 0) * 60
        return not moment < row.get("next_at", 0) <= moment + 900 and account_usage.unattended(state or {}, login, moment, seconds)
    if row.get("last_auto") is not None and moment - row["last_auto"] < EVERY:
        return False
    sent = row.get("sent_at")
    if sent and moment - sent < 300:
        return False
    return row.get("next_at", 0) <= moment or row.get("next_at", 0) > moment + 2 * EVERY


def examine(row, fetch):
    """Run the check. Returns (ok, cause, words, expires) and never raises or repeats what the vendor said."""
    try:
        login = login_in(row)
        if global_key(row):
            return _global_profile(row,fetch)
        return _login(row, fetch, login) if login else SERVICES[row["service"]][1](row, fetch)
    except Exception as exc:
        if getattr(exc, "unsent", False):
            return False, "unsent", "没连上对方（本机网络或代理没通），稍后自动再试", None
        return False, "no_answer", "发出去了但没拿到结果", None


def zoned(value):
    """A vendor's expiry, only if it is a full time with a zone; anything else would break every later read."""
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return when.astimezone(timezone.utc).isoformat(timespec="seconds") if when.tzinfo else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def record(row, found, moment):
    ok, cause, words, expires = found
    row.pop("sent_at", None)
    login = login_in(row)
    if login:
        if cause == "no_answer":
            account_usage.keep(row, login, "temporary", [], None, moment)
        row["next_at"] = moment + 900 if cause == "unsent" else 0
        if cause == "no_scope":
            row.pop("check", None)
        if not ok and cause != "rejected":  # no answer about the sign-in; what stands is in account_usage, and so are the words
            return
        known = row.get("check") or {}
        if (known.get("ok"), known.get("cause")) != (ok, cause):  # hourly, so only a change is worth a line
            row["log"] = (row.get("log", []) + [dict(at=stamp(moment), title="查账号用量", ok=ok, text=words)])[-30:]
        row["check"] = dict(ok=ok, cause=cause, reason=words, at=int(moment))
        row["paused"] = False
        return
    if cause == "unsent":
        # Nothing was tried, so what was known before stands and it is simply tried again.
        row["try_note"] = words
        row["next_at"] = max(moment + 900, row.get('last_auto', 0) + EVERY) if 'last_auto' in row else moment + 900
        return
    row.pop("try_note", None)
    row["check"] = dict(ok=ok, cause=cause, reason=words, at=int(moment))
    row["log"] = (row.get("log", []) + [dict(at=stamp(moment), title="官方接口查验", ok=ok, text=words)])[-30:]
    # Only a clean success keeps being checked by itself; "today's quota is gone" waits for tomorrow.
    row["paused"] = not ok and cause != "quota_daily"
    row["next_at"] = moment + EVERY
    if zoned(expires):
        row["expires_at"] = zoned(expires)


def _counters(row):
    m = row.get('official_member', {})
    counts = dict(m.get('balances', {}))
    if 'remaining' in m:
        counts[m['unit']] = m['remaining']
    if 'used' in m:
        counts['已用反向'] = -m['used']
    return counts


def _forget_expiry(row):
    if row.pop('official_expiry', None):
        row['expires_at'] = row.pop('manual_expiry', None)


def _block(state, vendor, moment):
    reason = '首次连读发现额度减少，可能扣费或另有消费；该平台已停止查询，请手填。'
    state.setdefault('blocked_platforms', {})[vendor] = reason
    for item in state['secrets'].values():
        if item['kind'] == 'platform' and item['service'] == vendor:
            item['quota_blocked'] = reason
            item.pop('official_member', None)
            _forget_expiry(item)
            record(item, (False, 'possible_charge', reason, None), moment)


def check(service, ident, fetch=None, scheduled=False):
    """Claim, send with the library unlocked, write back. Used by the watcher and by the button."""
    fetch = fetch or getattr(service, "secret_fetch", None) or https(service.proxy)
    moment = time.time()
    with service.store.locked() as fd:
        vid, state = service.store.load(fd)
        row = state.get("secrets", {}).get(ident)
        if row is None or not auto(row):
            return False
        login = login_in(row)
        give_back = None
        # The watcher decided from an older read; a test by hand may have failed or passed it since.
        if scheduled and not due(row, moment, state):
            return False
        if login:
            mirror(state)
            if not scheduled and account_usage.vendor(login) == "claude":
                give_back = by_hand_once(state, login)
            if not scheduled and account_usage.by_hand(state, login, moment):
                return False  # just read, or told to wait: nothing is sent, and nothing taken off the day's allowance
        elif row.get("sent_at") and moment - row["sent_at"] < 60:
            return False
        platform = row['kind'] == 'platform'
        if platform:
            if row['service'] in state.get('blocked_platforms', {}):
                return False
            if any(r['service'] == row['service'] and r.get('sent_at') and moment-r['sent_at'] < 300
                   for r in state['secrets'].values()):
                return False
            if scheduled:
                row['last_auto'] = moment
        if login:
            account_usage.leave(state, login, moment)
        row["sent_at"] = moment
        service.store.save(fd, vid, state)
    for k in ('official_member', 'scopes', 'rate'):
        row.pop(k, None)
    found = examine(row, fetch)
    trial = platform and scheduled and not row.get('quota_verified')
    decreased = False
    if trial and found[0]:
        first = _counters(row)
        row.pop('official_member', None)
        found = examine(row, fetch)
        second = _counters(row)
        decreased = any(second[k] < first[k] for k in first.keys() & second.keys())
        if not found[0] or not first or first.keys() != second.keys():
            found = (False, 'unverified', '首次连读额度无法核对，已暂停自动查，请确认', None)
    with service.store.locked() as fd:
        current, state = service.store.load(fd)
        latest = state.get("secrets", {}).get(ident)
        if current == vid and decreased:
            _block(state, row['service'], time.time())
            service.store.save(fd, vid, state)
            return True
        if current == vid and login:  # the token was asked, whatever became of the entry meanwhile
            account_usage.back(state, login, row["account_usage"])
            if found[1] == 'unsent' and give_back:
                give_back(state)
            if latest is not None and latest.get("sent_at") == row["sent_at"] and login_in(latest) == login:
                latest["account_usage"] = row["account_usage"]
                record(latest, found, time.time())
            mirror(state)
            service.store.save(fd, vid, state)
            return True
        if current == vid and latest is not None and \
                all(latest.get(k) == row.get(k) for k in ("secret", "service", "username", "account", "url", "sent_at")):
            if found[1] != 'unsent':
                _forget_expiry(latest)
            if found[0] and zoned(found[3]):
                latest['manual_expiry'] = latest.get('expires_at')
            if trial and found[0]:
                latest['quota_verified'] = True
            record(latest, found, time.time())
            if found[1] != 'unsent':
                for k in ('official_member', 'scopes', 'rate'):
                    latest.pop(k, None)
            if found[0]:
                for k in ('official_member', 'scopes', 'rate'):
                    if k in row:
                        latest[k] = row[k]
                if zoned(found[3]):
                    latest['official_expiry'] = latest['expires_at']
                if latest.get('official_member') or latest.get('official_expiry'):
                    latest.setdefault('official_member', {})['checked_at'] = stamp(time.time())
            service.store.save(fd, vid, state)
    return True


def stuck(row, moment):
    """A request that left and was never written back."""
    return bool(row and row.get("sent_at") and moment - row["sent_at"] >= 300 and not row.get("paused"))


def round(service):
    with service.store.locked() as fd:
        _, state = service.store.load(fd)
    moment = time.time()
    for ident, row in state.get("secrets", {}).items():
        if service.stop.is_set():
            return
        try:
            # It counts as a failure and waits for the owner.
            if stuck(row, moment):
                with service.store.locked() as fd:
                    vid, fresh = service.store.load(fd)
                    latest = fresh.get("secrets", {}).get(ident)
                    if stuck(latest, moment):
                        record(latest, (False, "no_answer", "发出去了但没拿到结果", None), moment)
                        if login_in(latest):
                            account_usage.back(fresh, login_in(latest), latest["account_usage"])
                            mirror(fresh)
                        service.store.save(fd, vid, fresh)
            elif due(row, moment, state):
                check(service, ident, scheduled=True)
        except Exception as exc:
            logging.warning("secret check failed (%s)", type(exc).__name__)


# MARK: what the App reads

def view(row, privacy):
    clean = privacy.clean
    secret = row.get("secret", "")
    login = login_in(row)
    usage = account_usage.view(row, login) if login and auto(row) else None
    kind = at.display_kind(row)
    if kind in at.LOCAL_KINDS:
        seen = dict(state='manual', reason='仅保管，不代登录，不自动探测；到期日由你填写。', at=None, paused=False)
    elif global_key(row) and not row.get('check'):
        seen = dict(state='waiting',reason='仅所有者手动核对邮箱，后台不会使用全局密钥',at=None,paused=False)
    elif row.get('service')=='cloudflare' and looks_global(secret):
        seen = dict(state='manual',reason='疑似全局密钥，请编辑并选择 Cloudflare Global API Key，补充邮箱。',at=None,paused=True)
    elif row.get('quota_blocked'):
        seen = dict(state='manual', reason=row['quota_blocked'], cause='possible_charge', at=None, paused=True)
    elif usage:
        seen = dict(state={"ok": "ok", "expired": "bad"}.get(usage["state"], "waiting"), reason=usage["reason"], paused=False,
                    cause="rejected" if usage["state"] == "expired" else usage["cause"], at=usage["checked_at"])
    elif login:
        seen = dict(state="manual", reason="没法自动测（这是登录令牌，却填了别处的地址，不会发出去）", at=None, paused=False)
    elif not login and row["kind"] in ("token", "other") and row["service"] == "other" and account_usage.RENEWAL.search(secret):
        seen = dict(state="manual", reason="没法自动测（只存了续期用的令牌，这里不替你续期，查不了用量）", at=None, paused=False)
    elif SERVICES[row["service"]][1] and elsewhere(row):
        seen = dict(state="manual", reason="没法自动测（填了自己的地址，不会把令牌发到官方站）", at=None, paused=False)
    elif not auto(row):
        seen = dict(state="manual", reason="没法自动测（不会替你登录试）" if row["kind"] == "password"
                    else "备注不用测" if row["kind"] == "note" else "没法自动查，点开官网看" if row["kind"] == "platform"
                    else "没法自动测（没有安全的查验办法）",
                    at=None, paused=False)
    elif row.get("check"):
        c = row["check"]
        seen = dict(state="ok" if c["ok"] else "waiting" if c["cause"] == "quota_daily" else "bad",
                    reason=c["reason"], cause=c["cause"], at=stamp(c["at"]), paused=bool(row.get("paused")))
    else:
        seen = dict(state="waiting", reason=row.get("try_note") or ("请确认后再测" if row.get("paused") else "还没测，马上会自动测"), at=None, paused=bool(row.get("paused")))
    if row.get("try_note") and not usage and auto(row) and row.get("check"):
        seen["reason"] += "；刚才" + row["try_note"]
    tail = secret[-4:] if row["kind"] == "token" and not at.sensitive(row) and len(secret) >= 16 else ""
    from gateway_api import public_flags
    flags = public_flags(row)
    flags['gateway'] = False
    vendor = 'cloudflare_global' if global_key(row) else row['service']
    mode = ''
    if vendor=='cloudflare_global':
        mode = '邮箱 + Global API Key'
    elif vendor=='github':
        mode = '精细权限 PAT' if secret.startswith('github_pat_') else '经典 PAT' if secret.startswith('ghp_') else 'GitHub Token'
    elif vendor=='cloudflare':
        mode = '账户 API Token' if row.get('account') else '用户 API Token'
    return dict(**flags, **ai_info(row), **(dict(credential_type=mode) if mode else {}), **(dict(account_usage=usage) if usage else {}), description=clean(row.get('description','')), sensitive=at.sensitive(row), allow_cli=bool(row.get('cli_grant')),
                fields=row.get('fields',{}), purpose=row.get('purpose',''), used_in=row.get('used_in',''),
                linked_account=row.get('linked_account',''), membership=at.membership(shown(row)),
                scopes=row.get('scopes',[]), permission_warning=at.warning(row),
                id=row["id"], kind=kind, service=vendor, provider=vendor,
                label=clean(row["label"]), username=clean(row["username"]), base_url=clean(row["url"]),
                note=clean(row["note"]), tags=row["tags"], masked_key=("••••…" + tail) if tail else "••••" if secret else "",
                account=row.get("account", ""), created_at=row["created_at"], updated_at=row["updated_at"],
                expires_at=row.get("expires_at"), check=seen, log=row.get("log", []), rate=None if (row.get("rate") or {}).get("windows") else row.get("rate"))


def views(state, privacy):
    return [view(r, privacy) for r in sorted(state.get("secrets", {}).values(), key=lambda r: r["created_at"])]


# MARK: adding and changing

def edit(state, body, old=None):
    if not isinstance(body, dict) or not set(body) <= FIELDS or not all(
            isinstance(body[k], str) for k in set(body) - {"tags", "expires_at", "fields", "membership", "allow_cli"}):
        raise HttpError(400)
    table = state.setdefault("secrets", {})
    if old is None:
        kind = body.get("kind")
        if kind not in KINDS:
            raise HttpError(400)
        if len(table) >= MAX_ITEMS:
            fail(409, "full", "条目太多了。")
        row = dict(id=secrets.token_hex(16), kind=kind, service="other", label="", username="", url="", note="",
                   gateway_origin="manual", secret="", account="", tags=[], created_at=iso(None), expires_at=None)
    else:
        row = dict(old)
        if body.get("kind", row["kind"]) != row["kind"]:
            raise HttpError(400)
    for name, key in (("service", "service"), ("label", "label"), ("username", "username"), ("base_url", "url"),
                      ("account", "account")):
        if name in body:
            row[key] = body[name].strip()
    # Persist new profiles as a non-probing password with explicit deny for older readers.
    if old is None and row['kind'] in at.PROFILES:
        row.update(sealed_profile=row['kind'], kind='password')
    kind = at.display_kind(row)
    if kind in at.LOCAL_KINDS:
        row.update(sensitive=True, allow_ai=False)
        row.pop('cli_grant', None)
        if body.get('allow_cli') is not None or row['service'] != 'other' or row['account']:
            raise HttpError(400)
        if kind in at.PROFILES and not row['label']:
            row['label'] = at.PROFILES[kind]
    # A note's text is its secret: it is never part of a list.
    given = body.get("api_key") or (body.get("note") if row["kind"] == "note" else "")
    if given:
        if row["secret"] != given:
            row.pop("owned", None); row.pop("gateway", None)
        row["secret"] = given
    if row["kind"] != "note" and "note" in body:
        row["note"] = body["note"]
    if "tags" in body:
        if not isinstance(body["tags"], list) or len(body["tags"]) > 24:
            raise HttpError(400)
        row["tags"] = list(dict.fromkeys(label(x) for x in body["tags"]))
    if "expires_at" in body:
        value = body["expires_at"]
        if value is not None:
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset().total_seconds()
            except (AttributeError, TypeError, ValueError):
                raise HttpError(400) from None
        row["expires_at"] = value
    if row["kind"] not in ("platform", "membership") and recon(row["label"], row["url"], row["username"], *row["tags"],
             content=(row["note"], row["secret"] if row["kind"] == "note" else "")):
        fail(409, "recon", RECON_DETAIL)
    # Keep the stored service backward compatible. Older versions see a protected,
    # non-probing "other" token and an explicit deny rather than a Bearer token.
    if row['service']=='cloudflare_global' or global_key(row):
        if row['kind']!='token' or row['service'] not in ('other','cloudflare_global') or row['account'] or row['url']:
            fail(400,'global_mode','全局密钥只配注册邮箱，不要填写账户 ID 或网址。')
        if not valid_mail(row['username']):
            fail(400,'email','请填 Cloudflare 注册邮箱。')
        if not re.fullmatch(r'(?:cfk_[A-Za-z0-9_-]{40,80}|[0-9a-f]{37,45})',row['secret'].strip()):
            fail(400,'key_type','这不像 Cloudflare Global API Key，请检查类型。')
        row.update(service='other',cf_global=True,sensitive=True,allow_ai=False)
        row.pop('cli_grant',None)
    elif row['secret'].startswith('cfk_') or (row['service']=='cloudflare' and looks_global(row['secret'])):
        fail(400,'global_mode','请在令牌中选 Cloudflare Global API Key 并填写邮箱。')
    elif row['secret'].startswith(('cfut_','cfat_')) and row['service']!='cloudflare':
        fail(400,'token_type','请选 Cloudflare API Token。')
    elif row['service']=='cloudflare':
        if row['secret'].startswith('cfat_') and not row['account']:
            fail(400,'missing_account','账户 API Token 必须填写 Cloudflare 账户 ID。')
        if row['secret'].startswith('cfut_') and row['account']:
            fail(400,'unexpected_account','用户 API Token 请留空账户 ID。')
        if row['secret'].startswith(('github_pat_','ghp_')):
            fail(400,'token_type','请选 GitHub。')
    if row['service'] != 'other' and row['service'] not in at.ALLOWED.get(row['kind'],'').split():
        raise HttpError(400)
    if row['kind'] == 'membership':
        if row['secret'] or row['note'] or row['url'] or row['username'] or row['account']:
            raise HttpError(400)
    elif not row['secret'].strip():
        fail(400, "empty", "还没填密码或内容。")
    if len(row["secret"].encode()) > (32768 if row["kind"] in ("ssh", "certificate") else 8000) or len(row["note"]) > 2000 or len(row["username"]) > 200 \
            or len(row["url"]) > 300 or "\x00" in row["secret"]:
        fail(400, "too_long", "内容太长了。")
    if row['kind'] in ('cloud','vps','email') and not row['username']:
        raise HttpError(400)
    if row['kind'] in ('cloud','token','payment','platform') or (row['kind']=='bot' and SERVICES[row['service']][1]):
        row["secret"] = row["secret"].strip()
        if row["service"] != "other" and not re.fullmatch(r"[!-~]+", row["secret"]):
            fail(400, "bad_token", "令牌里有空格或中文，多半是复制错了。")
    if row["account"] and not re.fullmatch(r"[a-f0-9]{32}", row["account"]):
        fail(400, "bad_account", "Cloudflare 账户 ID 是 32 位字母和数字。")
    rotated = old is not None and any(old.get(k) != row.get(k) for k in ('secret','service','username','account','url'))
    if rotated:
        if managed(row) or managed(old) or shut(old):  # new contents do not reopen it
            row['allow_ai'] = False
        for k in ('cli_grant','official_member','manual_member','official_expiry','manual_expiry','quota_verified','scopes','log'):
            row.pop(k, None)
    if 'expires_at' in body:
        row.pop('official_expiry', None)
        row.pop('manual_expiry', None)
        if 'expires_at_date_only' in row.get('official_member', {}):
            row['official_member'] = dict(row['official_member'])
            row['official_member'].pop('expires_at_date_only')
    try:
        at.metadata(row,body)
    except (ValueError, TypeError, OverflowError):
        raise HttpError(400) from None
    if kind in at.PROFILES:
        if row.get('fields') or row['username'] or not row['secret'].isprintable():
            fail(400, 'sealed', '凭据请放在专用的单行密文栏里。')
        if kind == 'nezha':
            try:
                origin = urlsplit(row['url'])
                if (not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?', row['url'])
                        or not origin.hostname or origin.port == 0):
                    raise ValueError()
            except ValueError:
                fail(400, 'panel', '只填 HTTPS 面板根地址，不要带路径、账号、查询参数或令牌。')
            row['url'] = row['url'].rstrip('/')
        elif row['url']:
            raise HttpError(400)
    if kind == 'ssh':
        fields = row.get('fields', {})
        node = fields.get('node_id')
        if node and (not fields.get('panel') or not re.fullmatch('[1-9][0-9]{0,18}', node)):
            fail(400, 'node', '填节点 ID 时需同时填哪吒面板别名，ID 应为正整数。')
    if row['kind']=='membership' and not row.get('fields',{}).get('service_name'):
        raise HttpError(400)
    if row['kind']=='vps' and not row.get('fields',{}).get('host'):
        raise HttpError(400)
    if not row['label'] and row['kind'] not in ('note','password','token'):
        row['label'] = row.get('fields',{}).get('service_name') or at.NAMES.get(row['service'], at.TITLES[row['kind']])
    if not row['label'] and global_key(row):
        row['label'] = 'Cloudflare Global API Key'
    if not row["label"]:
        row["label"] = SERVICES[row["service"]][0] + "令牌" if row["kind"] == "token" else \
            row["url"] or row["username"] or ("备注" if row["kind"] == "note" else "账号")
    row["label"] = label(row["label"][:100])
    shown = (row["label"], row["url"], row["note"], row["username"], *row["tags"])
    shown += tuple(row.get('fields',{}).values()) + tuple(row.get(k,'') for k in ('purpose','used_in','linked_account'))
    shown += tuple(str(v) for v in row.get('manual_member',{}).values())
    if row['secret'] and (len(row['secret']) >= 6 or at.sensitive(row)) and any(row["secret"] in text for text in shown):
        fail(409, "secret_in_text", "名称、账号或备注里带着密码原文，请去掉。")
    if not PublicFields(state["items"].values()).safe(" ".join(shown)):
        fail(409, "secret_in_text", "名称或备注里带着某把 Key 的原文，请去掉。")

    def same(r):
        return (r["kind"], r["service"], r["username"], r["url"], r["secret"],
                r.get('fields',{}).get('service_name'), r.get('fields',{}).get('host'), r.get('linked_account',''))
    if (old is None or same(old) != same(row)) and any(
            r["id"] != row["id"] and same(r) == same(row) for r in table.values()):
        fail(409, "duplicate", "这一条已经在库里了。")
    if old is None or rotated:
        for key in ("check", "paused", "next_at", "sent_at", "try_note", "rate"):
            row.pop(key, None)
        if old is not None and "expires_at" not in body:
            row["expires_at"] = None
    row.pop('quota_blocked', None)
    if row['kind'] == 'platform' and row['service'] in state.get('blocked_platforms', {}):
        row.update(quota_blocked=state['blocked_platforms'][row['service']], paused=True)
    row["updated_at"] = iso(None)
    table[row["id"]] = row
    return row


def owner(store, state, device):
    from gateway_api import owner_session
    return owner_session(state['devices'], device, getattr(store,'gateway_owners',{}))


def cli_devices(state):
    # Bind consent to an existing, permanent provision, not to a future device with the same label.
    return {i:d['sha256'] for i,d in state['devices'].items()
            if d.get('label') == 'Mac 取用命令 yaoshi' and 'until' not in d}


def reveal_allowed(store, state, device, row, event):
    if row['kind'] == 'membership':
        return False
    if getattr(event,'mcp',False) or state['devices'][device]['label'].startswith('AI 接入'):
        return False
    if global_key(row) or at.display_kind(row) in at.LOCAL_KINDS:
        return owner(store,state,device)
    if not at.sensitive(row):
        return True
    return owner(store,state,device) or (device in cli_devices(state) and
            row.get('cli_grant',{}).get(device) == state['devices'][device]['sha256'])


def paired(store, state, device):
    d = state['devices'].get(device, {})
    return bool(d.get('sha256') and d.get('until', 0) > time.time() and
                d['sha256'] == getattr(store, 'ai_sessions', {}).get(device))


def ai_info(row):
    """Whether the owner lets the assistant use this entry. Decided on every request, never written into old rows."""
    if at.display_kind(row) in at.LOCAL_KINDS:
        return dict(ai_allowed=False, ai_source='unavailable')
    if global_key(row) or (row.get('secret') or '').startswith('cfk_') or (
            row.get('service')=='cloudflare' and looks_global(row.get('secret',''))):
        return dict(ai_allowed=False,ai_source='unavailable')
    if managed(row) and 'allow_ai' not in row:
        return dict(ai_allowed=False,ai_source='default')
    if row['kind'] in ('membership','account') or not (row.get('key') or row.get('secret')):
        return dict(ai_allowed=False, ai_source='unavailable')
    # An empty grant is what an earlier version kept when the owner had switched an entry off. It only ever had that
    # switch for protected kinds; on an ordinary key the mark means nothing.
    closed = row.get('cli_grant') == {} and at.sensitive(row)
    return dict(ai_allowed=row.get('allow_ai', not closed) is True,
                ai_source='owner' if 'allow_ai' in row or closed else 'default')


def shut(row):
    """The owner switched this one off, in so many words: neither the assistant nor yaoshi gets it."""
    return ai_info(row) == dict(ai_allowed=False, ai_source='owner')


def yaoshi(state, device):
    return state['devices'][device]['label'].startswith('Mac 取用命令')


def ai_env(row):
    """One entry as environment variables: the credential, and each auxiliary field that is filled in."""
    url = row.get('base_url') or row.get('url') or ''
    if row['kind'] == 'api_key':
        import v5_state as vs
        if vs.watchable(row):  # the address yaoshi hands over too
            url = 'https://' + vs.site(row) + vs.api_prefix(row)
    given = dict(secret=row.get('key') or row.get('secret'), username=row.get('username'), url=url,
                 account_id=row.get('account'), **row.get('fields',{}))
    if not ai_info(row)['ai_allowed']:
        return {}
    out = {'AFU_' + k.upper():v for k,v in given.items() if v}
    if managed(row) and row.get('allow_ai') is True and not elsewhere(row):
        if row['service']=='github':
            out.update(GH_TOKEN=row['secret'], GITHUB_TOKEN=row['secret'])
        elif row['service']=='cloudflare':
            out['CLOUDFLARE_API_TOKEN'] = row['secret']
            if row.get('account'):
                out['CLOUDFLARE_ACCOUNT_ID'] = row['account']
    return out


# password=… in a connection string, …Key= in a cloud one, access_token= in an address.
NAMED = re.compile(r"""(?i)(?:password|passwd|pwd|pass|secret|token|key|sign)\s*=\s*("[^"]*"|'[^']*'|[^\s;&,]+)""")
LOGIN = re.compile(r'(?:[\w+.:-]+://)?[^:/@\s]*:(.+)@')  # user:password@, with or without a scheme, whatever is in it


def components(value):
    """The credential and the parts of it that are secrets by themselves."""
    from urllib.parse import unquote
    whole = value.strip()
    yield value
    yield whole
    for line in whole.splitlines():
        for part in (line, *re.split('[:：=]', line, 1)[1:]):
            if len(part.strip()) >= 4:
                yield part.strip()
    # A row of recovery codes, or a seed in groups of four: each is printed on its own sooner or later.
    codes = [c for c in re.split('[\\s,，;；、|]+', whole) if c]
    alike = len(codes) > 1 and len(set(map(len, codes))) == 1
    for code in codes:
        if len(code) >= 4 and (alike or re.search('[0-9]', code)):
            yield code
    login = LOGIN.match(whole)
    for found in [m[1].strip('"\'') for m in NAMED.finditer(whole)] + ([login[1]] if login else []):
        if found:
            yield found
            yield unquote(found)


def ai_privacy(state):
    """What the assistant's words are checked against, going in and coming back. Long material only: refusing or blanking
    a short password would answer whether a guess was right, for entries that are switched off too. A heading inside a
    note is not a secret either, and hiding it would blank every entry named after it."""
    return PublicFields(state['items'].values(), ({'key':v} for r in state.get('secrets',{}).values()
        for v in components(r.get('secret','')) if len(v) >= 16 and (v == r['secret'] or re.search('[0-9]', v))))


CLOSED = '这条已在钥匙库里关掉，要用请老板在网页打开'
AI_OFF = dict(owner=CLOSED + '。', default='这一条现在不给 AI 用。',
              unavailable='这一条没有可取用的凭据，只能查看和整理。')


def assistant_views(state, rows):
    from v5_state import clean
    privacy = ai_privacy(state)
    result = []
    for x in rows:
        safe = {k:x[k] for k in ('label','purpose','used_in','description','tags','membership','expires_at','masked_key')}
        safe['check'] = {k:v for k,v in x['check'].items() if k in ('state','reason','at','paused','cause')}
        out = clean(safe, privacy)
        out['check']['state'] = x['check']['state']
        out.update({k:x[k] for k in ('id','kind','service','provider','sensitive','ai_allowed','ai_source')})
        if 'account_usage' in x:  # percentages and times, in our own words
            out['account_usage'] = x['account_usage']
        out.update(base_url='',log=[],gateway=False)
        result.append(out)
    return result


def official_expiry(row):
    """Whether the date shown for this entry is the vendor's own, by the same rule that shows it. A refresh that
    failed since does not turn the last official date into one to overwrite."""
    q = row.get('quota_v5') or {}
    if q.get('expires_at'):
        row = dict(row, quota_v5=dict(q, state='available', stale=False))
    return at.membership(row)['sources'].get('expires_at') == 'official'


EDITABLE = frozenset(('label','purpose','used_in','tags','expires_at','note'))


def organize(state, row, updates):
    """The assistant's tidying of one entry. Never the credential, never a switch, and never the owner's own note,
    which the assistant cannot read and would overwrite blind: its remark is kept beside it, as description."""
    from vault_data import VaultError
    from v5_state import stamp as canonical
    if not isinstance(updates,dict) or not updates or updates.keys() - EDITABLE:
        raise HttpError(403)
    changes = {}
    try:
        for k,v in updates.items():
            if k == 'expires_at':
                if v is not None and not isinstance(v,str):
                    raise ValueError
                v = canonical(v)
            elif k == 'tags':
                if not isinstance(v,list) or len(v)>24:
                    raise ValueError
                v = list(dict.fromkeys(label(t) for t in v))
            else:
                v = label(v) if k == 'label' else at.text(v)
            changes['description' if k == 'note' else k] = v
    except (VaultError,ValueError,TypeError,OverflowError):
        raise HttpError(400) from None
    strings = [v for v in changes.values() if isinstance(v,str)] + changes.get('tags',[])
    if row['kind'] not in ('platform','membership') and recon(*strings):
        fail(409, 'recon', RECON_DETAIL)
    privacy = ai_privacy(state)
    if not all(privacy.safe(v) for v in strings):
        fail(409, 'secret_in_text', '这些文字里带着某条的密码或钥匙原文，请去掉。')
    if 'expires_at' in changes:
        if official_expiry(row):
            fail(409, 'official_expiry', '到期时间来自官方，不用手改。')
        row.pop('manual_expiry',None)
    row.update(changes, updated_at=iso(None))


@contextmanager
def recorded(service, state, device, ident, agent, method='MCP'):
    """One thing the assistant does to one entry, in the owner's list of them whether it was let through or not."""
    import usage_log
    event = usage_log.Event(service, mcp=True)
    event.tool = agent
    event.bind(state, device, ident)
    event.method, status = method, 503
    try:
        yield
        status = 200
    except HttpError as error:
        status = 409 if error.status == 403 else error.status  # said as "this entry may not", not "wrong origin"
        raise
    finally:
        event.finish(status)


def use(service, state, device, ident, agent, release):
    """One use by the paired assistant: looked up again, written down, and only then let through, under the store lock.
    release: hand over the values as well. Only the private child that runs the command asks for that; for a name in
    yaoshi's table it is yaoshi that fetches them."""
    import usage_log
    row = state.get('secrets',{}).get(ident) or state['items'].get(ident)
    with recorded(service, state, device, ident, agent):
        if not row:
            raise HttpError(404)
        info = ai_info(row)
        if not info['ai_allowed']:
            fail(403, 'ai_off', AI_OFF[info['ai_source']])
        service.ai_uses.spend(device)
        if release:
            try:
                usage_log.usage(service.journal.folder, dict(at=datetime.now().astimezone().isoformat(), agent=agent,
                                entries=[dict(id=ident)], result='已执行', receipt=True))
            except Exception:
                raise HttpError(503) from None
    return dict(ok=True, env=ai_env(row)) if release else {'ok':True}


def handle(service, path, auth, body):
    """The /v2/items routes for these kinds. None means the request is about a key and not ours."""
    parts = path.split("/")[3:]
    with service.store.locked() as fd:
        vid, state = service.store.load(fd)
        device = require_device(state, auth, path)
        boss = owner(service.store,state,device)
        assistant = state['devices'][device]['label'].startswith('AI 接入')
        if not isinstance(body, dict):
            raise HttpError(400)
        table = state.get("secrets", {})
        target = table.get(parts[0]) if parts else None
        kind = at.display_kind(target) if target else body.get('kind')
        if isinstance(kind, str) and kind in at.LOCAL_KINDS:
            # Paired MCP may still organize metadata under the checks below.
            if not (assistant and target and 'mcp_edit' in body):
                if not boss or assistant or body.keys() & {'allow_cli', 'allow_ai', 'probe', 'mcp_use', 'mcp_take'}:
                    fail(403, 'owner_only', '仅所有者可管理原文，不允许授权、取用或探测。')
        if body.get('service')=='cloudflare_global' or (target and global_key(target)):
            if not boss or assistant:
                fail(403,'owner_required','全局密钥仅可由所有者在钥匙库中操作。')
            if 'allow_cli' in body or 'allow_ai' in body:
                fail(403,'owner_only','全局密钥不能交给 AI 或取用命令。')
        if body.keys() & {'allow_ai','mcp_edit','mcp_use','mcp_take'}:
            agent = body.get('agent','')
            asked = {k:v for k,v in body.items() if k!='agent' or 'mcp_edit' not in body}
            if len(parts)!=2 or parts[-1]!='update' or len(asked)!=1 or not isinstance(agent,str):
                raise HttpError(403)
            what, value = next(iter(asked.items()))
            if what == 'allow_ai':
                if not boss or assistant or type(value) is not bool:
                    raise HttpError(403)
            elif not assistant:
                raise HttpError(403)
            elif not paired(service.store,state,device):
                raise HttpError(401)  # e.g. after a restart; the assistant signs in again by itself
            if what in ('mcp_use','mcp_take'):
                if not isinstance(value,str):
                    raise HttpError(403)
                return use(service, state, device, parts[0], value, what=='mcp_take')
            row = table.get(parts[0]) or state['items'].get(parts[0])
            if what == 'mcp_edit':
                with recorded(service, state, device, parts[0], agent, '整理'):
                    service.ai_edits.spend('AI')  # every assistant together: a new session is no new allowance
                    if not row:
                        raise HttpError(404)
                    if shut(row):
                        fail(403, 'ai_off', CLOSED + '。')
                    organize(state,row,value)
                    service.store.save(fd,vid,state)
                return dict(ok=True,**ai_info(row))
            if not row:
                raise HttpError(404)
            if ai_info(row)['ai_source']=='unavailable':
                raise HttpError(409)
            else:
                row.update(allow_ai=value,updated_at=iso(None))
            service.store.save(fd,vid,state)
            return dict(ok=True,**ai_info(row))
        if assistant and parts:
            if not paired(service.store,state,device) or not (
                    parts[-1]=='check' and body=={'what':['models','quota']} or
                    parts[-1]=='update' and body in ({'probe':True},{'probe':True,'confirm_paid':True})):
                raise HttpError(403)
            row = table.get(parts[0]) or state['items'].get(parts[0])
            if row and not ai_info(row)['ai_allowed']:
                fail(403, 'ai_off', AI_OFF[ai_info(row)['ai_source']])
        if 'allow_cli' in body and (assistant or not boss or len(parts)!=2 or parts[-1]!='update' or
                                    set(body)!={'allow_cli'} or type(body['allow_cli']) is not bool):
            raise HttpError(403)
        if not parts:
            if body.get("kind") not in KINDS:
                return None
            ident, op = edit(state, body)["id"], "create"
        else:
            ident, op = parts[0], parts[-1]
            if ident not in table:
                return None
            if table[ident]['kind'] == 'platform' and not boss:
                fail(403, 'owner_required', '这条平台记录需要所有者权限，请使用新的所有者登录码。')
            if at.sensitive(table[ident]) and not boss and (assistant or body != {'probe':True}):
                raise HttpError(403)
            if op == "delete":
                if body != {"confirm": ident}:
                    raise HttpError(400)
                del table[ident]
                service.store.save(fd, vid, state)
                return {"deleted": True}
            if op != "update":
                raise HttpError(409)
            if 'allow_cli' in body:
                if not at.sensitive(table[ident]) or table[ident]['kind']=='membership':
                    raise HttpError(400)
                if body['allow_cli'] and shut(table[ident]):
                    fail(409, 'ai_off', '这条已经关掉，请先打开「AI 使用」，再允许取用命令。')
                grant = cli_devices(state) if body['allow_cli'] else {}
                if body['allow_cli'] and len(grant)!=1:
                    fail(409,'cli_device','需要唯一的本机 yaoshi 配对设备。')
                if not body['allow_cli']:  # taking it away from the command takes it from the assistant as well
                    table[ident]['allow_ai'] = False
                table[ident].update(cli_grant=grant, updated_at=iso(None))
            elif body != {"probe": True}:
                edit(state, body, table[ident])
        if op != "update" or body != {"probe": True}:
            mirror(state)
            service.store.save(fd, vid, state)
    if body == {"probe": True}:
        if not auto(table[ident]):
            fail(409, "cannot_probe", "这一类没法自动测。")
        check(service, ident)
    elif auto(state["secrets"][ident]):
        service.wake.set()
    with service.store.locked() as fd:
        _, state = service.store.load(fd)
    if ident not in state.get("secrets", {}):
        raise HttpError(404)
    result = view(state['secrets'][ident], PublicFields(state['items'].values()))
    return {'item': restricted(result) if assistant else result}


def restricted(item):
    if not at.sensitive(item):
        return item
    return dict(id=item['id'], label=item['label'], sensitive=True, kind='other',
                check=dict(state=item['check']['state']), tags=[], base_url='')
