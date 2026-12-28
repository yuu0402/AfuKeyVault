"""Outbound-only monitor. Optional owner-requested aggregate counts; no control operations."""
from datetime import datetime, timedelta, timezone
import sqlite3
import http.client
import json
import os
import re
import stat
import tempfile
import threading
import time


def config(path, *, options=False):
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid()
            or parent.st_mode & 0o077):
        raise ValueError
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        st = os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid()
                or stat.S_IMODE(st.st_mode) not in (0o400, 0o600) or st.st_size > 2048):
            raise ValueError
        doc = json.loads(f.read(2049))
    if (not isinstance(doc, dict) or type(doc.get('quota_report', False)) is not bool or set(doc)-{'daily_hour', 'quota_report'} != {'token', 'user_id'}
            or ('daily_hour' in doc and (type(doc['daily_hour']) is not int or not 0 <= doc['daily_hour'] <= 23))
            or type(doc['user_id']) is not int or not isinstance(doc['token'], str)
            or not 0 < doc['user_id'] < 2**52
            or not re.fullmatch(r'[1-9]\d{4,15}:[a-zA-Z0-9_-]{30,128}', doc['token'], re.ASCII)):
        raise ValueError
    base = doc['token'], doc['user_id'], doc.get('daily_hour')
    return base+(doc.get('quota_report', False),) if options else base


class Failure(Exception):
    def __init__(self, code, delay=0):
        self.code, self.delay = code, delay


def call(token, method, payload):
    # No redirect following, URL logging, ambient proxies or arbitrary endpoints.
    c = http.client.HTTPSConnection('api.telegram.org', timeout=35)
    try:
        c.request('POST', '/bot'+token+'/'+method, json.dumps(payload).encode(),
                  {'Content-Type': 'application/json'})
        r = c.getresponse()
        raw = r.read(2**20+1)
        if len(raw) > 2**20:
            raise Failure(0)
        doc = json.loads(raw)
        if r.status != 200 or doc.get('ok') is not True:
            wait = (doc.get('parameters') or {}).get('retry_after', 0)
            raise Failure(r.status, wait if type(wait) is int else 0)
        return doc['result']
    finally:
        c.close()


BEIJING = timezone(timedelta(hours=8))
POOLS = {'USD': 'USD', 'CNY:deepseek': 'CNY'}
PHASES = ('actual', 'estimated', 'held')


def local_time():
    return datetime.fromtimestamp(time.time(), BEIJING)


def week(session, today):
    """Seven calendar days of local ledger entries. Never select identities or prompt text."""
    if session is None:
        return None
    dates = [(today-timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    data = {day: {} for day in dates}
    try:
        with session.lock:
            rows = session.book.db.execute(
                'SELECT day,pool,phase,sum(amount) FROM cost WHERE day BETWEEN ? AND ? '
                'GROUP BY day,pool,phase', (dates[0], dates[-1])).fetchall()
        for day, pool, phase, value in rows:
            if (day not in data or pool not in POOLS or phase not in PHASES
                    or type(value) is not int or value < 0):
                return None
            vals = data[day].setdefault(POOLS[pool], dict.fromkeys(PHASES, 0))
            vals[phase] = value
    except (sqlite3.Error, AttributeError):
        return None
    return data


def amount(value):
    return '%d.%06d' % divmod(value, 1000000)


def digest(history, yesterday=False):
    if not history:
        return '网关账本暂不可读，无法统计。'
    days = list(history.items())
    if yesterday:
        days = days[-2:-1]
    lines = [('昨日' if yesterday else '近 7 日（含今天）')+'网关账本 · 北京时间']
    totals = {}
    for day, groups in days:
        entries = []
        for currency, values in groups.items():
            sums = totals.setdefault(currency, dict.fromkeys(PHASES, 0))
            for k in PHASES:
                sums[k] += values[k]
            entries.append(currency+' '+amount(sum(values.values())))
        lines.append(day+'  '+(' · '.join(entries) or '无记录'))
    for currency, values in totals.items():
        lines.append('%s 合计：已计量 %s · 估算 %s · 预占 %s' %
                     (currency, *(amount(values[k]) for k in PHASES)))
    lines.append('每日占用含估算与预占，不是厂商账单。')
    return '\n'.join(lines)


def route_note(stats):
    if stats is None:
        return '没有运行中的对话渠道可供统计。'
    return ('对话渠道：常规 %d · 备用 %d · 冷却 %d\n忙碌 %d · 待验证 %d · 不可用 %d'
            '\n依据本地记录，不代表当前余额或上游连通性。') % tuple(
                int(stats[k]) for k in ('healthy','standby','cooling','busy','untested','blocked'))


class AlertClock:
    """Persist only the time of the most recent alert in the private data directory."""
    def __init__(self, folder):
        self.folder = folder
        self.path = folder/'tg-alert.time'

    def private(self):
        st = self.folder.lstat()
        return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700

    def last(self):
        try:
            if self.private():
                fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                with os.fdopen(fd, 'rb') as f:
                    st = os.fstat(fd)
                    if (stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
                            and stat.S_IMODE(st.st_mode) == 0o600 and st.st_size <= 24):
                        age = time.time() - float(f.read(25))
                        if 0 <= age < 60:
                            return time.monotonic() - age
        except (OSError, ValueError):
            pass
        return -float('inf')

    def save(self):
        try:
            if not self.private():
                return
            with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as f:
                tmp = f.name
                try:
                    # Truncate instead of rounding the clock into the future on rapid restarts.
                    seconds, millis = divmod(int(time.time()*1000), 1000)
                    f.write(('%d.%03d\n' % (seconds, millis)).encode('ascii'))
                    f.flush()
                    os.fsync(f.fileno())
                    os.replace(tmp, self.path)
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
        except OSError:
            pass  # A successful notification must not be resent on a disk error.


def snapshot(session):
    if session is None:
        return ('off',), '聚合网关：未启用', '网关未启用，无法读取今日账本。'
    # Avoid session.request(): that operation can stop an expired session.
    with session.lock:
        live = session.live()
        state = 'ready' if live else 'fault' if session.running.is_set() else 'stopped'
        tools = len(set(session.tools.values())) if live else 0
        now = time.time()
        channels = getattr(session, 'channels', None)
        health = channels.health(session, now) if live and channels is not None else None
        report = session.book.report(now)
        limits = {pool: row['total_limit'] for pool, row in session.limits.items()}
    status = {'ready':'已开启（不代表上游实测通过）', 'fault':'授权或转发进程异常', 'stopped':'已停止'}
    text = '聚合网关：%s\n运行中工具授权 %d · 待结算 %d' % (status[state], tools, int(report['pending']))
    lines = ['今日网关账本（北京时间；不是厂商余额）']
    levels = []
    for pool, unit in POOLS.items():
        if pool not in limits:
            continue
        rows = [x for x in report['today'] if x['pool'] == pool]
        sums = [sum(int(x[k]) for x in rows) for k in ('actual', 'estimated', 'held')]
        used, limit = sum(sums), int(limits[pool])
        level = 100 if used >= limit else 80 if used*5 >= limit*4 else 0
        levels.append(level)
        if level:
            text += '\n%s 预算占用达到 %d%%（含预占和估算）' % (unit, level)
        values = [n / 1e6 for n in sums+[limit]]
        lines.append('%s 已计量 %.6f · 估算 %.6f · 预占 %.6f · 上限 %.6f' % (unit, *values))
    mode = 'off'
    if health is not None:
        mode = 'healthy' if health['healthy'] else 'standby' if health['standby'] else 'unavailable'
        text += '\n'+route_note(health)
    return (state, *levels, mode), text, '\n'.join(lines)


def quota_reader(store):
    """Keep all data inside this callback; the monitor only gets integer buckets."""
    from asset_types import quota_counts

    def projected(row):
        # Match the read-only overview's unit, old snapshot and confirmation checks.
        if row.get('kind') != 'api_key' or 'quota_v5' not in row or 'base_url' not in row:
            return row
        import account_usage
        import v5_state as vs
        from quota.integration import quota_view
        try:
            current = vs.shown(row)
            view = quota_view(current)
            if vs.login_at_home(current):
                view = account_usage.panel(view, account_usage.view(current, current['key']))
            return dict(kind='api_key', quota=vs.metrics(current), quota_view=view)
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError):
            return dict(kind='api_key')  # malformed record: unknown, never substitute a legacy amount

    def read():
        with store.locked() as fd:
            _, state = store.load(fd)
        return quota_counts(projected(row) for row in state['items'].values())
    return read


def quota_report(reader):
    if reader is None:
        return '未开启额度摘要。请在内网页面查看。'
    try:
        result = reader()
        values = [result[k] for k in ('total','positive','zero','stale','unknown')]
        if not all(type(n) is int and 0 <= n <= 100000 for n in values) or sum(values[1:]) != values[0]:
            raise ValueError
        return ('额度快照 · 按模型钥匙计，共 %d 把\n近 24 小时：有余量 %d，读数为零 %d\n'
                '旧或待确认 %d，未知 %d\n只读已有记录，未请求厂商。零读数不代表凭据失效。' % tuple(values))
    except Exception:
        return '暂时无法读取额度快照，未进行在线检测。'


HELP = '/report 额度快照（需启用）\n/health 对话渠道健康\n/status 网关状态\n/today 今日账本\n/yesterday 昨日汇总\n/week 近七日趋势\n只读，不接收钥匙。请在内网页面管理。'


def command(update, user, now):
    msg = update.get('message') or {}
    sender, chat = msg.get('from') or {}, msg.get('chat') or {}
    if (chat.get('type') != 'private' or chat.get('id') != user or sender.get('id') != user
            or sender.get('is_bot') is not False or msg.get('forward_origin')
            or msg.get('via_bot') or not 0 <= now-msg.get('date', 0) <= 90):
        return None
    text = msg.get('text')
    return text if text in ('/start', '/help', '/report', '/status', '/health', '/today', '/yesterday', '/week') else None


class Monitor:
    def __init__(self, token, user, session, stop, daily_hour=None, alert_clock=None, reader=None):
        self.reader = reader
        self.token, self.user, self.session, self.stop = token, user, session, stop
        self.daily_hour = daily_hour
        self.last_tick = local_time()
        self.offset, self.previous = None, None
        self.state = 'starting'
        self.alert_clock = alert_clock
        self.last_reply = -float('inf')
        self.last_alert = alert_clock.last() if alert_clock else -float('inf')

    def send(self, text):
        if not self.stop.is_set():
            call(self.token, 'sendMessage', dict(chat_id=self.user, text=text, protect_content=True))

    def step(self):
        query = dict(timeout=20, limit=1, allowed_updates=['message'])
        if self.offset is not None:
            query['offset'] = self.offset
        updates = call(self.token, 'getUpdates', query)
        if self.stop.is_set():
            return
        reply = None
        for update in updates:
            ident = update['update_id']
            if self.offset is None or ident >= self.offset:
                self.offset = ident+1
                reply = command(update, self.user, time.time()) or reply
        key, status, costs = snapshot(self.session)
        now = time.monotonic()
        changed = self.previous is not None and key != self.previous
        alert = changed and now-self.last_alert >= 60
        clock = local_time()
        # An opt-in transition, not a startup catch-up. A restart in the hour does not resend.
        daily = (self.session is not None and clock.hour == self.daily_hour and
                 self.last_tick < clock.replace(minute=0, second=0, microsecond=0))
        if reply or daily or alert:
            if now-self.last_reply < 1 and self.stop.wait(1-(now-self.last_reply)):
                return
            parts = []
            if daily or reply in ('/week', '/yesterday'):
                history = week(self.session, clock.date())
                if reply == '/week':
                    parts.append(digest(history))
                if daily or reply == '/yesterday':
                    parts.append(digest(history, yesterday=True))
            if reply == '/report':
                parts.append(quota_report(self.reader))
            elif reply == '/health':
                parts.append(status if key[-1] in ('healthy','standby','unavailable') else status+'\n'+route_note(None))
            elif reply and reply not in ('/week', '/yesterday'):
                parts.append({'/today': costs, '/status': status}.get(reply, HELP))
            if alert and reply not in ('/status','/health'):
                parts.append('状态变化\n'+status)
            self.send('\n\n'.join(parts))
            self.last_reply = time.monotonic()
        self.last_tick = max(self.last_tick, clock)
        if alert or self.previous is None:
            self.previous = key
            if alert:
                self.last_alert = self.last_reply
                if self.alert_clock:
                    self.alert_clock.save()
        self.state = 'online'

    def run(self):
        delay = 1
        while not self.stop.is_set():
            try:
                self.step()
                delay = 1
            except Exception as exc:
                code = exc.code if isinstance(exc, Failure) else 0
                self.state = {401:'auth', 403:'blocked', 409:'conflict', 429:'limited'}.get(code, 'retry')
                wait = exc.delay if isinstance(exc, Failure) else 0
                self.stop.wait(max(delay, min(wait, 86400)))
                delay = min(300, delay*2)


def start(api, folder):
    api.telegram = None
    api.telegram_invalid = False
    try:
        token, user, hour, reports = config(folder/'telegram.json', options=True)
        monitor = Monitor(token, user, getattr(api.store, 'gateway_session', None), api.stop, hour,
                          AlertClock(api.store.path.parent), quota_reader(api.store) if reports else None)
        threading.Thread(target=monitor.run, name='tg-status', daemon=True).start()
        api.telegram = monitor
    except FileNotFoundError:
        pass
    except Exception:
        api.telegram_invalid = True


def state(api):
    if getattr(api, 'telegram_invalid', False):
        return 'invalid'
    return getattr(getattr(api, 'telegram', None), 'state', 'off')
