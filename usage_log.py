"""Private reveal metadata. Only the writer thread touches the daily files on a reveal."""
from collections import defaultdict, deque
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import queue
import re
import stat
import tempfile
import threading
import time

from vault_data import PublicFields

LIMIT = 4 * 1024 * 1024
AGE = 90
BURST = 10
ROUTE = re.compile(r'/(v1/items|v2/sources)/([0-9a-f]{32})/reveal')
REASONS = {400: '请求格式不对', 401: '登录失效或未配对', 403: '请求来源不符', 404: '找不到条目',
           409: '条目不允许读取', 429: '取用太频繁', 503: '钥匙库暂时打不开'}
DENIALS = {'被拒：测绘类', '被拒：取用名不存在', '被拒：请求格式不对', '被拒'}
CLIENTS = {'codex', 'claude-code', 'claude', 'opencode', 'grok', 'gemini', 'cursor', 'vscode',
           'chatgpt', 'cline', 'windsurf', 'claude-desktop', 'openclaw'}
_GATE = threading.Lock()  # Only the original /api/used pre-execution receipt, never reveal.


SUSPICIOUS = re.compile(r'sk-|gh[pousr]_|dv1_|AKIA|AIza|xox.-|[a-z0-9_+=~./-]{20,}', re.I)


def public_name(privacy, value, default):
    return default if SUSPICIOUS.search(value) else privacy.clean(value, default)[:100]


def program(value):
    if not isinstance(value, str) or len(value) > 32:
        return '未知 AI'
    name = value.lower().strip()
    name = {'claude code': 'claude-code', 'visual studio code': 'vscode', 'codex cli': 'codex',
            'gemini cli': 'gemini', 'grok cli': 'grok'}.get(name, name)
    return name if name in CLIENTS else '未知 AI'


def private(path, append=False):
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT if append else os.O_RDONLY
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise OSError('unsafe log')
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        return os.fdopen(fd, 'ab' if append else 'rb', buffering=0)
    except BaseException:
        os.close(fd)
        raise


def encoded(row):
    return (json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode()


def append(path, line):
    with private(path, True) as f:
        if f.write(line) != len(line):
            raise OSError('short append')


def stamp(at):
    if not isinstance(at, str) or len(at) > 35:
        raise ValueError
    dt = datetime.fromisoformat(re.sub(r'([+-]\d\d)(\d\d)$', r'\1:\2', at))
    if not dt.tzinfo:
        raise ValueError
    return dt


def legacy(row):
    # Rebuild, never redact in place: old labels, arguments and client metadata are untrusted.
    at = stamp(row['at']).isoformat()
    result = row.get('result')
    if not isinstance(result, str) or result not in DENIALS | {'已执行', '未知结果'}:
        result = '被拒' if isinstance(result, str) and result.startswith('被拒') else '未知结果'
    entries = [dict(id=e['id'], label='旧条目', tail='') for e in row['entries'][:20]
               if isinstance(e, dict) and isinstance(e.get('id'), str) and re.fullmatch('[a-f0-9]{32}', e['id'])]
    return dict(at=at, agent=program(row.get('agent')), command='', result=result, entries=entries,
                method='MCP（旧记录）', receipt=row.get('receipt') is True)


def usage(folder, add=None):
    """Original MCP execution gate. Rebuild old rows on migration/expiry, not on reveal."""
    path = Path(folder) / 'ai-usage.jsonl'
    with _GATE:
        if add is not None:
            # The pre-run receipt stays synchronous but does not scan the history on every call.
            new = legacy(add)
            line = encoded(new)
            try:
                size = path.lstat().st_size
            except FileNotFoundError:
                size = 0
            if size + len(line) <= LIMIT:
                append(path, line)
                return [new]
        raw, size = b'', 0
        try:
            with private(path) as f:
                size = os.fstat(f.fileno()).st_size
                f.seek(max(0, size - LIMIT))
                raw = f.read(LIMIT)
        except FileNotFoundError:
            pass
        rows = []
        cutoff = time.time() - AGE * 86400
        for line in raw.splitlines():
            try:
                row = legacy(json.loads(line))
                if stamp(row['at']).timestamp() >= cutoff:
                    rows.append(row)
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, OSError):
                continue
        rows = rows[-(499 if add else 500):]
        clean = b''.join(map(encoded, rows))
        if size > LIMIT or clean != raw:
            tmp = tempfile.NamedTemporaryFile(dir=folder, prefix='.usage-', delete=False)
            try:
                with tmp:
                    tmp.write(clean)
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        if add is not None:
            append(path, encoded(new))
            rows.append(new)
        return rows


class Journal:
    def __init__(self, folder, capacity=1024):
        self.folder = folder
        self.io_lock = threading.RLock()
        self.queue = queue.Queue(capacity)
        self.lock = threading.Lock()
        self.worker = None
        self.missed = 0
        self.day = None
        self.sizes = {}
        self.maintenance_failed = False

    def drop(self):
        with self.lock:
            self.missed += 1

    def start(self):
        with self.lock:
            if not self.worker or not self.worker.is_alive():
                self.worker = threading.Thread(target=self.write, name='usage-log', daemon=True)
                self.worker.start()

    def offer(self, row):
        try:
            if not self.worker or not self.worker.is_alive():
                self.start()
            self.queue.put_nowait(row)
        except Exception:
            self.drop()

    def files(self):
        return sorted(p for p in self.folder.glob('ai-usage-*.jsonl')
                      if re.fullmatch(r'ai-usage-\d{4}-\d\d-\d\d.jsonl', p.name))

    def rotate(self, day):
        cutoff = (datetime.fromisoformat(day) - timedelta(days=AGE - 1)).date().isoformat()
        sizes = {}
        for path in self.files():
            with private(path) as f:
                size = os.fstat(f.fileno()).st_size
            if path.name[9:19] < cutoff:
                path.unlink()
            else:
                sizes[path] = size
        self.day, self.sizes = day, sizes
        self.trim(0)

    def trim(self, need):
        if need > LIMIT:
            raise OSError('oversize')
        while sum(self.sizes.values()) + need > LIMIT:
            oldest = min(self.sizes)
            oldest.unlink(missing_ok=True)
            del self.sizes[oldest]

    def save(self, row):
        # Gateway grants require a synchronous receipt; serialize with the background writer.
        with self.io_lock:
            self._save(row)

    def _save(self, row):
        day = row['at'][:10]
        if self.day != day:
            self.rotate(day)
        path = self.folder / ('ai-usage-' + day + '.jsonl')
        line = encoded(row)
        self.trim(len(line))
        append(path, line)
        self.sizes[path] = self.sizes.get(path, 0) + len(line)

    def write(self):
        deadline = 0
        while True:
            if time.monotonic() >= deadline:
                deadline = time.monotonic() + 3600
                try:
                    usage(self.folder)
                    with self.io_lock:
                        self.rotate(time.strftime('%Y-%m-%d'))
                    self.maintenance_failed = False
                except Exception:
                    self.maintenance_failed = True
            try:
                row = self.queue.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                continue
            try:
                if row is None:
                    return
                self.save(row)
            except Exception:
                self.day = None
                self.drop()
            finally:
                self.queue.task_done()

    def close(self):
        if self.worker and self.worker.is_alive():
            try:
                self.queue.put_nowait(None)
            except queue.Full:
                return
            self.worker.join(timeout=2)

    def history(self, limit=None):
        failed = self.maintenance_failed
        rows = []
        try:
            rows = [r for r in usage(self.folder) if not r['receipt']]
        except Exception:
            failed = True
        try:
            cutoff = time.time() - AGE * 86400
            for path in self.files():
                try:
                    with private(path) as f:
                        raw = f.read(LIMIT)
                except FileNotFoundError:  # concurrent rotation
                    continue
                for line in raw.splitlines():
                    try:
                        r = json.loads(line)
                        if stamp(r['at']).timestamp() >= cutoff and r.get('version') == 3:
                            rows.append(r)
                    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, OSError):
                        failed = True
            alerts(rows)
        except Exception:
            failed = True
        warning = '有 %d 次没记上' % self.missed if self.missed else ''
        if failed:
            warning += ('。' if warning else '') + '部分历史记录没能读取。'
        return dict(ai_usage=rows[::-1][:limit], usage_warning=warning)


def alerts(rows):
    rows.sort(key=lambda r: stamp(r['at']).timestamp())
    known, devices, recent = set(), set(), defaultdict(deque)
    for r in rows:
        flags = r['alerts'] = []
        if r['result'] != '已执行':
            continue
        agent, device = r['agent'], r.get('device_id')
        if agent not in known:
            known.add(agent)
            flags.append('新工具')
        if device and device not in devices:
            devices.add(device)
            flags.append('新设备')
        hits, now = recent[agent], stamp(r['at']).timestamp()
        hits.append(now)
        while hits[0] < now - 60:
            hits.popleft()
        if len(hits) >= BURST:
            flags.append('1 分钟内取用频繁')


class Event:
    """Snapshot only public metadata while the server already has the item open."""
    def __init__(self, api, method='手机或客户端', mcp=False):
        self.journal, self.method, self.mcp = api.journal, method, mcp
        self.tool = None
        self.row = dict(agent='未认证', device='', device_id='', entries=[])

    def bind(self, state, device, ident, source=False):
        try:
            other = state.get('secrets', {})
            privacy = PublicFields(state['items'].values(), ({'key': x.get('secret')} for x in other.values()))
            name = public_name(privacy, state['devices'][device]['label'], '已隐藏设备')
            agent = re.sub(r' \d\d-\d\d \d\d:\d\d$', '', name)
            if name.startswith('Mac 取用命令'):
                self.method = agent = 'yaoshi'
            elif self.mcp or name.startswith('AI 接入'):
                self.method, agent = 'MCP', program(self.tool)
            self.row.update(agent=agent, device=name, device_id=device)
            item = state.get('sources', {}).get(ident) if source else state['items'].get(ident) or other.get(ident)
            if privacy.safe(ident):
                value = (item.get('key') or item.get('secret') or '') if item else ''
                tail = value[-4:] if item and item.get('kind') in ('api_key', 'token') and len(value) >= 16 else ''
                label = (item.get('label') or item.get('name') or '未命名') if item else '找不到条目'
                self.row['entries'] = [dict(id=ident, label=public_name(privacy, label, '已隐藏名称'), tail=privacy.clean(tail))]
        except Exception:
            self.row = None

    def finish(self, status):
        if self.row is None:
            self.journal.drop()
            return
        reason = '' if status == 200 else REASONS.get(status, '读取失败')
        self.journal.offer(dict(self.row, version=3, at=datetime.now().astimezone().isoformat(),
                                method=self.method, command='', status=status, reason=reason,
                                result='被拒：' + reason if reason else '已执行'))
