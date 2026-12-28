"""The vault as a web page, for a phone or computer on the owner's own tailnet.

Listens on loopback only; `tailscale serve` puts HTTPS in front of it (never Funnel). A browser signs in with a
one-time code made on the Mac and then holds an ordinary paired-device token in an HttpOnly cookie, so the page
can do exactly what a paired phone can, is revoked the same way, and no script ever sees the token. Secrets are
never part of a list: one is fetched only when the owner taps for it, and nothing is cached.
"""
import base64
from datetime import datetime
import fcntl
import gzip
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import report
import usage_log
from usage_log import usage
from vault import BEARER, HttpError, Rate, provision, require_device
from vault_data import VaultError, strict_json

PORT = 8878
ROOT = Path(__file__).resolve().parent
APP = Path.home() / "Library" / "Application Support" / "local.afukeyvault.web"
CODE_SECONDS = 600
WEB_LABEL = "网页版"
AI_LABEL = "AI 接入"
LOCAL_LABEL = "本机浏览器"
# The assistant's own command-line pairing: not a device anyone can lose, and Codex's sign-in goes through it.
KEPT_LABEL = "Mac 取用命令"
LOCAL_SECONDS = 12 * 3600
TOKEN = r"dv1_[0-9a-f]{32}\.[A-Za-z0-9_-]{43}"
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8"),
         "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
         "/icon-180.png": ("icon-180.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png")}
ACTIONS = re.compile(r"/v2/(items|verify|items/[a-f0-9]{32}/(update|delete|check|test)|alerts/[A-Za-z0-9_%:-]{1,180}/dismiss)")
WORDS = {400: "填写的内容不对，请检查后再试。", 401: "登录失效了，请重新扫码。", 403: "当前设备或登录会话没有此操作的权限，请用有权限的账号重新登录。",
         404: "找不到这条记录。", 409: "现在不能这样操作。", 429: "点得太快了，过一会儿再试。",
         502: "服务暂时连不上。", 503: "钥匙库暂时打不开。", 504: "等待时间太长，请稍后再试。"}
CSP = ("default-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
       "base-uri 'none'; form-action 'self'")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def settings(folder):
    """Where the page is reached from outside this Mac, if anywhere: {"url": "https://name"}."""
    try:
        url = json.loads((Path(folder) / "web.json").read_text())["url"]
        return url.rstrip("/") if isinstance(url, str) and url.startswith("https://") else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def codes(folder, change):
    """Reads and rewrites the one-time codes under a lock; only their digests are kept."""
    path = Path(folder) / "web-login.json"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            data = json.loads(stream.read() or "{}")
        except ValueError:
            data = {}
        now = time.time()
        data = dict(codes=[c for c in data.get("codes", []) if c["until"] > now], fails=data.get("fails", 0))
        result = change(data)
        stream.seek(0)
        stream.truncate()
        stream.write(json.dumps(data))
    return result


def new_code(folder, short=False, by=None, *, assistant=False):
    """by: the device that asked for it, so that revoking the device also voids the code."""
    code = "%08d" % secrets.randbelow(10 ** 8) if short else secrets.token_urlsafe(32)

    def add(data):
        if not data["codes"]:
            data["fails"] = 0
        data["codes"] = data["codes"][-4:] + [dict(sha=digest(code), until=time.time() + CODE_SECONDS, by=by,
                                                owner_page=not assistant)]
    codes(folder, add)
    return code


def void_codes(folder, by=None):
    """Drops the unused codes of one device, or every unused code."""
    def drop(data):
        data["codes"] = [c for c in data["codes"] if by is not None and c.get("by") != by]
    codes(folder, drop)


def spend_code(folder, given):
    """The code's record if it was good (it is used up now), else None."""
    def take(data):
        for held in data["codes"]:
            if hmac.compare_digest(held["sha"], digest(given)):
                data["codes"].remove(held)
                data["fails"] = 0
                return held
        data["fails"] += 1
        if data["fails"] >= 8:  # someone is guessing: nothing outstanding survives it
            data["codes"] = []
        return None
    return codes(folder, take)


def qr(folder, text):
    """A PNG of the address as a data URL, drawn by the Mac's own CoreImage; None if the helper is missing."""
    try:
        png = subprocess.run([str(Path(folder) / "web-qr")], input=text.encode(), capture_output=True,
                             timeout=10, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return "data:image/png;base64," + base64.b64encode(png).decode() if png.startswith(b"\x89PNG") else None


# Only compress fixed, authenticated read views. Never login, reveal, or POST results.
COMPRESSIBLE = {"/api/overview", "/api/usage", "/v5/insights", "/v5/gateway/status",
                "/v5/gateway/candidates", "/v5/gateway/channels"}


def accepts_gzip(headers):
    wildcard = False
    for field in headers.get_all("Accept-Encoding", []):
        for entry in field.lower().split(","):
            coding, sep, option = entry.partition(";")
            coding = coding.strip()
            if coding not in ("gzip", "*"):
                continue
            weight = re.fullmatch(r"q\s*=\s*(0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)", option.strip())
            allowed = not sep or bool(weight and float(weight[1]) > 0)
            if coding == "gzip":
                return allowed
            wildcard = allowed
    return wildcard


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "KeyVault"
    sys_version = ""
    timeout = 20

    def log_message(self, *args):
        pass

    def send(self, status, raw, kind, cookie=None):
        self.close_connection = True
        self.send_response_only(status)
        if (status == 200 and self.command == "GET" and kind.startswith("application/json")
                and self.path.split("?", 1)[0] in COMPRESSIBLE):
            self.send_header("Vary", "Accept-Encoding")
            if len(raw) >= 1024 and accepts_gzip(self.headers):
                packed = gzip.compress(raw, compresslevel=3, mtime=0)
                if len(packed) < len(raw):
                    raw = packed
                    self.send_header("Content-Encoding", "gzip")
        # A cookie on 127.0.0.1 would travel to every other local port; take back any left from before.
        if cookie is None and self.headers and self.local() and "kv=dv1_" in self.headers.get("Cookie", ""):
            cookie = "kv=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
        for name, value in (("Content-Type", kind), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"),
                            ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
                            ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", CSP),
                            ("Connection", "close")):
            self.send_header(name, value)
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)
        self.reply_status = status

    def answer(self, data, status=200, cookie=None):
        self.send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", cookie)

    def send_error(self, code, message=None, explain=None):
        self.request_version = "HTTP/1.1"
        self.answer({"message": WORDS.get(code, "请求格式不正确。")}, code)

    def local(self):
        host = self.headers.get("Host", "")
        # Leave 8878 on the client free for an already running Mac vault.
        if hasattr(self.server, "private_url") and host == "127.0.0.1:18878":
            return True
        return host in ("127.0.0.1:%d" % self.server.server_port, "localhost:%d" % self.server.server_port)

    def guard(self, post):
        """Only our own names (no DNS rebinding), and changes only from our own page (no cross-site requests)."""
        def deny(code, message):
            error = HttpError(403)
            error.code, error.detail = code, message
            raise error
        host = self.headers.get_all("Host")
        url = self.server.private_url if hasattr(self.server, "private_url") else settings(self.server.folder)
        if not host or len(host) != 1 or not (self.local() or url and host[0] == url[len("https://"):]):
            deny("invalid_host", "访问地址与钥匙库配置不符，请从本机入口或已配置的私有网址打开。")
        origin = self.headers.get("Origin")
        if post:
            want = ("http://" if self.local() else "https://") + host[0]
            if origin != want or self.headers.get("X-KV") != "1" or \
                    self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                deny("invalid_origin", "页面来源或请求标记不匹配，请从钥匙库原页面刷新再试。")
        elif origin is not None and origin.split("://", 1)[-1] != host[0]:
            deny("invalid_origin", "页面来源与钥匙库地址不一致，请从原页面打开。")

    def authorization(self):
        """Parse only; the caller must authenticate against the store. This Mac keeps its token per tab and sends it itself; elsewhere it is a cookie."""
        if self.local():
            found = re.fullmatch("(%s)" % TOKEN, self.headers.get("X-KV-Session", ""))
        else:
            found = re.search(r"(?:^|;\s*)kv=(%s)(?:;|$)" % TOKEN, self.headers.get("Cookie", ""))
        if not found:
            raise HttpError(401)
        return "Bearer " + found[1]

    def session(self):
        auth = self.authorization()
        store = self.server.api.store
        with store.locked() as fd:
            state = store.load(fd)[1]
        device = require_device(state, auth, self.path.split("?")[0])
        self.assistant = state["devices"][device]["label"].startswith(AI_LABEL)
        return auth, device

    def cookie(self, value, age):
        return "kv=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d; Secure" % (value, age)

    def body(self):
        length = self.headers.get("Content-Length", "")
        if (self.headers.get("Transfer-Encoding") or not re.fullmatch("[0-9]{1,5}", length)
                or not 0 < int(length) <= 65536
                or not self.headers.get("Content-Type", "").startswith("application/json")):
            raise HttpError(400)
        try:
            data = strict_json(self.rfile.read(int(length)))
            if not isinstance(data, dict):
                raise ValueError
            json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
        except (ValueError, RecursionError):
            raise HttpError(400) from None
        return data

    def handle_one(self):
        try:
            path = self.path.split("?")[0]
            post = self.command == "POST"
            if post and path == '/api/reveal':
                self.reveal_event = usage_log.Event(self.server.api, '网页取用', mcp=self.headers.get('User-Agent', '').startswith('kv-mcp'))
            self.guard(post)
            if self.command == "GET" and path in FILES:
                name, kind = FILES[path]
                return self.send(200, (ROOT / "web" / name).read_bytes(), kind)
            lab = re.fullmatch(r"/v5/model-tests/([a-f0-9]{32})", path)
            if self.command == "GET" and lab:
                import model_lab
                return self.answer(model_lab.handle(self.server.api, self.session()[0], lab[1]))
            if path.startswith("/v5/gateway/") and self.command in ("GET", "POST"):
                import gateway_api
                if self.headers.get("User-Agent", "").lower().startswith("kv-mcp"):
                    raise HttpError(403)
                auth, _ = self.session()
                return self.answer(gateway_api.handle(self.server.api, auth, path[12:],
                                                      self.body() if post else None))
            if self.command == "GET" and path in ("/v5/insights", "/v5/organize"):
                import asset_insights
                auth = self.authorization()
                store = self.server.api.store
                with store.locked() as fd:
                    _, state = store.load(fd)
                    require_device(state, auth, path)
                    asset_insights.authenticated(state, auth)
                project = asset_insights.insights if path == "/v5/insights" else asset_insights.organize
                return self.answer(project(state))
            if self.command == 'GET' and path == '/api/usage':
                self.session()
                return self.answer(self.server.api.journal.history())
            if self.command == "GET" and path == "/api/overview":
                api = self.server.api
                # Older backends need the separate web expiry check during a staged rollback.
                auth = self.authorization() if getattr(api, "overview_checks_expiry", False) else self.session()[0]
                data = api.call("GET", "/v2/overview", auth, {})
                server = data.get("server", {})
                assistant = server.pop("assistant", False)
                if server.pop("unpaired", False):
                    raise HttpError(401)  # a session from before a restart: the assistant signs in again by itself
                data["items"], data["summary"] = report.annotate(data["items"])
                from quota.integration import blank
                for item in data["items"]:
                    item.setdefault("quota_view", blank())
                if assistant or self.headers.get('User-Agent', '').startswith('kv-mcp/'):
                    data['ai_usage'] = []  # run_with_secret needs items, never the journal
                else:
                    data.update(self.server.api.journal.history(100))
                return self.answer(data)
            if not post:
                raise HttpError(404)
            body = self.body()
            if path == "/api/login":
                return self.login(body)
            auth, device = self.session()
            quota_route = re.fullmatch(r"/v5/quota/([a-f0-9]{32})", path)
            if quota_route:
                from quota.integration import handle
                return self.answer(handle(self.server.api, auth, quota_route[1], body))
            if lab:
                import model_lab
                return self.answer(model_lab.handle(self.server.api, auth, lab[1], body))
            if path == "/v5/intake":
                import ai_intake
                if self.assistant:
                    self.server.intakes.spend("AI")
                return self.answer(ai_intake.receive(self.server.api.store, auth, body))
            if path == "/v5/antigravity":
                import secret_items
                api = self.server.api
                if self.assistant or self.headers.get('User-Agent', '').lower().startswith('kv-mcp'):
                    raise HttpError(403)
                if set(body) != {'enabled'} or type(body['enabled']) is not bool:
                    raise HttpError(400)
                with api.store.locked() as fd:
                    _, state = api.store.load(fd)
                    device = require_device(state, auth, path)
                    if not secret_items.owner(api.store, state, device):
                        raise HttpError(403)
                if not api.online or not api.activity.local_clients or not api.activity.host_cli:
                    raise HttpError(404)
                api.activity.poll_agy(body['enabled'])
                return self.answer({'ok':True})
            if path == "/api/used":
                return self.used(device, body)
            if path == "/api/signout-others":
                return self.sign_out_others(device)
            if path == "/api/do":
                target, inner = body.get("path"), body.get("body", {})
                if not isinstance(target, str) or not ACTIONS.fullmatch(target) or not isinstance(inner, dict):
                    raise HttpError(404)
                return self.answer(self.server.api.call("POST", target, auth, inner))
            if path == "/api/reveal":
                ident = body.get("id")
                if not isinstance(ident, str) or not re.fullmatch("[a-f0-9]{32}", ident):
                    raise HttpError(400)
                event = self.reveal_event
                event.method = '网页复制' if body.get('action') == 'copy' else '网页显示' if body.get('action') == 'show' else '网页取用'
                event.tool = body.get('agent')
                return self.answer(self.server.api.call("POST", "/v1/items/%s/reveal" % ident, auth, event))
            if path == "/api/pair":
                return self.pair(device)
            if path == "/api/logout":
                self.forget(device)
                return self.answer({"ok": True}, cookie=None if self.local() else self.cookie("", 0))
            raise HttpError(404)
        except HttpError as error:
            detail = getattr(error, "detail", None)
            response = {"message": detail or WORDS.get(error.status, "没做成，请再试一次。")}
            if error.status == 403:
                response['error'] = getattr(error, 'code', 'forbidden')
            if getattr(error, "gateway_rejected", None):
                response["rejected"] = error.gateway_rejected
            self.answer(response, error.status)
        except VaultError:
            self.answer({"message": WORDS[503]}, 503)
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception as exc:  # never a traceback: it could carry what was typed
            logging.warning("web request failed (%s)", type(exc).__name__)
            self.answer({"message": "钥匙库出错了，请稍后再试。"}, 500)

        finally:
            if getattr(self, 'reveal_event', None):
                self.reveal_event.finish(getattr(self, 'reply_status', 503))

    do_GET = do_POST = do_HEAD = handle_one

    def login(self, body):
        self.server.tries.spend("login")
        code = body.get("code")
        held = spend_code(self.server.folder, code) if isinstance(code, str) and 8 <= len(code) <= 64 else None
        store = self.server.api.store
        with store.locked() as fd:
            vid, state = store.load(fd)
            devices = state["devices"]
            if not held or held.get("by") and held["by"] not in devices:
                error = HttpError(401)
                error.detail = "这个码不对或已经过期。请重新生成登录码。"
                raise error
            agent = self.headers.get("User-Agent", "")
            kind = "iPhone" if "iPhone" in agent else "iPad" if "iPad" in agent else \
                "安卓" if "Android" in agent else "电脑"
            # Sessions on this Mac and the assistant's are counted apart, so neither can push a phone out.
            local = self.local()
            group, keep = (AI_LABEL, 8) if held.get("owner_page") is False or agent.lower().startswith("kv-mcp") else \
                (LOCAL_LABEL, 3) if local else (WEB_LABEL, 20)
            for old in [k for k, v in devices.items() if v.get("until") is not None and v["until"] <= time.time()]:
                del devices[old]
            mine = [k for k, v in devices.items() if v["label"].startswith(group)]
            for old in mine[:max(0, len(mine) - keep + 1)]:
                del devices[old]
            device, token = provision(state, "%s %s %s" % (
                group, "MCP" if group == AI_LABEL else kind, time.strftime("%m-%d %H:%M")))
            if local:
                devices[device]["until"] = time.time() + LOCAL_SECONDS
            store.save(fd, vid, state)
            # Only a committed login can inherit authority. Never infer it from stored labels.
            import gateway_api
            owners = {k:v for k,v in getattr(store, 'gateway_owners', {}).items() if k in devices and k != device}
            parent = held.get("by")
            if (group != AI_LABEL and held.get("owner_page") is True and
                    (not parent or gateway_api.owner_session(devices, parent, owners))):
                owners[device] = (devices[device]["sha256"], parent or "")
            store.gateway_owners = owners
            # Bind the authenticated local assistant, not a self-reported device name or UA.
            paired = {k:v for k,v in getattr(store,'ai_sessions',{}).items() if k in devices}
            if local and held.get('owner_page') is False and not parent and agent.startswith('kv-mcp/'):
                paired[device] = devices[device]['sha256']
            store.ai_sessions = paired
        if local:
            return self.answer({"ok": True, "token": token})
        return self.answer({"ok": True}, cookie=self.cookie(token, 31536000))

    def forget(self, device):
        store = self.server.api.store
        with store.locked() as fd:
            vid, state = store.load(fd)
            if state["devices"].get(device, {}).get("label", "").startswith((WEB_LABEL, AI_LABEL, LOCAL_LABEL)):
                del state["devices"][device]
                store.save(fd, vid, state)
        void_codes(self.server.folder, device)

    def sign_out_others(self, device):
        """Every other signed-in browser, paired phone and unused code, in one go."""
        store = self.server.api.store
        with store.locked() as fd:
            vid, state = store.load(fd)
            gone = [k for k, v in state["devices"].items()
                    if k != device and not v["label"].startswith(KEPT_LABEL)]
            for old in gone:
                del state["devices"][old]
            store.save(fd, vid, state)
        void_codes(self.server.folder)
        return self.answer({"ok": True, "removed": len(gone)})

    def used(self, device, body):
        """An assistant says what it is about to run with a secret; it is written down before it runs."""
        ids, command = body.get("ids"), body.get("command")
        agent, result = body.get("agent"), body.get("result")
        if not (isinstance(ids, list) and len(ids) <= 20 and all(isinstance(i, str) for i in ids)
                and all(isinstance(x, str) for x in (command, agent, result))):
            raise HttpError(400)
        store = self.server.api.store
        with store.locked() as fd:
            state = store.load(fd)[1]
        # Separate, original mandatory pre-run receipt. The reveal itself is always best effort.
        known = state['items'].keys() | state.get('secrets', {}).keys()
        try:
            usage(self.server.folder, dict(at=datetime.now().astimezone().isoformat(),
                  agent=agent, result=result, entries=[dict(id=i) for i in ids if i in known],
                  receipt=result == '已执行' and body.get('recorded') is True))
        except Exception:
            self.server.api.journal.drop()
            raise HttpError(503) from None
        return self.answer({"ok": True})

    def pair_qr(self, link):
        if not hasattr(self.server, "private_url"):
            return qr(self.server.folder, link)
        import segno
        return segno.make_qr(link).png_data_uri(scale=5)

    def pair(self, device):
        self.server.tries.spend(device)
        url = self.server.private_url if hasattr(self.server, "private_url") else settings(self.server.folder)
        if not url:
            error = HttpError(409)
            error.detail = "手机访问还没开通，请先配置私有 HTTPS 入口。"
            raise error
        link = url + "/#code=" + new_code(self.server.folder, by=device)
        typed = new_code(self.server.folder, short=True, by=device)
        return self.answer({"url": url, "code": typed, "qr": self.pair_qr(link), "minutes": CODE_SECONDS // 60})


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, api, folder=APP, port=PORT):
        self.api, self.folder = api, Path(folder)
        api.journal.folder = self.folder
        self.tries = Rate(10, 20)
        self.intakes = Rate(10, 10)  # every assistant together
        super().__init__(("127.0.0.1", port), Handler)
        try:
            api.journal.start()
        except RuntimeError:
            pass  # best effort; retry on the next event

    def server_close(self):
        super().server_close()
        self.api.journal.close()


def start(api, folder=APP, port=PORT):
    """Beside the vault's own listeners. A page that cannot start must not take the vault down with it."""
    try:
        server = Server(api, folder, port)
    except OSError:
        logging.warning("web page port is taken")
        return None
    threading.Thread(target=server.serve_forever, name="web", daemon=True).start()
    return server
