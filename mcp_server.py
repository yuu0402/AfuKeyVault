"""The vault as an MCP server (stdio), for AI assistants on this Mac.

It can list and tidy entries, read states, balances and test history, ask for a test, and run a command with one
entry in that command's environment only. There is no tool that returns a secret, and whatever a command prints is
masked first. Masking is a guard against accidents, not against a command written to save or send what it was given.

It signs in to the vault's own loopback page with a one-time code, as the desktop icon does, keeps the session in
memory only, and signs out when the assistant closes it.
"""
import atexit
import base64
import http.client
import json
import os
import re
import resource
import signal
import stat
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

import asset_types
import secret_items
import web
import usage_log

PORT = web.PORT
FOLDER = web.APP
YAOSHI = str(Path.home() / ".local" / "bin" / "afu-yaoshi")
TABLE = Path.home() / ".config" / "afu-yaoshi" / "对照表.json"
MASK = "[已遮挡]"
LIMIT = 20000


class Refused(Exception):
    pass


class Vault:
    token = None

    def request(self, method, path, body=None, again=True):
        host = "127.0.0.1:%d" % PORT
        headers = {"Host": host, "User-Agent": "kv-mcp/1"}
        if method == "POST":
            headers.update({"Origin": "http://" + host, "X-KV": "1", "Content-Type": "application/json"})
        if path != "/api/login":
            if not self.token:
                self.login()
            headers["X-KV-Session"] = self.token
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=90)
        try:
            conn.request(method, path, None if body is None else json.dumps(body), headers)
            res = conn.getresponse()
            data = json.loads(res.read() or b"{}")
            if path == "/api/login" and res.status == 200:
                self.token = data["token"]
        except OSError:
            raise Refused("钥匙库服务没开（本机 %d 端口连不上）。" % PORT) from None
        finally:
            conn.close()
        if res.status == 401 and again and path != "/api/login":
            self.token = None
            return self.request(method, path, body, False)
        if res.status != 200:
            raise Refused(data.get("message") or "钥匙库拒绝了（%d）。" % res.status)
        return data

    def login(self):
        self.request("POST", "/api/login", {"code": web.new_code(FOLDER, assistant=True)})

    def close(self):
        if self.token:
            try:
                self.request("POST", "/api/logout", {"x": 1}, False)
            except Refused:
                pass
            self.token = None


vault = Vault()


def table_rows():
    """yaoshi's own table: which entries it serves, under which name and in which variables."""
    try:
        return [row for row in json.loads(TABLE.read_text(encoding="utf-8"))["条目"]
                if isinstance(row["条目"], str) and isinstance(row["名称"], str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def names():
    """Entry id -> the names yaoshi takes for it. One entry may have several, each with variables of its own."""
    out = {}
    for row in table_rows():
        out.setdefault(row["条目"], []).append(row["名称"])
    return out


def ways(entries):
    """id -> ({yaoshi's name: its variables}, the fixed variables). An entry yaoshi serves keeps yaoshi's names
    (OPENAI_API_KEY…); every other kind gets the AFU_ ones, straight from the vault. Runs in the vault, on whole entries."""
    listed, taken = {}, []
    for row in table_rows():
        listed.setdefault(row["条目"], []).append(row)
        taken.append(row["名称"])
    ready, out = os.access(YAOSHI, os.X_OK), {}
    for ident, x in entries.items():
        served, url = {}, x.get("base_url") or x.get("url") or ""
        ordinary = (ready and x["kind"] in ("api_key", "token", "note") and not asset_types.sensitive(x) and
                    len(x.get("key") or x.get("secret") or "") >= 4 and  # shorter, the output filter could not tell it
                    x.get("provider") != "fofa")
        for row in listed.get(ident, ()) if ordinary else ():
            name = row["名称"]
            if (re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,39}", name) and taken.count(name) == 1 and
                    row.get("主机") in (None, "", urllib.parse.urlsplit(url).hostname) and
                    not secret_items.recon(name, x["label"], url, content=(x.get("note"),))):
                served[name] = [row[k] for k in ("账号变量", "变量", "地址变量") if row.get(k)]
        out[ident] = served, list(secret_items.ai_env(x))
    return out


def variables(x, aliases):
    """What to expect, as run_with_secret will do it; by name where the names differ."""
    served, fixed = x.get("ai_yaoshi") or {}, x.get("ai_env")
    if not x.get("ai_allowed") or not served:
        return fixed if x.get("ai_allowed") else None
    return {a: served.get(a, fixed) for a in aliases} if len(aliases) > 1 else next(iter(served.values()))


def overview():
    return vault.request("GET", "/api/overview")


def brief(x, table):
    v = x["view"]
    if asset_types.sensitive(x) and 'ai_allowed' not in x:
        return {'名称':x['label'], '状态':v['word']}
    b, m, aliases = v["balance"] or {}, x.get('membership') or {}, table.get(x["id"]) or []
    plan = {k: w for k, w in m.items() if w is not None and k != 'sources'} if m.get('source') != 'unavailable' else None
    return {k: val for k, val in (
        ("id", x["id"]), ("名称", x["label"]), ("类型", x["kind"]), ("厂商", v["vendor"]), ("状态", v["word"]),
        ("原因", v["why"]), ("旗舰可用", v.get("flagship")), ("只过了小模型", v.get("small")), ("测于", v["at"]), ("余额", b.get("text")), ("余额查于", b.get("at")),
        ('平台', x.get('service') or x.get('provider')), ('用途',x.get('purpose')), ('用在哪',x.get('used_in')),
        ('说明',x.get('description')), ('标签',x.get('tags',[])), ('额度',plan),
        ('到期',x.get('expires_at')), ('AI授权',x.get('ai_allowed')), ('授权来源',x.get('ai_source')),
        ('AI能用',x.get('ai_can_use')), ('变量',variables(x, aliases)),
        ('尾号',x.get('masked_key','')[-4:] if '…' in x.get('masked_key','') else ''),
        ("地址", x.get("base_url")), ("取用名", aliases[0] if len(aliases) == 1 else aliases)) if val not in (None, '', [])}


def find(data, key, table=None):
    if not isinstance(key,str) or not key.strip():
        raise Refused('请指定一个条目。')
    if table is None:
        table = names()
    hits = ([x for x in data["items"] if key == x["id"]] or
            [x for x in data["items"] if key == x["label"] or key in table.get(x["id"], ())])
    if len(hits) != 1:
        raise Refused("找不到条目。" if not hits else "对应多条，请改用 id。")
    return hits[0]


def list_entries(args):
    data, table = overview(), names()
    query = str(args.get("query") or "").lower()
    state = args.get("state")
    rows = []
    for x in data["items"]:
        row = brief(x, table)
        if (state and x["view"]["word"] != state) or (query and query not in json.dumps(row, ensure_ascii=False).lower()):
            continue
        rows.append(row)
    return {"共": len(rows), "条目": rows[:int(args.get("limit") or 100)]}


def entry_report(args):
    data = overview()
    x = find(data, str(args.get("entry") or ""))
    out = brief(x, names())
    if asset_types.sensitive(x):
        return out
    out["实测记录"] = [dict(时间=e["at"], 测了=e["title"], 结果={True: "通过", False: "没通过"}.get(e["ok"], "—"),
                          说明=e["text"]) for e in x["view"]["history"]]
    out["模型"] = (x.get("models") or [])[:40]
    return out


def vault_report(args):
    data = overview()
    s = data["summary"]
    words = dict(s["states"])
    table = names()
    return {"总数": s["total"], "各状态": {words[k]: n for k, n in s["counts"].items()}, "余额合计": s["money"],
            "最近检查": s["latest"],
            "各厂商": [dict(厂商=g["name"], 共=g["total"], 余额=g["money"],
                         **{words[k]: n for k, n in g["counts"].items() if n}) for g in s["vendors"]],
            "需要处理": [brief(x, table) for x in data["items"] if x["view"]["state"] in ("dead", "arrears", "limited")]}


def credential_inventory(args):
    """Count only fixed categories and expiry buckets. No free text, IDs or aliases."""
    from datetime import datetime, timezone, timedelta
    if not isinstance(args, dict) or args.keys() - {'days'}:
        raise Refused('只接受 days。')
    days = args.get('days', 30)
    if type(days) is not int or not 1 <= days <= 365:
        raise Refused('days 应为 1 到 365 的整数。')
    now = datetime.now(timezone.utc)
    groups = {}
    titles = dict(asset_types.TITLES, api_key='模型钥匙', account='模型账号')
    rows = overview()['items']
    for x in rows:
        name = titles.get(x.get('kind'), '其他')
        counts = groups.setdefault(name, dict(总数=0, 已过期=0, 即将到期=0, 期限外=0, 日期未知=0))
        counts['总数'] += 1
        # As on the web, use the earliest valid instant, not a lexical comparison.
        dates = []
        for source in (x, x.get('quota')):
            if not isinstance(source, dict):
                continue
            try:
                due = datetime.fromisoformat(source['expires_at'].replace('Z', '+00:00'))
                if due.tzinfo is not None:
                    dates.append(due.astimezone(timezone.utc))
            except (KeyError, ValueError, AttributeError, TypeError, OverflowError):
                continue
        bucket = '日期未知'
        if dates:
            due = min(dates)
            bucket = '已过期' if due <= now else '即将到期' if due <= now + timedelta(days=days) else '期限外'
        counts[bucket] += 1
    counts = asset_types.quota_counts(rows, now)
    return {'天数': days, '按类型': groups,
            '模型钥匙额度快照': {'共': counts['total'], '有余量': counts['positive'], '读数为零': counts['zero'],
                            '旧或待确认': counts['stale'], '未知': counts['unknown']},
            '口径': '按钥匙统计近24小时已有读数，不按钱包加总；零读数不代表凭据失效。'}


def run_check(args):
    data = overview()
    x = find(data, str(args.get("entry") or ""))
    if asset_types.sensitive(x):
        raise Refused('请在老板网页查看。')
    paid = args.get("paid") is True
    path = "/v2/items/%s/" % x["id"]
    if x["kind"] == "api_key":
        if paid:
            vault.request("POST", "/api/do", {"path": path + "update", "body": {"probe": True, "confirm_paid": True}})
        else:
            vault.request("POST", "/api/do", {"path": path + "check", "body": {"what": ["models", "quota"]}})
    else:
        if (x.get("check") or {}).get("state") in (None, "manual"):
            raise Refused("这一类没法自动测：" + x["view"]["why"])
        vault.request("POST", "/api/do", {"path": path + "update", "body": {"probe": True}})
    after = brief(find(overview(), x["id"]), names())
    if paid and x["kind"] == "api_key":
        after["说明"] = "实测已排队，过几分钟用 entry_report 看结果。"
    return after


def disguises(secret):
    raw = secret.encode()
    quoted = urllib.parse.quote(secret,safe='')
    forms = {secret, quoted, urllib.parse.quote_plus(secret),raw.hex(),raw.hex().upper(), json.dumps(secret)[1:-1],
             json.dumps(secret, ensure_ascii=False)[1:-1],
             re.sub('%[0-9A-F]{2}',lambda m:m[0].lower(),quoted)}
    for encode in (base64.b64encode,base64.urlsafe_b64encode):
        forms.add(encode(raw).decode())
    seed = re.sub(r"[\s-]", "", secret).upper().rstrip("=")
    if re.fullmatch("[A-Z2-7]{16,}", seed):  # a two-step seed is as good decoded as written
        try:
            plain = base64.b32decode(seed + "=" * (-len(seed) % 8))
            forms |= {plain.hex(), base64.b64encode(plain).decode()}
        except ValueError:
            pass
    for offset in range(3):  # base64 of the secret wherever it starts inside a longer string
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            text = encode(b"\0" * offset + raw).decode().rstrip("=")
            forms.add(text[(offset * 4 + 2) // 3:len(text) - 2])
    return [f for f in forms if len(f) >= 4]


def squeeze(text):
    """The text without spaces, line breaks, hyphens and the zero bytes of utf-16, in one case; and where each
    character of it stood."""
    kept = [(c.lower() if len(c.lower()) == 1 else c, i) for i, c in enumerate(text) if not (c.isspace() or c in "\0-")]
    return "".join(c for c, _ in kept), [i for _, i in kept]


def mask(text, values, plain=(), keep=LIMIT):
    """The first keep characters, hiding every stretch of 8 or more characters taken from a secret or a plain disguise
    of it, and short secrets whole, however they are spaced and in either case. plain: values hidden only as they stand.
    It looks some way past the cut, so a secret lying across it is still recognised."""
    text = text[:keep + 4096]
    hidden = bytearray(len(text))
    exact, loose = {}, {}
    for value, close in [(v, False) for v in plain] + [(v, True) for v in values]:
        for secret in {c for c in secret_items.components(value) if c.strip()}:
            for form in {*disguises(secret), secret, "\0".join(secret)}:
                bare = squeeze(form)[0]
                into, form = (loose, bare) if close and len(bare) >= 4 else (exact, form)
                for span, spelt in {(id(into), form): (into, form), (id(exact), secret): (exact, secret)}.values():
                    size = min(8, len(spelt))
                    span.setdefault(size, set()).update(spelt[j:j+size] for j in range(len(spelt)-size+1))
    bare, where = squeeze(text)
    for line, at, spans in ((text, range(len(text)), exact), (bare, where, loose)):
        for size, grams in spans.items():
            for i in range(len(line)-size+1):
                if line[i:i+size] in grams:
                    first, last = at[i], at[i+size-1] + 1
                    hidden[first:last] = b'\1' * (last-first)
    out, i, end = [], 0, min(keep, len(text))
    while i < end:
        if hidden[i]:
            out.append(MASK)
            while i < end and hidden[i]:
                i += 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


client = "未知 AI"  # what the assistant called itself when it connected


def note(ids, result):
    vault.request("POST", "/api/used", {"agent": usage_log.program(client), "ids": ids,
                                        "command": "", "result": result, "recorded": True})


def run_with_secret(args):
    wanted, command = args.get("names"), args.get("command")
    if not (isinstance(wanted, list) and wanted and all(isinstance(n, str) for n in wanted)
            and isinstance(command, list) and command and all(isinstance(c, str) for c in command)):
        note([], "被拒：请求格式不对")
        raise Refused("要给 names（id、名称或取用名）和 command（命令和参数的列表）。")
    data, table, chosen = overview(), names(), []
    for name in wanted:
        try:
            x = find(data, name, table)
        except Refused:
            note([], "被拒：取用名不存在")
            raise
        if x.get("ai_can_use") is not True:
            note([x["id"]], "被拒")
            if x.get("ai_allowed") is not True:
                raise Refused(secret_items.AI_OFF.get(x.get("ai_source"), "这个条目不允许 AI 取用。"))
            raise Refused("这一条现在是%s，没有取用：%s。" % (x["view"]["word"], x["view"]["why"]))
        served = x.get("ai_yaoshi") or {}
        # Each of yaoshi's names has its own variables, so the one asked for counts; an id or a label takes the first.
        alias = name if name in served else None if name in table.get(x["id"], ()) else next(iter(served), None)
        if (x["id"], alias) not in chosen:
            chosen.append((x["id"], alias))
    ids = list(dict.fromkeys(i for i, _ in chosen))
    if len(chosen) > 1 and not all(alias for _, alias in chosen):
        note(ids, "被拒")
        raise Refused("没有取用名的条目一次只能点名一条。")
    timeout = min(600, max(1, int(args.get("timeout_seconds") or 120)))
    # The values, the command and the output filter meet in a private child, never in the MCP session.
    child = [sys.executable, '-I', '-B', '-c', 'import sys; sys.path.insert(0,sys.argv[1]); import mcp_server as m; '
             'getattr(m,sys.argv[2])(sys.argv[4:],int(sys.argv[3]))', str(Path(__file__).resolve().parent)]
    given = b""
    if chosen[0][1]:
        for ident in ids:
            vault.request('POST', '/api/do', {'path': '/v2/items/%s/update' % ident,
                                             'body': {'mcp_use': usage_log.program(client)}})
        # Written down before it runs: if the record cannot be made, nothing runs.
        note(ids, "已执行")
        child = [YAOSHI, "run", *(alias for _, alias in chosen), "--", *child, 'masked_child', str(timeout), *command]
    else:
        # The vault checks this one again, writes it down and hands it to the child in a single step.
        child += ['taking_child', str(timeout), *command]
        given = json.dumps(dict(port=PORT, token=vault.token, id=ids[0], agent=usage_log.program(client))).encode()
    # The child holds the other end for as long as it runs; when this end closes, for any reason, it stops everything.
    done, (far, lifeline) = None, os.pipe()
    try:
        try:
            done = subprocess.Popen(child, stdin=far, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    cwd=args.get("cwd") or str(Path.home()))
        except OSError:
            raise Refused("命令没法运行。") from None
        finally:
            os.close(far)
        try:
            os.write(lifeline, given + b"\n")
            printed = done.communicate(timeout=timeout+10)[0]
        except subprocess.TimeoutExpired:
            raise Refused("命令超过 %d 秒没跑完，已停掉。" % timeout) from None
        except BrokenPipeError:
            raise Refused('取用或输出遮挡失败，未返回命令内容。') from None
    finally:
        os.close(lifeline)
        if done and done.poll() is None:
            try:
                done.wait(5)
            except subprocess.TimeoutExpired:
                done.kill()
    if done.returncode == 124:
        raise Refused("命令超过 %d 秒没跑完，已停掉。" % timeout)
    if done.returncode == 0:
        try:
            result = json.loads(printed)
            if isinstance(result, dict) and set(result) == {'拒绝'}:
                raise Refused(result['拒绝'])
            if isinstance(result, dict) and set(result) == {'退出码', '输出', '错误输出'}:
                return result
        except (ValueError, RecursionError):
            pass
    raise Refused('取用或输出遮挡失败，未返回命令内容。')


def taking_child(command, timeout):
    """Private subprocess only. Fetches the one entry named on its standard input and runs the command with it."""
    global PORT
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    given = json.loads(sys.stdin.buffer.readline())
    PORT, vault.token = given['port'], given['token']
    try:
        values = vault.request('POST', '/api/do', {'path': '/v2/items/%s/update' % given['id'],
                                                  'body': {'mcp_take': given['agent']}}, False)['env']
    except Refused as refusal:
        print(json.dumps({'拒绝': str(refusal)}))
        return
    for name in secret_items.ENV:
        os.environ.pop(name, None)
    os.environ.update(values)
    masked_child(command, timeout)


def masked_child(command, timeout):
    """Private subprocess only. No environment values or unfiltered output on the wire. The command and whatever it
    starts form one group, and none of it outlives this call: not a normal end, a timeout, or the assistant going away."""
    secret = {k: v for k, v in os.environ.items() if k == 'AFU_SECRET' or
              len(v) >= 4 and re.search('_(KEY|TOKEN|SECRET|PASSWORD|NOTE)$', k)}
    plain = {v for k, v in os.environ.items() if len(v) >= 4 and k not in secret}
    try:
        done = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True)
    except (OSError, ValueError):
        print(json.dumps({'拒绝': '这个命令找不到或没法运行。'}))
        return

    def stop(*_):
        try:
            os.killpg(done.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):  # macOS says the latter of a group that has already ended
            pass

    def abandon(*_):
        stop()
        os._exit(1)

    def lifeline():
        while os.read(0, 4096):
            pass
        abandon()  # the other end closed: whoever asked is gone, even if it was killed outright

    signal.signal(signal.SIGTERM, abandon)
    if stat.S_ISFIFO(os.fstat(0).st_mode):
        threading.Thread(target=lifeline, daemon=True).start()
    threading.Thread(target=lambda: (done.wait(), stop()), daemon=True).start()
    try:
        streams = done.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        stop()
        sys.exit(124)
    # Filter before truncation; a failing wrapper must not emit raw diagnostics.
    out, err = (mask(s.decode('utf-8', 'replace'), set(secret.values()), plain)[:LIMIT] for s in streams)
    print(json.dumps({'退出码': done.returncode, '输出': out, '错误输出': err}))


def import_assets(args):
    try:
        if (not isinstance(args, dict) or set(args) - {"text", "save"} or
                not isinstance(args.get("text"), str) or type(args.get("save", False)) is not bool or
                len(json.dumps(args)) > 65536):
            raise ValueError
        return vault.request("POST", "/v5/intake", args)
    except Exception:
        raise Refused("未能整理，请检查格式、大小和本机连接。") from None


def organize_assets(args):
    if args:
        changes = args.get('changes')
        if (set(args)!={'entry','changes'} or not isinstance(changes,dict) or not changes
                or changes.keys()-secret_items.EDITABLE):
            raise Refused('只允许修改整理字段。')
        item = find(overview(),args['entry'])
        path = '/v2/items/%s/update' % item['id']
        vault.request('POST','/api/do',dict(path=path,body={'mcp_edit':changes,'agent':usage_log.program(client)}))
        return {'id':item['id'],'已更新':sorted(changes)}
    try:
        return vault.request("GET", "/v5/organize")
    except Exception:
        raise Refused("无法读取汇总。") from None


def tool(name, text, properties, required, run):
    return dict(name=name, description=text, run=run,
                inputSchema=dict(type="object", properties=properties, required=required))


TEXT, FLAG = {"type": "string"}, {"type": "boolean"}
TOOLS = [
    tool("credential_inventory", "按类型统计凭据、到期情况和模型钥匙额度快照，不取原文、不查外站，不返回名称或地址。默认未来 30 天。",
         {"days": {"type": "integer", "minimum": 1, "maximum": 365}}, [], credential_inventory),
    tool("list_entries", "列出钥匙库里的条目：状态、原因、余额、用处、AI 能不能用、取用时的变量名。不含任何密钥原文。",
         {"query": dict(TEXT, description="按名称、厂商、地址搜"),
          "state": dict(TEXT, description="能用/受限/未通过实测/欠费/失效/未测出/没法测（和网页同一套判定）"),
         "limit": {"type": "integer"}},
         [], list_entries),
    tool("entry_report", "一条的实测报告：测了什么、什么时候、结果、失败原因、历史。",
         {"entry": dict(TEXT, description="id、名称或取用名")}, ["entry"], entry_report),
    tool("vault_report", "整体报告：各状态数量、余额合计、各厂商情况、需要处理的条目。", {}, [], vault_report),
    tool("run_check", "马上测一条。默认只做免费检查；paid=true 会用该厂商的旗舰模型真的发一次很短的请求（花一点额度，受钥匙库次数限制）。",
         {"entry": dict(TEXT, description="id、名称或取用名"), "paid": FLAG}, ["entry"], run_check),
    tool("run_with_secret",
         "仅对获授权的条目运行命令，不支持 SSH 私钥、网盘 Cookie 或哪吒面板凭据：内容只进这个命令的环境变量，返回退出码和遮挡后的输出。"
         "变量名看 list_entries 的“变量”：主凭据是 AFU_SECRET，账号 AFU_USERNAME，网址 AFU_URL，其他字段是 AFU_ 加字段名"
         "（AFU_HOST、AFU_PORT、AFU_DATABASE、AFU_REGION…）；有取用名的 AI 钥匙沿用自己的变量名（如 OPENAI_API_KEY）。"
         "不经过 shell；要用变量或管道就传 [\"/bin/sh\",\"-c\",\"…\"]。不要打印、转写、另存或外传内容。",
         {"names": {"type": "array", "items": TEXT, "minItems": 1,
                    "description": "一个 id、唯一名称或取用名；只有都带“取用名”的 AI 钥匙才能一次写几个"},
          "command": {"type": "array", "items": TEXT}, "cwd": TEXT, "timeout_seconds": {"type": "integer"}},
         ["names", "command"], run_with_secret),
    tool("import_assets", "本机识别杂乱文字中的钥匙、网址、账号密码和备注。默认预览，明确要求保存时传 save=true；不返回原文。结果只看你给的文字：save 后的 added 表示库里现在有这一条，不说是不是原来就有。",
         {"text": TEXT, "save": FLAG}, ["text"], import_assets),
    tool("organize_assets", "不带参数：只读汇总，不执行。带 entry 和 changes：改一条的名称、用处、用在哪、标签、到期、说明；不能改内容、开关，也不能删。",
         {'entry':TEXT,'changes':{'type':'object','minProperties':1,'additionalProperties':False,
            'properties':dict(label=TEXT,purpose=TEXT,used_in=TEXT,note=TEXT,
                              expires_at={'type':['string','null']},tags={'type':'array','items':TEXT})}}, [], organize_assets),
]


def answer(message):
    method, ident = message.get("method"), message.get("id")
    params = message.get("params") or {}
    if ident is None:
        return None
    if method == "initialize":
        global client
        client = str((params.get("clientInfo") or {}).get("name") or client)[:60]
        result = dict(protocolVersion=params.get("protocolVersion") or "2025-06-18", capabilities={"tools": {}},
                      serverInfo={"name": "keyvault", "version": "1"})
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{k: v for k, v in t.items() if k != "run"} for t in TOOLS]}
    elif method == "tools/call":
        chosen = next((t for t in TOOLS if t["name"] == params.get("name")), None)
        if chosen is None:
            return dict(jsonrpc="2.0", id=ident, error=dict(code=-32602, message="没有这个工具"))
        try:
            text, failed = json.dumps(chosen["run"](params.get("arguments") or {}), ensure_ascii=False), False
        except Refused as refusal:
            text, failed = str(refusal), True
        except Exception as error:  # never the message: it could quote what was being handled
            text, failed = "出错了（%s）。" % type(error).__name__, True
        result = dict(content=[dict(type="text", text=text)], isError=failed)
    else:
        return dict(jsonrpc="2.0", id=ident, error=dict(code=-32601, message="method not found"))
    return dict(jsonrpc="2.0", id=ident, result=result)


def main():
    atexit.register(vault.close)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    os.umask(0o077)
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        reply = answer(message) if isinstance(message, dict) else None
        if reply is not None:
            sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
