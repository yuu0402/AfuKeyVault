"""Local owner CLI: authenticated ciphertext snapshots and isolated, deauthorized recovery."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from vault_data import ID, MAGIC, MAX_STATE, KeychainCodec, Store, VaultError, read_limited, strict_json


def private(directory):
    directory = Path(directory)
    if not directory.is_absolute() or directory.resolve(strict=True) != directory:
        raise VaultError("必须指定无链接的私有绝对路径")
    Store._private(directory.lstat(), 0o700, False)
    return directory


def blob(path):
    private(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        Store._private(os.fstat(fd), 0o600, True)
        return read_limited(os.dup(fd), MAX_STATE + 128)
    finally:
        os.close(fd)


def authenticate(data, codec):
    end = len(MAGIC) + 32
    ident = data[len(MAGIC):end]
    if (not data.startswith(MAGIC) or not re.fullmatch(b'[0-9a-f]{32}', ident)
            or not 28 <= len(data)-end <= MAX_STATE+28):
        raise VaultError("不是有效的库快照")
    state = strict_json(codec('open', ident, data[end:]))
    if not (isinstance(state, dict) and state.get('version') == 1
            and isinstance(state.get('devices'), dict) and isinstance(state.get('items'), dict)):
        raise VaultError("不支持此库版本")
    ids = set()
    for table in (state['items'], state.get('secrets', {})):
        if not isinstance(table, dict):
            raise VaultError("无效条目表")
        for key, row in table.items():
            if (not ID.fullmatch(key) or key in ids or not isinstance(row, dict)
                    or row.get('id') != key or not isinstance(row.get('kind'), str)):
                raise VaultError("无效条目")
            ids.add(key)
    return ident, state


def snapshot(store, dest):
    """Store.save replaces atomically. Read one inode; never take a second live snapshot."""
    private(dest.parent)
    if store.path.resolve() in (dest.parent, *dest.parent.parents):
        raise VaultError("快照须与在用库分开")
    data = blob(store.path/'vault.bin')
    authenticate(data, store.codec)
    # Publish without replacing any existing file, even in concurrent invocations.
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        part = Path(tmp)/'snapshot'
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if blob(part) != data:
            raise VaultError("快照写回不一致")
        os.link(part, dest, follow_symlinks=False)
        part.unlink()
    sync_dir(dest.parent)
    if blob(dest) != data:
        raise VaultError("快照复核失败")
    return hashlib.sha256(data).hexdigest()


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def verified(path, codec, sha):
    data = blob(path)
    if hashlib.sha256(data).hexdigest() != sha:
        raise VaultError("快照摘要不一致")
    return authenticate(data, codec)


def isolated(state):
    # Never bring back browser pairings, tools, past consents or gateway control state.
    clean = dict(version=1, devices={}, gateway_control=dict(enabled=False, auto_official=False))
    for name in ('items', 'secrets'):
        clean[name] = {}
        for key, source in state.get(name, {}).items():
            row = {k: v for k, v in source.items() if not k.startswith('gateway')
                   and k not in ('owned', 'cli_grant', 'allow_cli', 'authorization')}
            row.update(allow_ai=False, watch=False, paused=True)
            clean[name][key] = row
    return clean


def restore(path, codec, sha, target):
    """Only create a new offline vault directory, never replace a live vault."""
    ident, state = verified(path, codec, sha)
    clean = isolated(state)
    private(target.parent)
    target.mkdir(mode=0o700, exist_ok=False)
    # A failed drill deliberately leaves its own directory, never an active vault.
    store = Store(target, codec)
    with store.locked(initialize=True) as directory:
        plaintext = json.dumps(clean, allow_nan=False, separators=(',', ':')).encode('ascii')
        if len(plaintext) > MAX_STATE:
            raise VaultError("还原内容超出上限")
        ciphertext = codec('seal', ident, plaintext)
        if not 28 <= len(ciphertext) <= MAX_STATE+28:
            raise VaultError("密文长度异常")
        fd = os.open('vault.bin', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        with os.fdopen(fd, 'wb') as f:
            f.write(MAGIC + ident + ciphertext)
            f.flush()
            os.fsync(f.fileno())
        os.fsync(directory)
        if store.load(directory) != (ident, clean):
            raise VaultError("恢复复核失败")
    sync_dir(target.parent)
    return len(clean['items']) + len(clean['secrets'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    for action in ('snapshot', 'verify', 'restore'):
        cmd = sub.add_parser(action)
        cmd.add_argument('file', type=Path)
        if action != 'snapshot':
            cmd.add_argument('sha256')
        if action == 'restore':
            cmd.add_argument('target', type=Path)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error('请使用服务所属的非 root 用户')
    os.umask(0o077)
    try:
        if sys.platform == 'darwin':
            from production import APP
            root = private(APP)
            codec = KeychainCodec(root/'vault-crypto')
        else:
            from linux_vault import locations, FileCodec
            root, keys = locations()
            codec = FileCodec(private(keys)/'master.key')
        store = Store(root/'vault', codec)
        if args.action == 'snapshot':
            print(snapshot(store, args.file))
        elif args.action == 'verify':
            verified(args.file, codec, args.sha256)
            print('OK: authenticated')
        else:
            if store.path.resolve() in (args.target.resolve(), *args.target.resolve().parents):
                raise VaultError("不可还原到在用库")
            total = restore(args.file, codec, args.sha256, args.target)
            print('OK: isolated restore;', total, 'entries; no paired devices')
    except FileExistsError:
        parser.exit(2, '目标已存在，拒绝覆盖。\n')
    except Exception:
        parser.exit(1, '操作失败，请检查路径、权限、快照、摘要和原加密环境。\n')


if __name__ == '__main__':
    main()
