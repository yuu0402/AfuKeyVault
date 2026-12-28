"""CI-only: fresh disposable runner. Never use a personal deployment."""
import http.client
import json
import os
import subprocess as sp
import time

if os.getenv("GITHUB_ACTIONS") != "true" or not os.getenv("COMPOSE_PROJECT_NAME", "").startswith("afu_ci_"):
    raise SystemExit("Requires the isolated Linux workflow")


def compose(*args, **kwargs):
    return sp.run(["docker", "compose", *args], capture_output=True, check=True, text=True, **kwargs).stdout


def execute(*args, **kwargs):
    return compose("exec", "-T", "vault", "python", "-B", *args, **kwargs)


def check():
    for path, expected in (("/", 200), ("/api/overview", 401)):
        c = http.client.HTTPConnection("127.0.0.1", 8878, timeout=5)
        try:
            c.request("GET", path)
            r = c.getresponse()
            assert r.status == expected and r.getheader("Cache-Control") == "no-store"
            r.read()
        finally:
            c.close()
    execute("linux_vault.py", "check")
    execute("-c", """
import os,linux_vault
data,keys=linux_vault.locations()
assert os.getuid()==10001 and os.statvfs(keys).f_flag & os.ST_RDONLY
assert not os.statvfs(data).f_flag & os.ST_RDONLY
assert (keys/'master.key').stat().st_mode & 0o777 == 0o600
assert (data/'vault/vault.bin').stat().st_mode & 0o777 == 0o600
""")
    folder = execute("-c", "import tempfile;print(tempfile.mkdtemp())").strip()
    snap = folder+"/backup.afu"
    sha = execute("vault_recovery.py", "snapshot", snap).strip()
    assert len(sha) == 64
    assert "authenticated" in execute("vault_recovery.py", "verify", snap, sha)
    assert "isolated restore" in execute("vault_recovery.py", "restore", snap, sha, folder+"/isolated")
    print("PASS: authenticated snapshot, isolated restore")
    out = execute("linux_vault.py", "mcp", input="".join(json.dumps(req)+"\n" for req in [
        dict(jsonrpc="2.0", id=1, method="tools/list"),
        dict(jsonrpc="2.0", id=2, method="tools/call", params={"name":"list_entries","arguments":{}}),
        dict(jsonrpc="2.0", id=3, method="tools/call", params={"name":"credential_inventory","arguments":{"days":7}})]))
    listing, entries, inventory = map(json.loads, out.splitlines())
    assert {x["name"] for x in listing["result"]["tools"]} == {"list_entries","entry_report","vault_report","credential_inventory"}
    assert entries["result"]["isError"] is False
    assert inventory["result"]["isError"] is False
    assert json.loads(inventory["result"]["content"][0]["text"])["天数"] == 7
    assert "模型钥匙额度快照" in json.loads(inventory["result"]["content"][0]["text"])
    return execute("-c", "import linux_vault as l;s=l.open_store(*l.locations());\nwith s.locked() as fd:print(s.load(fd)[0].hex())")


before = check()
compose("restart", "vault")
for _ in range(45):
    try:
        execute("linux_vault.py", "health")
        break
    except sp.CalledProcessError:
        time.sleep(1)
else:
    raise SystemExit("service did not restart")
assert before == check()
print("PASS: non-root, read-only key mount, UI, 401, MCP, encrypted vault continuity")
