"""一次性配对：备份钥匙库数据，用钥匙库现成的配对逻辑新增一台设备，令牌经管道交给 yaoshi 存钥匙串。

只改 devices（加一条）。令牌不打印、不进参数、不落文件。运行：/usr/bin/python3 -I -B pair.py
"""
import copy
import os
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True
INSTALL = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(INSTALL))

from vault import provision  # noqa: E402
from vault_data import KeychainCodec, Store  # noqa: E402

LABEL = "Mac 取用命令 yaoshi"
APP = Path.home() / "Library" / "Application Support" / "local.afukeyvault.web"
YAOSHI = str(Path.home() / ".local" / "bin" / "afu-yaoshi")


def main():
    os.umask(0o077)
    store = Store(APP / "vault", KeychainCodec(APP / "vault-crypto"))
    with store.locked() as fd:
        vault_id, state = store.load(fd)
        if any(d["label"] == LABEL for d in state["devices"].values()):
            print("已经配对过（设备记录还在）。要重配请先撤销。")
            return 1
        before = copy.deepcopy(state)
        folder = APP / ("backup-before-yaoshi-" + time.strftime("%Y%m%d-%H%M%S"))
        folder.mkdir(mode=0o700)
        raw = (store.path / "vault.bin").read_bytes()
        copy_to = os.open(folder / "vault.bin", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(copy_to, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if (folder / "vault.bin").read_bytes() != raw:
            print("备份核对失败，没有配对。")
            return 1
        print("备份：", folder / "vault.bin")

        device, token = provision(state, LABEL)
        stored = subprocess.run((YAOSHI, "_store-token"), input=token.encode() + b"\n", timeout=30)
        del token
        if stored.returncode:
            print("令牌没存进钥匙串，钥匙库没有改动。")
            return 1
        try:
            store.save(fd, vault_id, state)
        except BaseException:
            subprocess.run((YAOSHI, "forget"), timeout=30)
            raise
        after = store.load(fd)[1]

    others = {k: v for k, v in after["devices"].items() if k != device}
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    print("设备 ID：", device)
    print("条目数：%d -> %d" % (len(before["items"]), len(after["items"])))
    print("原有设备记录原样保留：", others == before["devices"], "（%d 条）" % len(others))
    print("有变化的数据字段：", changed)
    return 0 if changed == ["devices"] and others == before["devices"] else 1


if __name__ == "__main__":
    sys.exit(main())
