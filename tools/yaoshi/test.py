"""假密钥 + 假服务跑 yaoshi 测试版。不碰真钥匙库、不碰钥匙串、不出本机。

运行：/usr/bin/python3 -I -B test.py
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest

SOURCE = Path(__file__).resolve().parent / "yaoshi.swift"
TOKEN = "dv1_" + "a" * 32 + "." + "T" * 43
# 全是假值
KEYS = {
    "1": "sk-fake-AAAA1111bbbb2222cccc",
    "2": "fake+/=~:._-SPECIAL0123456789",
    "3": "sk-fake-DEAD000000000000dead",
    "4": "sk-fake-OWE0000000000000owed",
    "5": "sk-ant-api-fake-5555555555555555",
    "6": "sk-fake-second-6666666666666666",
    "7": "fake quote'\" $HOME `id` ; & | 7777",  # 真库不收这种，验证原样传递、不经 shell
    "8": "sk-fake-outside-888888888888888",
    "b": "fake-aws-secret-bbbbbbbbbbbbbbbbbbbb",
    "c": "fake-github-token-cccccccccccccccc",
    "d": "fake login password 中文 dddd",
}


def ident(n):
    return n * 32


def item(n, **extra):
    row = dict(id=ident(n), kind="api_key", provider="openai", label="假钥匙" + n, note="备注" + n,
               base_url="https://api%s.example.com/v1" % n, api_base="https://api%s.example.com/v1" % n,
               testable=True, alive={"ok": True}, quota={"state": "unsupported"}, health={"state": "ok"})
    row.update(extra)
    return row


ITEMS = [
    item("1"), item("2"), item("3", alive={"ok": False, "cause": "key_invalid"}),
    item("4", auto_probe={"ok": False, "cause": "arrears"}),
    item("5", provider="anthropic", base_url="https://api5.example.com", api_base="https://api5.example.com/v1"),
    item("6"), item("7"), item("8", note="手滑贴进备注 sk-fake-outside-888888888888888"),
    dict(id=ident("9"), kind="account", provider="codex", label="账号密码条目", testable=False),
    dict(id=ident("b"), kind="token", provider="aws", label="假AWS", base_url="", username="AKIAFAKEFAKEFAKE",
         check={"state": "ok", "reason": "能用"}),
    dict(id=ident("c"), kind="token", provider="github", label="假GitHub", base_url="",
         check={"state": "bad", "reason": "对方不认这个令牌（失效、过期或填错）"}),
    dict(id=ident("d"), kind="password", provider="other", label="假网站", base_url="https://site.example",
         username="me", check={"state": "manual", "reason": ""}),
]

TABLE = [
    ("one", "one", "1", "ONE_API_KEY", "ONE_BASE_URL"),
    ("special", "special", "2", "SPECIAL_API_KEY", None),
    ("dead", "dead", "3", "DEAD_API_KEY", None),
    ("owed", "owed", "4", "OWED_API_KEY", None),
    ("claude", "claude", "5", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"),
    ("pair-a", "pair", "6", "PAIR_API_KEY", None),
    ("pair-b", "pair", "1", "PAIR_API_KEY", None),
    ("shell", "shell", "7", "SHELL_API_KEY", None),
    ("aws", "aws", "b", "AWS_SECRET_ACCESS_KEY", None),
    ("gh", "gh", "c", "GITHUB_TOKEN", None),
    ("site", "site", "d", "SITE_PASSWORD", None),
]


class Fake(BaseHTTPRequestHandler):
    log = []
    status = 200

    def log_message(self, *args):
        pass

    def reply(self, status, data):
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_one(self):
        Fake.log.append((self.command, self.path))
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self.reply(401, {})
        if Fake.status != 200:
            return self.reply(Fake.status, {})
        if self.command == "GET" and self.path == "/v2/overview":
            return self.reply(200, {"items": ITEMS})
        match = re.fullmatch(r"/v1/items/([a-f0-9]{32})/reveal", self.path)
        if self.command == "POST" and match:
            row = next(r for r in ITEMS if r["id"] == match[1])
            return self.reply(200, {"api_key": KEYS[match[1][0]], "base_url": row["base_url"]})
        return self.reply(404, {})

    def __getattr__(self, name):
        if name.startswith("do_"):
            return self.handle_one
        raise AttributeError(name)


class Yaoshi(unittest.TestCase):
    outputs = []

    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="yaoshi-test-"))
        cls.binary = cls.dir / "yaoshi-test"
        subprocess.run(("/usr/bin/swiftc", "-D", "YAOSHI_TEST", "-suppress-warnings",
                        "-module-cache-path", str(cls.dir / "modules"), str(SOURCE), "-o", str(cls.binary)),
                       check=True)
        cls.table = cls.dir / "table.json"
        rows = []
        for name, group, n, var, url in TABLE:
            row = {"名称": name, "平台": group, "条目": ident(n), "变量": var,
                   "主机": "api%s.example.com" % n if n.isdigit() else "site.example" if n == "d" else ""}
            if name == "aws":
                row["账号变量"] = "AWS_ACCESS_KEY_ID"
            if url:
                row["地址变量"] = url
            rows.append(row)
        cls.table.write_text(json.dumps({"条目": rows}, ensure_ascii=False))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.dir)

    def setUp(self):
        Fake.log, Fake.status = [], 200

    def call(self, *args, port=None, extra=None, token=TOKEN, record=True):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.dir), "YAOSHI_TEST_TOKEN": token,
               "YAOSHI_TEST_PORT": str(port or self.server.server_port), "YAOSHI_TEST_TABLE": str(self.table)}
        env.update(extra or {})
        done = subprocess.run((str(self.binary), *args), env=env, capture_output=True, text=True, timeout=30)
        if record:
            self.outputs.append(done.stdout + done.stderr)
        return done

    def reveals(self):
        return [p for m, p in Fake.log if m == "POST"]

    def test_inject_and_only_the_child(self):
        check = ('import os,sys; sys.exit(0 if os.environ["ONE_API_KEY"]==%r and '
                 'os.environ["ONE_BASE_URL"]=="https://api1.example.com/v1" and '
                 '"SPECIAL_API_KEY" not in os.environ else 1)') % KEYS["1"]
        done = self.call("run", "one", "--", "/usr/bin/python3", "-I", "-c", check)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout + done.stderr, "")
        self.assertNotIn("ONE_API_KEY", os.environ)

    def test_tokens_and_logins(self):
        check = ('import os,sys; sys.exit(0 if os.environ["AWS_SECRET_ACCESS_KEY"]==%r and '
                 'os.environ["AWS_ACCESS_KEY_ID"]=="AKIAFAKEFAKEFAKE" and os.environ["SITE_PASSWORD"]==%r else 1)'
                 ) % (KEYS["b"], KEYS["d"])
        done = self.call("run", "aws", "site", "--", "/usr/bin/python3", "-I", "-X", "utf8", "-c", check)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        refused = self.call("run", "gh", "--", "/bin/echo", "ran")
        self.assertEqual((refused.returncode, refused.stdout), (125, ""))
        self.assertIn("已经失效", refused.stderr)
        listed = self.call("list").stdout
        self.assertIn("aws\t能用", listed)
        self.assertIn("site\t没法测", listed)

    def test_the_vaults_own_judgement_is_shown_and_obeyed(self):
        saved = [dict(x) for x in ITEMS]
        ITEMS[0]["verdict"] = {"word": "能用", "why": "旗舰实测通过（官方不给查余额）", "flagship": "claude-opus-5-6"}
        ITEMS[1]["verdict"] = {"word": "未通过实测", "why": "站点报有额度，但还没实测过，不算能用", "flagship": ""}
        ITEMS[5]["verdict"] = {"word": "欠费", "why": "账户欠费", "flagship": ""}  # the old rules would have said 能用
        try:
            listed = self.call("list").stdout
            self.assertIn("one\t能用（✓旗舰可用 claude-opus-5-6；旗舰实测通过", listed)
            self.assertIn("special\t未通过实测（", listed)
            self.assertIn("pair-a\t欠费（账户欠费）", listed)
            warned = self.call("run", "special", "--", "/usr/bin/true")
            self.assertEqual(warned.returncode, 0)
            self.assertIn("当前是未通过实测", warned.stderr)
            refused = self.call("run", "pair-a", "--", "/bin/echo", "ran")
            self.assertEqual((refused.returncode, refused.stdout), (125, ""))
            self.assertIn("欠费了", refused.stderr)
        finally:
            ITEMS[:] = saved

    def test_two_at_once_and_special_characters(self):
        check = ('import os,sys; sys.exit(0 if os.environ["SPECIAL_API_KEY"]==%r and '
                 'os.environ["SHELL_API_KEY"]==%r and sys.argv[1:]==["a b", "$HOME;\'"] else 1)') % (KEYS["2"], KEYS["7"])
        done = self.call("run", "special", "shell", "--", "/usr/bin/python3", "-I", "-c", check, "a b", "$HOME;'")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_key_not_in_arguments(self):
        done = self.call("run", "one", "--", "/bin/sh", "-c", "/bin/ps -ww -o command= -p $$; /bin/ps -ww -o command= -p $PPID")
        self.assertEqual(done.returncode, 0)
        self.assertNotIn(KEYS["1"], done.stdout)

    def test_anthropic_base_and_conflicting_token_removed(self):
        check = ('import os,sys; sys.exit(0 if os.environ["ANTHROPIC_BASE_URL"]=="https://api5.example.com" and '
                 '"ANTHROPIC_AUTH_TOKEN" not in os.environ else 1)')
        done = self.call("run", "claude", "--", "/usr/bin/python3", "-I", "-c", check,
                         extra={"ANTHROPIC_AUTH_TOKEN": "fake-old", "ANTHROPIC_BASE_URL": "https://other.example.com"})
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_exit_codes(self):
        for code in (0, 1, 7, 42, 255):
            self.assertEqual(self.call("run", "one", "--", "/bin/sh", "-c", "exit %d" % code).returncode, code)
        self.assertEqual(self.call("run", "one", "--", "/bin/sh", "-c", "kill -TERM $$").returncode, -15)
        self.assertEqual(self.call("run", "one", "--", "no-such-command-xyz").returncode, 127)
        self.assertEqual(self.call("run", "one", "--", "/etc/hosts").returncode, 126)

    def test_unknown_name_and_raw_id_refused(self):
        for name in ("nothing", ident("8"), "账号密码条目"):
            done = self.call("run", name, "--", "/bin/echo", "ran")
            self.assertEqual((done.returncode, done.stdout), (125, ""))
            self.assertIn("对照表里没有", done.stderr)
        self.assertEqual(Fake.log, [])

    def test_conflicts(self):
        done = self.call("run", "pair", "--", "/bin/echo", "ran")
        self.assertIn("有 2 把", done.stderr)
        self.assertIn("pair-a、pair-b", done.stderr)
        done2 = self.call("run", "pair-a", "pair-b", "--", "/bin/echo", "ran")
        self.assertIn("同一个环境变量", done2.stderr)
        self.assertEqual((done.returncode, done2.returncode, done.stdout + done2.stdout, Fake.log), (125, 125, "", []))

    def test_dead_and_arrears_refused_without_reveal(self):
        for name, word in (("dead", "已经失效"), ("owed", "欠费了")):
            done = self.call("run", "one", name, "--", "/bin/echo", "ran")
            self.assertEqual((done.returncode, done.stdout), (125, ""))
            self.assertIn(word, done.stderr)
        self.assertEqual(self.reveals(), [])

    def test_address_changed(self):
        old = ITEMS[0]["base_url"]
        ITEMS[0]["base_url"] = "https://moved.example.net/v1"
        try:
            done = self.call("run", "one", "--", "/bin/echo", "ran")
        finally:
            ITEMS[0]["base_url"] = old
        self.assertIn("地址变了", done.stderr)
        self.assertEqual(self.reveals(), [])

    def test_service_down(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        for args in (("list",), ("run", "one", "--", "/bin/echo", "ran")):
            done = self.call(*args, port=free)
            self.assertEqual((done.returncode, done.stdout), (125, ""))
            self.assertIn("服务没开", done.stderr)

    def test_server_errors_are_chinese(self):
        for status, word in ((429, "限速"), (503, "打不开"), (409, "不允许"), (500, "500")):
            Fake.status = status
            self.assertIn(word, self.call("list").stderr)
        Fake.status = 200
        self.assertIn("不认本命令", self.call("list", token="dv1_" + "b" * 32 + "." + "U" * 43).stderr)

    def test_list(self):
        done = self.call("list")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("one\t能用", done.stdout)
        self.assertIn("dead\t失效", done.stdout)
        self.assertIn("owed\t欠费", done.stdout)
        self.assertIn("另有 1 把", done.stdout)
        self.assertNotIn("账号密码条目", done.stdout)
        self.assertEqual(Fake.log, [("GET", "/v2/overview")])

    def test_only_list_and_reveal_requests(self):
        self.call("list")
        self.call("run", "one", "special", "claude", "--", "/usr/bin/true")
        for bad in (("add",), ("delete", "one"), ("run", "one"), ("_store-token",), ("forget",)):
            self.assertEqual(self.call(*bad).returncode, 125)
        allowed = re.compile(r"/v1/items/[a-f0-9]{32}/reveal")
        for method, path in Fake.log:
            self.assertTrue((method, path) == ("GET", "/v2/overview") or method == "POST" and allowed.fullmatch(path),
                            (method, path))
        text = SOURCE.read_text()
        self.assertEqual(re.findall(r'request\("(\w+)", "([^"]+)"', text),
                         [("GET", "/v2/overview"), ("POST", r"/v1/items/\(entry.item)/reveal")])
        for word in ("/update", "/delete", "/activate", "/check", "/settings", "/backup", "/v2/items"):
            self.assertNotIn(word, text)

    def test_zz_no_secret_anywhere(self):
        # 放在最后：扫前面所有输出、请求记录和测试目录里的文件。
        self.call("list")
        self.call("run", "one", "special", "--", "/usr/bin/true")
        seen = "".join(self.outputs) + repr(Fake.log)
        for path in self.dir.rglob("*"):
            if path.is_file():
                seen += path.read_bytes().decode("utf-8", "ignore")
        for secret in (*KEYS.values(), TOKEN):
            self.assertNotIn(secret, seen)


if __name__ == "__main__":
    unittest.main(verbosity=2)
