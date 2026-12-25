"""加密备份与切号前自动快照。

- 备份口令：``--passphrase-file`` > 环境变量 ``AGYKEEP_PASSPHRASE`` > 交互输入；
  口令只用于 PBKDF2 派生 AES-256-GCM 密钥，不落盘、不进命令行参数。
- 自动快照：每次切号前把账号库打成 tar.gz 并用本机随机快照密钥加密，存放在
  ``<CONFIG_DIR>/snapshots/``，默认保留最近 30 份；快照密钥 ``<CONFIG_DIR>/snapshot.key``
  权限 0600（也可用 ``AGYKEEP_SNAPSHOT_KEY_FILE`` 指向别处）。
"""
from __future__ import annotations

import io
import os
import tarfile
import time
from pathlib import Path

from . import crypto as mod_crypto
from . import state as mod_state
from . import util as mod_util

SNAPSHOT_KEEP = 30
SNAPSHOT_SUFFIX = ".tar.gz.enc"
_PASSPHRASE_ENV = "AGYKEEP_PASSPHRASE"
_KEY_FILE_ENV = "AGYKEEP_SNAPSHOT_KEY_FILE"


class VaultError(Exception):
    """口令/密钥缺失或备份无法解密。"""


# ---------------------------------------------------------------- 口令与快照密钥

def resolve_passphrase(passphrase: str | None = None, passphrase_file: str | None = None,
                       *, prompt: bool = True) -> str:
    """按 参数 > 口令文件 > 环境变量 > 终端输入 的顺序拿口令。"""
    if passphrase:
        return passphrase
    if passphrase_file:
        try:
            text = Path(passphrase_file).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            raise VaultError(f"读不了口令文件 {passphrase_file}: {exc}")
        text = text.rstrip("\r\n")
        if not text:
            raise VaultError(f"口令文件为空: {passphrase_file}")
        return text
    env = os.environ.get(_PASSPHRASE_ENV)
    if env:
        return env
    if prompt:
        import getpass
        if os.isatty(0):
            first = getpass.getpass("备份口令: ")
            if not first:
                raise VaultError("口令不能为空")
            again = getpass.getpass("再输入一次确认: ")
            if first != again:
                raise VaultError("两次输入的口令不一致")
            return first
    raise VaultError(
        "需要备份口令：设置环境变量 " + _PASSPHRASE_ENV +
        "，或使用 --passphrase-file <文件>（交互终端会提示输入口令）")


def snapshot_dir() -> Path:
    return mod_state.CONFIG_DIR / "snapshots"


def snapshot_key_path() -> Path:
    override = os.environ.get(_KEY_FILE_ENV)
    if override:
        return Path(override).expanduser()
    return mod_state.CONFIG_DIR / "snapshot.key"


def load_snapshot_key(*, create: bool = False) -> bytes | None:
    """读取本机随机快照密钥；create=True 时不存在则生成 0600 文件。

    已存在但长度不对/读不了的密钥文件绝不覆盖（否则历史快照会全部失效）。
    """
    path = snapshot_key_path()
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        data = None
    except OSError as exc:
        raise VaultError(f"读不了快照密钥 {path}: {exc}")
    if data is not None:
        if len(data) == 32:
            return data
        raise VaultError(f"快照密钥文件损坏（应为 32 字节，实际 {len(data)}）: {path}")
    if not create:
        return None
    key = mod_crypto.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True)
    # 只收紧默认配置目录；AGYKEEP_SNAPSHOT_KEY_FILE 可能指向共享父目录，不能擅自 chmod
    if path.parent == mod_state.CONFIG_DIR:
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    mod_util.atomic_write(path, key, 0o600)
    return key


# ---------------------------------------------------------------- 加解密

def is_encrypted_blob(blob: bytes) -> bool:
    return mod_crypto.is_envelope(blob)


def encrypt_with_passphrase(data: bytes, passphrase: str) -> bytes:
    return mod_crypto.wrap_envelope(data, passphrase=passphrase)


def encrypt_with_key(data: bytes, key: bytes) -> bytes:
    return mod_crypto.wrap_envelope(data, key=key)


def decrypt_blob(blob: bytes, *, passphrase: str | None = None,
                 passphrase_file: str | None = None,
                 prompt: bool = True) -> bytes:
    """解密 agykeep 加密信封。

    raw-256（自动快照）信封只用本机快照密钥；pbkdf2（手动加密备份）信封
    依次尝试显式口令、口令文件、环境变量口令，交互终端下再提示输入。
    """
    if not is_encrypted_blob(blob):
        raise VaultError("不是 agykeep 加密文件")
    info = mod_crypto.envelope_info(blob)
    kdf = info.get("kdf")
    if kdf == "raw-256":
        key = load_snapshot_key(create=False)
        if key is None:
            raise VaultError("这是本机快照加密文件，但找不到快照密钥: " + str(snapshot_key_path()))
        try:
            return mod_crypto.unwrap_envelope(blob, key=key)
        except mod_crypto.CryptoError as exc:
            raise VaultError("快照解密失败（密钥不匹配或文件损坏）: " + str(exc))
    # pbkdf2：先试显式/口令文件/环境口令，交互终端且没提供时再提示输入
    candidates: list[str] = []
    if passphrase:
        candidates.append(passphrase)
    if passphrase_file:
        candidates.append(resolve_passphrase(None, passphrase_file, prompt=False))
    env = os.environ.get(_PASSPHRASE_ENV)
    if env:
        candidates.append(env)
    seen = set()
    last_exc: Exception | None = None
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        try:
            return mod_crypto.unwrap_envelope(blob, passphrase=cand)
        except mod_crypto.CryptoError as exc:
            last_exc = exc
    if prompt and not candidates and os.isatty(0):
        import getpass
        try:
            pw = getpass.getpass("备份口令: ")
        except (EOFError, KeyboardInterrupt):
            raise VaultError("已取消输入口令")
        if pw:
            try:
                return mod_crypto.unwrap_envelope(blob, passphrase=pw)
            except mod_crypto.CryptoError as exc:
                last_exc = exc
    if last_exc is not None:
        raise VaultError("解密失败（口令错误或文件被篡改）")
    raise VaultError(
        "备份已加密：需要口令 —— 设置环境变量 " + _PASSPHRASE_ENV +
        " 或使用 --passphrase-file <文件>（交互终端会提示输入口令）")


# ---------------------------------------------------------------- 自动快照

def _tar_store_bytes(store: dict) -> bytes:
    payload = mod_util.json_dumps(store)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("accounts.json")
        info.size = len(payload)
        info.mode = 0o600
        info.mtime = int(time.time())
        tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def prune_snapshots(keep: int = SNAPSHOT_KEEP) -> list[Path]:
    deleted: list[Path] = []
    try:
        files = [p for p in snapshot_dir().glob("*" + SNAPSHOT_SUFFIX) if p.is_file()]
        files.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    except OSError:
        return deleted
    for old in files[max(1, int(keep)):]:
        try:
            old.unlink()
            deleted.append(old)
        except OSError:
            pass
    return deleted


def create_snapshot(store: dict, reason: str = "switch") -> Path:
    """把账号库当前状态加密快照到 snapshots/；返回快照路径。"""
    key = load_snapshot_key(create=True)
    if key is None:
        raise VaultError("无法创建快照密钥")
    directory = snapshot_dir()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_reason = "".join(ch for ch in str(reason or "switch") if ch.isalnum() or ch in "-_")[:24] or "switch"
    name = f"{stamp}-{safe_reason}{SNAPSHOT_SUFFIX}"
    target = directory / name
    n = 2
    while target.exists():
        target = directory / f"{stamp}-{safe_reason}-{n}{SNAPSHOT_SUFFIX}"
        n += 1
    blob = encrypt_with_key(_tar_store_bytes(store), key)
    mod_util.atomic_write(target, blob, 0o600)
    prune_snapshots()
    return target


def list_snapshots() -> list[dict]:
    rows: list[dict] = []
    try:
        files = [p for p in snapshot_dir().glob("*" + SNAPSHOT_SUFFIX) if p.is_file()]
    except OSError:
        return rows
    files.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    for path in files:
        try:
            st = path.stat()
        except OSError:
            continue
        rows.append({"name": path.name, "path": str(path), "size": st.st_size,
                     "modified": int(st.st_mtime),
                     "encrypted": True})
    return rows


def snapshot_is_encrypted_with_key(blob: bytes) -> bool:
    try:
        info = mod_crypto.envelope_info(blob)
    except mod_crypto.CryptoError:
        return False
    return info.get("kdf") == "raw-256"
