#!/usr/bin/env python3
"""Linux service for a separate vault. No Keychain access, public listener or implicit migration."""
import argparse
import contextlib
import http.client
import os
from pathlib import Path
import re
import resource
import signal
import sys
import threading

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import web
from production import Detached, ROOT
from v5_api import OnlineService
from v5_checks import HTTPS
from vault_data import MAGIC, Store, VaultError
from vault_upstream import DIRECT_HTTPS


class FileCodec:
    def __init__(self, path):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            Store._private(os.fstat(fd), 0o600, True)
            key = stream.read(33)
        if len(key) != 32:
            raise VaultError("主密钥长度无效")
        self.aead = AESGCM(key)

    def __call__(self, action, vault_id, data):
        aad = MAGIC + vault_id
        if action in ("init", "seal"):
            nonce = os.urandom(12)
            return nonce + self.aead.encrypt(nonce, data, aad)
        if action == "open" and len(data) >= 28:
            try:
                return self.aead.decrypt(data[:12], data[12:], aad)
            except InvalidTag:
                pass
        raise VaultError("无法验证密文，请核对主密钥和数据备份")


def locations():
    return (Path(os.getenv("AFU_DATA", Path.home()/".local/share/afukeyvault")),
            Path(os.getenv("AFU_KEYS", Path.home()/".config/afukeyvault")))


def open_store(data, keys, bootstrap=False):
    for path in (data, keys):
        if not path.is_absolute() or path.is_symlink():
            raise VaultError("必须使用独立绝对路径")
        if bootstrap:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        Store._private(path.lstat(), 0o700, False)
    a, b = data.resolve(), keys.resolve()
    if a == b or a in b.parents or b in a.parents or data.samefile(keys):
        raise VaultError("主密钥和数据目录必须分离")
    master = keys/"master.key"
    fresh = bootstrap and not any(data.iterdir()) and not any(keys.iterdir())
    if fresh:
        fd = os.open(master, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(AESGCM.generate_key(bit_length=256))
            f.flush()
            os.fsync(fd)
        directory = os.open(keys, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    store = Store(data/"vault", FileCodec(master))
    if fresh:
        store.init()
        # Initialize once, never silently clear spending history if the ledger disappears.
        gateway().Book(data/"gateway.db", create=True).close()
    with store.locked() as fd:
        store.load(fd)
    Store._private((data/"gateway.db").lstat(), 0o600, True)
    return store


def gateway():
    path = str(ROOT/"gateway_live")
    if path not in sys.path:
        sys.path.insert(0, path)
    import forward
    return forward


class NoSources:
    def hosts(self):
        return []

    def accepts(self, *args):
        return False


def service(store):
    def direct():
        return DIRECT_HTTPS
    api = OnlineService(store, None, HTTPS(direct), Detached(), NoSources())
    api.proxy = direct
    api.activity.local_clients = False
    api.activity.root = store.path.parent/"usage"
    api.balance_scheduler = True
    return api


def private_url(value):
    if not value:
        return None
    if len(value) > 253 or not re.fullmatch(
            r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2,}ts\.net", value):
        raise VaultError("仅接受本机的 Tailscale HTTPS 地址")
    return value


def toggle(name):
    value = os.getenv(name, "0")
    if value not in ("0", "1"):
        raise VaultError("开关只接受 0 或 1")
    return value == "1"


@contextlib.contextmanager
def running(store, port=web.PORT, url=None, gateway_port=None, refresh_prices=True):
    api = service(store)
    with contextlib.ExitStack() as stack:
        server = stack.enter_context(web.Server(api, store.path.parent, port))
        server.private_url = private_url(url)
        if gateway_port is not None:
            mod = gateway()
            rt = mod.start(api, store.path.parent, port=gateway_port,
                           embedded=True, refresh_prices=refresh_prices)
            stack.callback(rt.close)
        stack.callback(api.stop.set)
        api.start()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join, 5)
        stack.callback(server.shutdown)
        yield server


def health():
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", web.PORT, timeout=3)) as c:
        c.request("GET", "/api/overview")
        r = c.getresponse()
        return 0 if r.status == 401 and r.getheader("Cache-Control") == "no-store" else 1


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["bootstrap", "serve", "health", "login", "mcp", "check"])
    action = parser.parse_args().action
    if os.geteuid() == 0 or any(k in os.environ for k in ("SSLKEYLOGFILE", "SSL_CERT_FILE", "SSL_CERT_DIR")):
        raise VaultError("请使用非 root 用户并移除 TLS 覆盖")
    if action == "health":
        return health()
    data, keys = locations()
    if action == "mcp":
        import mcp_server as mcp
        Store._private(data.lstat(), 0o700, False)
        mcp.FOLDER = data
        mcp.table_rows = lambda: []  # never read host-specific command mappings
        mcp.TOOLS = [t for t in mcp.TOOLS if t["name"] in {"vault_report", "list_entries", "entry_report", "credential_inventory"}]
        return mcp.main()
    store = open_store(data, keys, action == "bootstrap")
    if action == "login":
        if not sys.stdout.isatty() or health():
            raise VaultError("请在服务运行时通过交互终端生成一次性登录码")
        print("一次性登录码（10 分钟有效）：", web.new_code(data, short=True))
    elif action == "serve":
        stopped = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stopped.set())
        with running(store, url=os.getenv("AFU_TAIL_URL"),
                     gateway_port=18876 if toggle("AFU_GATEWAY") else None) as srv:
            import tg_status
            tg_status.start(srv.api, keys)
            print("AfuKeyVault ready: 127.0.0.1:8878", flush=True)
            stopped.wait()
    else:
        print("AfuKeyVault: encrypted store verified")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        print("启动或操作失败（%s）。请核对目录权限、配对备份及端口；未重建现有库。"
              % type(exc).__name__, file=sys.stderr)
        sys.exit(1)
