"""Read numeric activity only. Never infer wallet, health, or ownership from usage."""
import json
import os
import re
import sqlite3
import ark_usage
import usage_sources as sources
import stat
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class Unavailable(Exception):
    pass


def count(n):
    if type(n) is not int or not 0 <= n < 2**53:
        raise ValueError('counter')
    return n


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec='seconds')


def result(source, period, at, **values):
    return dict(source=source, period=period, at=stamp(at),
                **{k: count(v) for k, v in values.items()})


def snapshot(doc, at):
    # Only whitelist counters. A CLI JSON reply may also contain private text.
    stats = doc.get('stats', doc)
    models = stats.get('metrics', stats).get('models')
    if models is not None:
        if not models:
            raise Unavailable('这次会话没有模型统计')
        return result('Gemini CLI', '上次会话', at,
                      requests=sum(count(m['api']['totalRequests']) for m in models.values()),
                      tokens=sum(count(m['tokens']['total']) for m in models.values()))
    if 'usageMetadata' in doc:
        return result('Gemini API', '单次响应', at, tokens=doc['usageMetadata']['totalTokenCount'])
    if 'prompt_eval_count' in doc and 'eval_count' in doc:
        return result('本机推理回执', '单次响应', at, input=doc['prompt_eval_count'], output=doc['eval_count'])
    if 'usage' in doc:
        u = doc['usage']
        if 'total_tokens' in u:
            total = u['total_tokens']
        elif 'totalTokens' in u:
            total = u['totalTokens']
        elif 'tokens' in u and isinstance(u['tokens'], dict):
            total = count(u['tokens']['input_tokens']) + count(u['tokens']['output_tokens'])
        elif 'input_tokens' in u:
            total = count(u['input_tokens']) + count(u['output_tokens'])
            total += sum(count(u.get(k, 0)) for k in ('cache_read_input_tokens', 'cache_creation_input_tokens'))
        else:
            total = count(u['prompt_tokens']) + count(u['completion_tokens'])
        return result('API 回执', '单次响应', at, tokens=total)
    if doc.get('source') == 'snapshot':
        period = {'session':'上次会话','day':'当日快照','month':'当月快照','window':'额度窗口'}[doc['period']]
        values = {k:doc[k] for k in ('tokens','requests','remaining_requests') if k in doc}
        if values:
            return result('本机统计', period, at, **values)
    raise ValueError('unrecognized')


def cc_usage(doc, now, database=None):
    # Explicit (client, provider ID) binding. Not an account total; no settings or message columns.
    db = database or Path.home()/'.cc-switch/cc-switch.db'
    if db.is_symlink() or not db.is_file() or db.stat().st_uid != os.getuid():
        raise Unavailable('本机没有可读取的 CC Switch 统计库')
    app, provider = doc['app'], doc['provider_id']
    if not all(type(s) is str and 0 < len(s) <= 128 for s in (app, provider)):
        raise ValueError('binding')
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=1)) as con:
        con.execute('PRAGMA trusted_schema=OFF')
        con.execute('PRAGMA query_only=ON')
        end = time.monotonic()+2
        con.set_progress_handler(lambda: int(time.monotonic()>end), 5000)
        row = con.execute('''SELECT count(*), sum(input_tokens), sum(output_tokens),
          sum(CASE WHEN typeof(input_tokens)!='integer' OR typeof(output_tokens)!='integer'
              OR input_tokens<0 OR output_tokens<0 THEN 1 ELSE 0 END)
          FROM proxy_request_logs WHERE app_type=? AND provider_id=? AND status_code BETWEEN 200 AND 299
          AND data_source='proxy' AND created_at>? AND created_at<=?''',
                          (app, provider, int(now)-86400, int(now))).fetchone()
    if not row[0]:
        raise Unavailable('这条线路近 24 小时没有成功请求记录，请核对绑定和代理记录')
    if row[3]:
        raise ValueError('incomplete counters')
    return result('CC Switch 线路', '近 24 小时成功', now, requests=row[0], input=row[1], output=row[2])


def client_activity(now, database=None):
    """Local clients only. Session rows and proxied rows must never be added together."""
    db = database or Path.home()/'.cc-switch/cc-switch.db'
    if db.is_symlink() or not db.is_file() or db.stat().st_uid != os.getuid():
        return []
    clients = {'session_log':'Claude', 'codex_session':'Codex', 'dsh_session':'DSH',
               'opencode_session':'OpenCode', 'grok_session':'Grok', 'gemini_session':'Gemini'}
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=1)) as con:
        con.execute('PRAGMA trusted_schema=OFF')
        con.execute('PRAGMA query_only=ON')
        end = time.monotonic()+2
        con.set_progress_handler(lambda: int(time.monotonic()>end),5000)
        rows = con.execute("""SELECT data_source, count(*), sum(input_tokens), sum(output_tokens),
           sum(CASE WHEN typeof(input_tokens)!='integer' OR typeof(output_tokens)!='integer'
               OR input_tokens<0 OR output_tokens<0 THEN 1 ELSE 0 END)
           FROM proxy_request_logs WHERE created_at>? AND created_at<=?
           AND status_code BETWEEN 200 AND 299 AND data_source IN (?,?,?,?,?,?)
           GROUP BY data_source ORDER BY 2 DESC""", (int(now)-86400,int(now),*clients)).fetchall()
    out = []
    for src,n,i,o,bad in rows:
        if src in clients and not bad:
            out.append(result(clients[src], '近 24 小时', now, requests=n, input=i, output=o))
    return out


def google_session():
    try:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession
        creds, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/monitoring.read'])
        return AuthorizedSession(creds)
    except ImportError:
        raise Unavailable('查询 Google 监控需要安装 google-auth 和 requests') from None
    except Exception:
        raise Unavailable('Google 监控未授权，请检查应用默认凭据（ADC）') from None


def monitoring(doc, now, session=google_session):
    project, uid = doc['project'], doc['uid']
    if not re.fullmatch('[a-z][a-z0-9-]{4,28}[a-z0-9]',project) or not re.fullmatch(
            '[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',uid):
        raise ValueError('binding')
    url = f'https://monitoring.googleapis.com/v3/projects/{project}/timeSeries'
    labels = dict(project_id=project,service='generativelanguage.googleapis.com',credential_id='apikey:'+uid)
    metric = 'serviceruntime.googleapis.com/api/request_count'
    filters = [f'metric.type="{metric}"','resource.type="consumed_api"']
    filters.extend(f'resource.labels.{k}="{v}"' for k,v in labels.items())
    params = {'filter':' AND '.join(filters),'interval.startTime':stamp(now-86400),
              'interval.endTime':stamp(now),'pageSize':2000,'view':'FULL'}
    total = points = 0
    with session() as client:
        for _ in range(12):
            try:
                reply = client.get(url, params=params.copy(), timeout=8, allow_redirects=False)
            except Exception:
                raise Unavailable('连接 Google 监控失败，请检查网络和 ADC 授权') from None
            if reply.status_code != 200:
                raise Unavailable({401:'Google 监控授权无效，请更新 ADC',
                    403:'Google 监控拒绝读取，请检查项目权限和 Monitoring API',
                    429:'Google 监控限流，稍后自动重试',400:'请核对 Google 项目和 API Key UID'}.get(
                    reply.status_code, 'Google 监控暂时不可用'))
            data = reply.json()
            if data.get('executionErrors') or data.get('unreachable') or data.get('error'):
                raise Unavailable('Google 监控只返回部分结果，不显示合计')
            for ts in data.get('timeSeries',[]):
                r = ts['resource']
                if (ts['metricKind']!='DELTA' or ts['metric']['type']!=metric or r['type']!='consumed_api'
                        or any(r['labels'].get(k)!=v for k,v in labels.items())):
                    raise ValueError('series')
                for p in ts['points']:
                    n = p['value']['int64Value']
                    if not re.fullmatch('[0-9]{1,16}', n):
                        raise ValueError('data')
                    total += count(int(n)); points += 1
            if not data.get('nextPageToken'):
                if not points:
                    raise Unavailable('Google 暂无匹配数据，请核对项目和 UID，监控可能有延迟')
                return result('Google Cloud Monitoring', '近 24 小时', now, requests=total)
            params['pageToken'] = data['nextPageToken']
    raise Unavailable('Google 监控分页未读完，不显示合计')


def read_one(path, now, target=None, vendor=None, mode=None):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),'rb') as f:
        s = os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode & 0o022 or s.st_nlink!=1:
            raise Unavailable('请检查用量文件的属主和写入权限')
        b = f.read(262145)
        if len(b)>262144 or s.st_mtime > now+60:
            raise ValueError('size or clock')
    doc = json.loads(b)
    if mode is not None:
        if s.st_mode & 0o077:
            raise Unavailable('请将用量绑定文件权限设为 0600')
        if doc.get('mode')!=mode or doc.get('source') not in ('cloud-cli','usage-export','quota-snapshot'):
            raise Unavailable('用量文件名和查询方式不一致')
        if doc['source']=='usage-export':
            return sources.exported(doc,vendor,now)
        return sources.read(doc,vendor,now,s.st_mtime)
    if doc.get('source') in ('ark', 'ark-snapshot'):
        if target is None:
            raise Unavailable('请绑定火山方舟官方地址或火山云条目')
        if s.st_mode & 0o077:
            raise Unavailable('请将方舟用量文件权限设为 0600')
        return ark_usage.read(doc, target, now)
    if target == 'cloud':
        raise Unavailable('火山云条目仅支持方舟用量来源')
    if doc.get('source')=='google':
        return monitoring(doc, now)
    if doc.get('source')=='cc-switch':
        return cc_usage(doc,now)
    return snapshot(doc, s.st_mtime)


def sample(x):
    for r in reversed(x.get('runs') or []):
        if not isinstance(r,dict) or r.get('ok') is not True or not r.get('at'):
            continue
        try:
            return dict(source='钥匙库实测',period='最近一次有统计的测试',at=r['at'],
                        input=count(r.get('input_tokens')),output=count(r.get('output_tokens')))
        except ValueError:
            continue


class Meter:
    """One background worker per service. A missing binding causes no network or database access."""
    def __init__(self, root=None, *, local_clients=False):
        self.local_clients = local_clients
        self.clients = []
        self.root = root or Path(os.getenv('AFU_USAGE_DIR') or Path.home()/'Library/Application Support/local.afukeyvault.web/usage')
        self.lock = threading.Lock()
        self.values = {}
        self.reports = {}
        self.next = 0
        self.busy = False

    def tick(self, rows):
        with self.lock:
            if self.busy or self.next > time.monotonic():
                return
            self.busy = True
            self.next = time.monotonic()+300
        try:
            ids = {k:(ark_usage.scope(r), sources.vendor(r)) for k,r in rows.items()
                   if (r.get('kind') in ('api_key','account','token','other','password','membership')
                       or r.get('kind') == 'cloud')
                   and r.get('watch') is not False and not r.get('paused') and re.fullmatch('[a-f0-9]{32}',k)}
            # Do not capture any row, even temporarily, in a background closure.
            threading.Thread(target=self.collect,args=(ids,),name='activity-meter',daemon=True).start()
        except Exception:
            with self.lock:
                self.busy = False

    def client_view(self):
        with self.lock:
            return [dict(c) for c in self.clients]

    def collect(self, ids):
        fresh, reports = {}, {}
        deadline = time.monotonic() + 90
        try:
            if self.local_clients:
                try:
                    clients = client_activity(time.time())
                except (sqlite3.Error, OSError, ValueError, OverflowError):
                    clients = []
                with self.lock:
                    self.clients = clients
            if not self.root.exists():
                return
            mode = self.root.lstat()
            if not stat.S_ISDIR(mode.st_mode) or mode.st_uid!=os.getuid() or mode.st_mode & 0o077:
                raise PermissionError()
            for ident in sorted(ids):
                try:
                    spec = ids.get(ident) if isinstance(ids,dict) else None
                    target, vendor = spec if isinstance(spec,tuple) else (spec,None)
                    if vendor in sources.MODEL and vendor not in ('unknown','FOFA'):
                        modes = sources.EXTERNAL.get(vendor,()) + ('package',)
                        if vendor=='qianfan':
                            modes += ('bce-cash',)
                        for mode in modes:
                            path = self.root/(ident+'.'+mode+'.json')
                            if not os.path.lexists(path):
                                continue
                            try:
                                if time.monotonic() > deadline:
                                    raise Unavailable('本轮用量读取超时')
                                part = read_one(path,time.time(),target,vendor,mode)
                            except (Unavailable,sources.Unavailable) as e:
                                part = dict(reason=str(e))
                            except Exception:
                                part = dict(reason='返回格式或文件权限不匹配，未计为零')
                            reports.setdefault(ident,[]).append(dict(part,mode=mode,vendor=vendor))
                    value = read_one(self.root/(ident+'.json'), time.time(),target)
                except FileNotFoundError:
                    continue
                except PermissionError:
                    value = dict(reason='用量文件不可读，请检查本机读取权限')
                except (Unavailable, ark_usage.Unavailable) as e:
                    value = dict(reason=str(e))
                except sqlite3.Error:
                    value = dict(reason='无法读取 CC Switch 用量，请检查数据库版本或稍后再试')
                except Exception:
                    value = dict(reason='用量来源格式不匹配，请核对绑定和统计字段')
                fresh[ident] = value
        except OSError:
            fresh = {k:dict(reason='用量目录不可读，请检查属主及权限（0700）') for k in ids}
        finally:
            with self.lock:
                self.values = fresh
                self.reports = reports
                self.busy = False

    def present(self, items, rows, owner):
        with self.lock:
            values, reports = self.values, self.reports
        for x in items:
            if x.get('directory_entry'):
                continue
            if not owner:
                if x.get('kind') == 'platform' and x.get('check'):
                    x['check'] = dict(x['check'], owner_required=True)
                elif not x.get('account_usage'):
                    x['usage_owner_required'] = True
                continue
            row = rows.get(x['id'], {})
            if x.get('account_usage'):
                x['usage_capability'] = dict(mode='账号窗口',detail='当前登录身份')
                continue
            cap = sources.capability(row or x)
            x['usage_capability'] = cap
            if row.get('watch') is False or row.get('paused'):
                x['usage_paused'] = True
            else:
                parts = [p for p in reports.get(x['id'],()) if p['vendor']==cap.get('vendor')]
                if parts:
                    x['usage_reports'] = parts
                rate = row.get('response_rates') or {}
                if row.get('service') in ('gitlab','cloudflare','huggingface') and (row.get('rate') or {}).get('windows'):
                    x['response_rates'] = row['rate']
                if rate.get('windows') and rate.get('vendor')==cap.get('vendor'):
                    x['response_rates'] = rate
            value = (None if x.get('usage_paused') else values.get(x['id'])) or sample(x)
            if value and 'ark' in value:
                # A URL edit must not carry cached usage to an unrelated service.
                try:
                    ark_usage.select(value['ark'], ark_usage.scope(rows.get(x['id'], {})))
                except (ValueError, ark_usage.Unavailable):
                    continue
            if value:
                x['activity_usage'] = value.copy()
