"""Read only Ark CLI usage. Never receive a vault credential, prompt or call inference."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from urllib.parse import urlsplit

PRODUCTS = ('coding-plan', 'agent-plan', 'coding-plan-team', 'agent-plan-team')
LABELS = ('session', '5h', 'daily', 'weekly', 'monthly')
LIMIT = 262144


class Unavailable(Exception):
    """Only constant, safe messages cross the web boundary."""


def scope(row):
    if row.get('kind') == 'cloud' and row.get('service') == 'volcengine':
        return 'cloud'
    if row.get('kind') != 'api_key':
        return None
    from v5_state import DOMESTIC
    try:
        url = urlsplit(row.get('base_url') or '')
    except ValueError:
        return None
    if url.scheme != 'https' or url.netloc not in DOMESTIC['ark'] or url.query or url.fragment:
        return None
    path = url.path.rstrip('/')
    if path in ('/api/coding', '/api/coding/v3'):
        return 'coding-plan'
    if path in ('/api/plan', '/api/plan/v3'):
        return 'agent-plan'
    return 'model' if path in ('', '/api/v3') else None


def select(doc, target):
    product, model = doc.get('product'), doc.get('model')
    if ('product' in doc) == ('model' in doc):
        raise ValueError
    if product in PRODUCTS:
        if target != 'cloud' and target != product.removesuffix('-team'):
            raise Unavailable('套餐与条目地址不符，请核对 Coding / Agent Plan。')
        return 'product', product
    if isinstance(model, str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,99}', model):
        if target not in ('cloud', 'model'):
            raise Unavailable('请将模型资源包绑定到普通方舟地址或火山云条目。')
        return 'model', model
    raise ValueError


def numeric(value, *, signed=False):
    if type(value) not in (int, float) or not (-(2**53) < value < 2**53) or (value < 0 and not signed):
        raise ValueError
    return value


def instant(value):
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError
    return t.astimezone(timezone.utc).isoformat(timespec='seconds')


def window(p):
    if p.get('label') not in LABELS or p.get('error'):
        raise ValueError
    w = {'label': p['label']}
    if p.get('percent') is not None:
        w['percent'] = numeric(p['percent'])
        if w['percent'] > 100:
            raise ValueError
    if p.get('used') is not None and p.get('total') is not None and numeric(p['total']) > 0:
        w.update(used=numeric(p['used']), total=p['total'])
    if len(w) == 1:
        raise ValueError
    if p.get('reset_at'):
        w['reset_at'] = instant(p['reset_at'])
    return w


def pack(p):
    b = {'remaining': numeric(p['remaining'], signed=True)}
    for field in ('total', 'consumed', 'reclaimed'):
        if p.get(field) is not None:
            b[field] = numeric(p[field])
    if p.get('sync_time'):
        b['sync_time'] = instant(p['sync_time'])
    return b


def project(doc, field, name):
    """Idempotent whitelist for BOTH CLI output and file imports."""
    if doc.get('error'):
        raise Unavailable('方舟查询失败，请核对登录和只读权限。')
    matches = [x for x in doc['items'] if x.get(field) == name]
    if len(matches) != 1:
        raise Unavailable('未找到唯一匹配的套餐或模型，请核对账号和绑定。')
    x, out = matches[0], {field: name}
    if x.get('error'):
        raise Unavailable('无法读取该项，请核对套餐权限或团队席位。')
    if field == 'product':
        if x.get('subscribed') is False:
            raise Unavailable('当前身份未订阅此套餐。')
        if x.get('tier') in ('small', 'medium', 'large', 'max', 'lite', 'pro'):
            out['tier'] = x['tier']
        periods = x.get('periods') or []
        if not periods:
            raise Unavailable('未返回套餐窗口，请核对订阅或席位。')
        out['periods'] = [window(p) for p in periods]
        if len(set(w['label'] for w in out['periods'])) != len(periods):
            raise ValueError
    else:
        if x.get('free_usage'):
            out['free_usage'] = pack(x['free_usage'])
        packs = x.get('resource_packs') or []
        if len(packs) > 100:
            raise ValueError
        out['resource_packs'] = [dict(pack(p), type=p['type'] if p.get('type') in
                                  ('FreeInference', 'DataPermission') else 'Other') for p in packs]
        if 'free_usage' not in out and not packs:
            raise Unavailable('此模型没有可读的免费额度或资源包。')
    return out


def query(profile, field, name):
    if not isinstance(profile, str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}', profile):
        raise Unavailable('请在绑定中明确填写 Ark CLI 配置名。')
    args = (['plan', '--product', name] if field == 'product'
            else ['balance', '--type', 'free-quota', '--model', name])
    env = {k: os.environ[k] for k in ('HOME', 'PATH', 'LANG', 'TMPDIR') if k in os.environ}
    try:
        proc = subprocess.run(['arkcli', '--profile', profile, '--format', 'json', 'usage', *args],
                              env=dict(env, ARKCLI_NO_TUI='1'), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
    except FileNotFoundError:
        raise Unavailable('服务未找到 arkcli，可改用宿主机同步。') from None
    except subprocess.TimeoutExpired:
        raise Unavailable('方舟查询超时，请检查网络。') from None
    except OSError:
        raise Unavailable('无法启动 Ark CLI，请检查安装和执行权限。') from None
    if proc.returncode:
        raise Unavailable('Ark CLI 查询失败，请检查登录、只读权限或网络。')
    if len(proc.stdout) > LIMIT:
        raise ValueError
    doc = json.loads(proc.stdout)
    viewer = doc.get('viewer') or {}
    if viewer.get('profile', profile) != profile or viewer.get('tenant', 'volc') != 'volc':
        raise Unavailable('Ark CLI 返回的身份与绑定不匹配。')
    return project(doc, field, name)


def read(doc, target, now):
    field, name = select(doc, target)
    if doc['source'] == 'ark':
        if set(doc) != {'source', 'profile', field}:
            raise Unavailable('绑定只允许配置名和套餐或模型，不要放密钥。')
        item = query(doc['profile'], field, name)
        at = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec='seconds')
    elif doc['source'] == 'ark-snapshot':
        at = instant(doc['at'])
        if datetime.fromisoformat(at).timestamp() > now + 60:
            raise ValueError
        item = project(doc, field, name)
    else:
        raise ValueError
    return dict(source='火山方舟', period='模型资源包' if field == 'model' else '套餐窗口',
                at=at, ark=item)


def receive(root, ident, data):
    if not re.fullmatch('[0-9a-f]{32}', ident) or len(data) > LIMIT:
        raise ValueError
    doc = json.loads(data)
    if doc.get('source') != 'ark-snapshot':
        raise ValueError
    field, name = select(doc, 'cloud')
    clean = read(doc, 'cloud', datetime.now(timezone.utc).timestamp())
    body = dict(source='ark-snapshot', at=clean['at'], items=[clean['ark']], **{field: name})
    if doc != body:
        raise ValueError
    root.mkdir(mode=0o700, exist_ok=True)
    s = root.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise PermissionError
    path = root / (ident + '.json')
    if os.path.lexists(path):
        s = path.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.getuid() or s.st_size > LIMIT:
            raise PermissionError
        old = json.loads(path.read_bytes())
        if old.get('source') != 'ark-snapshot' or old.get(field) != name or instant(old['at']) > body['at']:
            raise PermissionError
    with tempfile.NamedTemporaryFile(dir=root, delete=False, mode='w') as f:
        tmp = Path(f.name)
        json.dump(body, f, allow_nan=False)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile')
    opts = parser.add_mutually_exclusive_group(required=True)
    opts.add_argument('--product', choices=PRODUCTS)
    opts.add_argument('--model')
    opts.add_argument('--receive', metavar='ITEM_ID', help='Docker: import sanitized snapshot on stdin')
    a = parser.parse_args()
    if a.receive is not None:
        receive(Path('/state/data/usage'), a.receive, sys.stdin.buffer.read(LIMIT+1))
        return
    field, name = select({'product': a.product} if a.product else {'model': a.model}, 'cloud')
    item = query(a.profile, field, name)
    print(json.dumps(dict(source='ark-snapshot', at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                          items=[item], **{field: name}), allow_nan=False))


if __name__ == '__main__':
    try:
        main()
    except Unavailable as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit('方舟快照未写入：请核对格式、目录权限、已有绑定与时间。')
