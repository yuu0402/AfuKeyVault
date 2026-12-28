"""Additive metadata for the existing sealed items and secrets tables. No I/O."""
from datetime import datetime, timezone
import math
import re
import unicodedata

# These are owner-only profiles of the sealed password record, not AI provider keys.
PROFILES = dict(nezha='哪吒面板', quark_cookie='夸克网盘 Cookie', drive115_cookie='115 网盘 Cookie')
LOCAL_KINDS = frozenset(PROFILES) | {'ssh'}


def quota_counts(rows, now=None):
    """One bucket per model key. Never infer an empty account from one sublimit."""
    now = now or datetime.now(timezone.utc)
    out = dict(total=0, positive=0, zero=0, stale=0, unknown=0)
    for row in rows:
        if row.get('kind') != 'api_key':
            continue
        out['total'] += 1
        # Stored quota is a display stub; overview rows already expose normalized quota.
        q = row.get('quota_v5', row.get('quota'))
        q = q if isinstance(q, dict) else {}
        value = q.get('remaining')
        bucket = 'unknown'
        if q.get('stale') or (row.get('quota_view') or {}).get('unconfirmed'):
            bucket = 'stale'
        elif (q.get('state') == 'available' and not q.get('unlimited')
              and type(value) in (int, float) and 0 <= value <= 2**53 and math.isfinite(value)):
            try:
                at = datetime.fromisoformat(q['checked_at'].replace('Z', '+00:00'))
                if 0 <= (now-at).total_seconds() <= 86400:
                    bucket = 'positive' if value > 0 else 'zero'
                else:
                    bucket = 'stale'
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                pass
        out[bucket] += 1
    return out


def display_kind(row):
    if row.get('kind') == 'password' and row.get('sealed_profile') in PROFILES:
        return row['sealed_profile']
    return row.get('kind')


TITLES = dict(**PROFILES, password='账号密码', token='令牌', note='备注', cloud='云密钥对', bot='机器人', payment='支付',
              dns='域名和 DNS', database='数据库连接串', ssh='SSH 私钥', certificate='证书', vps='VPS 登录',
              webhook='Webhook', email='邮箱授权码', totp='两步验证', recovery='恢复码', license='软件序列号',
              other='其他', platform='测绘平台', membership='会员订阅')
PLATFORMS = dict(fofa='FOFA', shodan='Shodan', censys='Censys', zoomeye='ZoomEye', quake='360 Quake',
                 hunter='鹰图', netlas='Netlas', binaryedge='BinaryEdge', daydaymap='DayDayMap',
                 onyphe='Onyphe', fullhunt='FullHunt', criminalip='Criminal IP', leakix='LeakIX')
NAMES = dict(cloudflare_global='Cloudflare Global API Key', github='GitHub', gitlab='GitLab', huggingface='Hugging Face', cloudflare='Cloudflare',
             aws='AWS', aliyun='阿里云', tencent='腾讯云', volcengine='火山引擎', stripe='Stripe',
             telegram='Telegram', discord='Discord', slack='Slack', feishu='飞书', dingtalk='钉钉', wecom='企业微信',
             dnspod='DNSPod', postgres='PostgreSQL', mysql='MySQL', redis='Redis', mongodb='MongoDB', **PLATFORMS)
ALLOWED = dict(token='github gitlab huggingface cloudflare aws telegram slack discord', cloud='aws aliyun tencent volcengine',
               payment='stripe', dns='cloudflare dnspod', bot='telegram discord slack feishu dingtalk wecom',
               webhook='discord slack feishu dingtalk wecom', database='postgres mysql redis mongodb',
               platform=' '.join(PLATFORMS))
# No key material in this dictionary. URLs including webhook tokens, DSNs, PEM and codes use api_key only.
DETAIL = dict(password='site', token='project scopes', note='topic', cloud='region project', bot='app_id workspace',
              payment='merchant_id environment', dns='domain zone_id', database='host port database',
              ssh='host port fingerprint panel node_id', certificate='domain issuer serial', vps='host port', webhook='channel',
              email='smtp_host imap_host', totp='issuer digits period algorithm', recovery='issuer',
              license='product edition seats', other='category', platform='organization', membership='service_name')
DETAIL.update(dict.fromkeys(PROFILES, ''))
EXTRA = {'fields','purpose','used_in','linked_account','membership','allow_cli'}
NUMBERS = {'total','used','remaining','price'}
DATES = {'resets_at','renewal_at'}
FLAGS = {'paid','auto_renew'}
META = NUMBERS | DATES | FLAGS | {'tier','unit','currency','period'}
QUANTITIES = {'total','used','remaining','unit','resets_at'}
BROAD = {'*','admin','admin:org','repo','api','write','full','all','administratoraccess','admin:enterprise'}
NON_AI = re.compile(r'(?i)(?:\b(?:postgres(?:ql)?|mysql|redis[s]?|mongodb(?:\+srv)?|otpauth)://|'
                    r'-----BEGIN |\b(?:sk|rk)_(?:live|test)_|\bxox[bap]-|\b(?:AKIA|LTAI|AKID)[a-z0-9]{12,}|'
                    r'webhook|hooks\.slack\.com/|/api/webhooks/|邮箱授权码|恢复码|两步验证|序列号|'
                    r'(?<!\w)(?:vps|totp|2fa|discord|dnspod|telegram|fofa|censys|shodan|zoomeye|quake|hunter)\b|'
                    r'(?:AWS|ALIBABA_CLOUD|TENCENTCLOUD|VOLCENGINE)_(?:SECRET|ACCESS)|\b\d{6,16}:[\w-]{30,})')


# Context words (e.g. a Discord group name) are not credential formats.
# NON_AI stays conservative for a value already isolated as a secret.
MATERIAL = re.compile(r'(?i)(?:\b(?:postgres(?:ql)?|mysql|rediss?|mongodb(?:\+srv)?|otpauth)://|'
    r'-----BEGIN |\b(?:sk|rk)_(?:live|test)_|\bxox[bap]-|\b(?:AKIA|LTAI|AKID)[a-z0-9]{12,}|'
    r'hooks\.slack\.com/|/api/webhooks/|/bot/v2/hook/|/robot/send\?|/webhook/send\?|'
    r'(?:AWS|ALIBABA_CLOUD|TENCENTCLOUD|VOLCENGINE)_(?:SECRET|ACCESS)|\b\d{6,16}:[\w-]{30,}|'
    r'(?:discord|telegram|slack|dnspod)(?:[ _-]*bot)?[ _-]*(?:token|key|令牌|密钥)\b|'
    r'(?:webhook|discord|telegram|vps|totp|2fa|dnspod|邮箱授权码|恢复码|两步验证|序列号)\s*[:：=])')
NOTE_RISK = re.compile(r'密码|口令|密钥|秘钥|助记词|私钥|私鑰|密碼|助記詞|种子|备份码|恢复码|授权码|验证码|'
    r'password|passwd|pwd|passphrase|secret|privatekey|mnemonic|seed|recovery|backupcode|'
    r'pin|token|apikey|otp|ghp_|github_pat_|glpat-|hf_|sk[-_]|[0-9a-f]{64}', re.I)


def sensitive(row):
    kind, value = row.get('kind'), row.get('secret') or ''
    if row.get('sensitive') is True or kind in (set(TITLES) - {'token','note'}):
        return True
    if kind == 'note':
        # Never depend on vocabulary for free-form intake. Re-evaluate older manual notes too.
        normalized = unicodedata.normalize('NFKC', value)
        compact = re.sub(r'[\s\u200b-\u200f\ufeff]+', '', normalized)
        return row.get('gateway_origin') == 'ai' or bool(NOTE_RISK.search(compact) or NON_AI.search(normalized))
    return kind == 'token' and (row.get('service') in {'aws','other','github','cloudflare','cloudflare_global'} or bool(NON_AI.search(value)))


def text(value):
    if not isinstance(value, str) or len(value) > 180 or not value.isprintable():
        raise ValueError()
    return value.strip()


def metadata(row, body):
    for k in ('purpose','used_in','linked_account'):
        if k in body:
            row[k] = text(body[k])
    if 'fields' in body:
        fields = body['fields']
        if not isinstance(fields, dict) or fields.keys() - set(DETAIL[row['kind']].split()):
            raise ValueError()
        row['fields'] = {k:text(v) for k,v in fields.items()}
        port = row['fields'].get('port')
        if port and not 1 <= int(port) <= 65535:
            raise ValueError()
    if 'membership' not in body:
        return
    values = body['membership']
    if not isinstance(values, dict) or values.keys() - META:
        raise ValueError()
    manual = dict(row.get('manual_member', {}))
    for k,v in values.items():
        if v is None:
            manual.pop(k, None)
            continue
        if k in NUMBERS:
            if type(v) not in (int,float) or not 0 <= v <= 2**53-1 or not math.isfinite(v):
                raise ValueError()
        elif k in FLAGS:
            if type(v) is not bool:
                raise ValueError()
        elif k in DATES:
            if not datetime.fromisoformat(text(v).replace('Z','+00:00')).tzinfo:
                raise ValueError()
        else:
            v = text(v)
            if not v:
                raise ValueError()
        manual[k] = v
    row['manual_member'] = manual


def membership(row):
    manual = dict(row.get('manual_member', {}))
    official = dict(row.get('official_member', {}))
    q = row.get('quota_v5') or {}
    if row['kind'] == 'api_key' and q.get('state') == 'available' and not q.get('stale'):
        # Never promote a relay's self-report, a manual snapshot or a dashboard to official credit.
        from v5_state import official as provider, site, obsolete
        if (row.get('base_url') and provider(site(row)) not in (None, '', 'router') and not obsolete(row)
                and not row.get('balance_token') and not row.get('balance_mode')):
            official.update({k:q[k] for k in QUANTITIES | {'expires_at','checked_at'} if q.get(k) is not None})
    if row.get('expires_at'):
        source = official if row.get('official_expiry') == row['expires_at'] else manual
        source['expires_at'] = row['expires_at']
    # An hourly API rate and a monthly subscription are different budgets; never mix their operands.
    if official.keys() & NUMBERS:
        for k in QUANTITIES:
            manual.pop(k, None)
    out = dict.fromkeys(sorted(META | {'expires_at','checked_at'}))
    out.update(manual); out.update(official)
    out['source'] = 'official' if official else 'manual' if manual else 'unavailable'
    out['sources'] = {k:'official' if k in official else 'manual' for k in manual.keys() | official.keys()}
    return out


def warning(row):
    scopes = (row.get('fields') or {}).get('scopes','')
    if BROAD.intersection(re.split(r'[,，\s]+', scopes.lower()) + row.get('scopes', [])):
        return '权限较大，建议按用途缩小授权范围。'
    return ''
