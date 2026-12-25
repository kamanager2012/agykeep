"""纯标准库加密：AES-256-GCM + PBKDF2（用于本地加密备份/快照）。

项目约定不引入第三方依赖；这里用纯 Python 实现 AES-256-GCM（CTR + GHASH），
加解密方向都用同一套块加密，数据量只是账号库/备份（KB 级），性能足够。
所有函数只在本机内存里处理明文，不写日志、不上传。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets

ENVELOPE_FORMAT = "agykeep-enc"
ENVELOPE_VERSION = 1

DEFAULT_ITERATIONS = 210_000
MAX_ITERATIONS = 2_000_000

_RAW_KDF = "raw-256"
_PBKDF2_KDF = "pbkdf2-sha256"

_BLOCK = 16


class CryptoError(Exception):
    """加解密失败（口令错误、格式错误或密文被篡改）。"""


# ---------------------------------------------------------------- AES-256

def _xtime(a: int) -> int:
    a <<= 1
    if a & 0x100:
        a ^= 0x11B
    return a & 0xFF


def _gmul(a: int, b: int) -> int:
    out = 0
    for _ in range(8):
        if b & 1:
            out ^= a
        a = _xtime(a)
        b >>= 1
    return out


def _rotl8(x: int, shift: int) -> int:
    return ((x << shift) | (x >> (8 - shift))) & 0xFF


def _build_sbox() -> bytes:
    table = bytearray(256)
    for x in range(256):
        inv = 0
        if x:
            inv = 1
            base = x
            exp = 254
            while exp:
                if exp & 1:
                    inv = _gmul(inv, base)
                base = _gmul(base, base)
                exp >>= 1
        s = inv ^ _rotl8(inv, 1) ^ _rotl8(inv, 2) ^ _rotl8(inv, 3) ^ _rotl8(inv, 4) ^ 0x63
        table[x] = s
    return bytes(table)


_SBOX = _build_sbox()

_RCON = [0x01]
for _ in range(13):
    _RCON.append(_xtime(_RCON[-1]))


def _expand_key_256(key: bytes) -> list[bytes]:
    if len(key) != 32:
        raise CryptoError("AES-256 需要 32 字节密钥")
    nk, nr = 8, 14
    w = [int.from_bytes(key[i * 4:(i + 1) * 4], "big") for i in range(nk)]

    def sub_word(word: int) -> int:
        return ((_SBOX[(word >> 24) & 0xFF] << 24)
                | (_SBOX[(word >> 16) & 0xFF] << 16)
                | (_SBOX[(word >> 8) & 0xFF] << 8)
                | _SBOX[word & 0xFF])

    def rot_word(word: int) -> int:
        return ((word << 8) & 0xFFFFFFFF) | (word >> 24)

    for i in range(nk, 4 * (nr + 1)):
        temp = w[i - 1]
        if i % nk == 0:
            temp = sub_word(rot_word(temp)) ^ (_RCON[i // nk - 1] << 24)
        elif i % nk == 4:
            temp = sub_word(temp)
        w.append(w[i - nk] ^ temp)
    return [b"".join(x.to_bytes(4, "big") for x in w[r * 4:(r + 1) * 4])
            for r in range(nr + 1)]


def _add_round_key(state: bytearray, round_key: bytes) -> None:
    for i in range(16):
        state[i] ^= round_key[i]


def _sub_bytes(state: bytearray) -> None:
    for i in range(16):
        state[i] = _SBOX[state[i]]


def _shift_rows(state: bytearray) -> None:
    # 列主序：state[r + 4c]；第 r 行循环左移 r 列
    for r in range(1, 4):
        row = [state[r + 4 * c] for c in range(4)]
        for c in range(4):
            state[r + 4 * c] = row[(c + r) % 4]


def _mix_columns(state: bytearray) -> None:
    for c in range(4):
        i = 4 * c
        a0, a1, a2, a3 = state[i], state[i + 1], state[i + 2], state[i + 3]
        t = a0 ^ a1 ^ a2 ^ a3
        state[i] = a0 ^ t ^ _xtime(a0 ^ a1)
        state[i + 1] = a1 ^ t ^ _xtime(a1 ^ a2)
        state[i + 2] = a2 ^ t ^ _xtime(a2 ^ a3)
        state[i + 3] = a3 ^ t ^ _xtime(a3 ^ a0)


class AES256:
    """AES-256 块加密（只暴露 ECB 单块；GCM/CTR 复用它）。"""

    def __init__(self, key: bytes):
        self._round_keys = _expand_key_256(key)

    def encrypt_block(self, block: bytes) -> bytes:
        if len(block) != _BLOCK:
            raise CryptoError("AES 块必须是 16 字节")
        state = bytearray(block)
        _add_round_key(state, self._round_keys[0])
        for rnd in range(1, 14):
            _sub_bytes(state)
            _shift_rows(state)
            _mix_columns(state)
            _add_round_key(state, self._round_keys[rnd])
        _sub_bytes(state)
        _shift_rows(state)
        _add_round_key(state, self._round_keys[14])
        return bytes(state)


# ---------------------------------------------------------------- GCM

_R128 = 0xE1000000000000000000000000000000


def _gf128_mul(x: int, y: int) -> int:
    z = 0
    v = y
    for i in range(128):
        if (x >> (127 - i)) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ _R128
        else:
            v >>= 1
    return z


def _ghash(h: int, data: bytes) -> int:
    y = 0
    for off in range(0, len(data), 16):
        block = data[off:off + 16]
        if len(block) < 16:
            block = block + b"\x00" * (16 - len(block))
        y = _gf128_mul(y ^ int.from_bytes(block, "big"), h)
    return y


def _pad16(data: bytes) -> bytes:
    rem = len(data) % 16
    return data if rem == 0 else data + b"\x00" * (16 - rem)


def _gctr(aes: AES256, icb: int, data: bytes) -> bytes:
    out = bytearray(len(data))
    counter = icb
    for off in range(0, len(data), 16):
        ks = aes.encrypt_block(counter.to_bytes(16, "big"))
        chunk = data[off:off + 16]
        for i, byte in enumerate(chunk):
            out[off + i] = byte ^ ks[i]
        counter = (counter & ~0xFFFFFFFF) | ((counter + 1) & 0xFFFFFFFF)
    return bytes(out)


def aes_gcm_encrypt(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    """返回 ciphertext || 16 字节 tag。nonce 必须是 12 字节。"""
    if len(nonce) != 12:
        raise CryptoError("GCM nonce 必须是 12 字节")
    aes = AES256(key)
    h = int.from_bytes(aes.encrypt_block(b"\x00" * 16), "big")
    j0 = nonce + b"\x00\x00\x00\x01"
    icb = int.from_bytes(j0, "big") + 1
    ciphertext = _gctr(aes, icb, plaintext)
    lengths = (len(aad) * 8).to_bytes(8, "big") + (len(ciphertext) * 8).to_bytes(8, "big")
    s = _ghash(h, _pad16(aad) + _pad16(ciphertext) + lengths)
    tag = int.from_bytes(aes.encrypt_block(j0), "big") ^ s
    return ciphertext + tag.to_bytes(16, "big")


def aes_gcm_decrypt(key: bytes, nonce: bytes, data: bytes, aad: bytes = b"") -> bytes:
    if len(nonce) != 12:
        raise CryptoError("GCM nonce 必须是 12 字节")
    if len(data) < 16:
        raise CryptoError("密文过短")
    ciphertext, tag = data[:-16], data[-16:]
    aes = AES256(key)
    h = int.from_bytes(aes.encrypt_block(b"\x00" * 16), "big")
    j0 = nonce + b"\x00\x00\x00\x01"
    icb = int.from_bytes(j0, "big") + 1
    lengths = (len(aad) * 8).to_bytes(8, "big") + (len(ciphertext) * 8).to_bytes(8, "big")
    s = _ghash(h, _pad16(aad) + _pad16(ciphertext) + lengths)
    expected = (int.from_bytes(aes.encrypt_block(j0), "big") ^ s).to_bytes(16, "big")
    if not hmac.compare_digest(expected, tag):
        raise CryptoError("认证失败：口令/密钥错误，或文件被篡改")
    return _gctr(aes, icb, ciphertext)


# ---------------------------------------------------------------- 口令信封

def derive_key(passphrase: str, salt: bytes, iterations: int = DEFAULT_ITERATIONS) -> bytes:
    if not passphrase:
        raise CryptoError("口令不能为空")
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, int(iterations), dklen=32)


def generate_key() -> bytes:
    return secrets.token_bytes(32)


def _b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64d(text: str) -> bytes:
    try:
        return base64.b64decode((text or "").encode("ascii"), validate=True)
    except Exception as exc:
        raise CryptoError("密文编码损坏") from exc


def _aad(header: dict) -> bytes:
    return ("%s:v%s:%s:%s:%s:%s" % (
        header.get("format"), header.get("version"), header.get("alg"),
        header.get("kdf"), header.get("iter"), header.get("salt"))).encode("ascii")


def wrap_envelope(data: bytes, *, passphrase: str | None = None,
                  key: bytes | None = None,
                  iterations: int = DEFAULT_ITERATIONS) -> bytes:
    """把任意字节加密成 JSON 信封（UTF-8）。

    - 传 ``key``：原始 256 位密钥，kdf=raw-256（用于本机自动快照密钥文件）。
    - 传 ``passphrase``：PBKDF2-HMAC-SHA256 派生密钥（用于可移植加密备份）。
    """
    if key is not None:
        if len(key) != 32:
            raise CryptoError("密钥必须是 32 字节")
        salt = b""
        kdf = _RAW_KDF
        iters = 0
        enc_key = key
    elif passphrase is not None:
        salt = os.urandom(16)
        kdf = _PBKDF2_KDF
        iters = int(iterations)
        if iters < 10_000 or iters > MAX_ITERATIONS:
            raise CryptoError("PBKDF2 迭代次数超出允许范围")
        enc_key = derive_key(passphrase, salt, iters)
    else:
        raise CryptoError("缺少口令或密钥")
    header = {
        "format": ENVELOPE_FORMAT,
        "version": ENVELOPE_VERSION,
        "alg": "AES-256-GCM",
        "kdf": kdf,
        "iter": iters,
        "salt": _b64e(salt) if salt else "",
    }
    nonce = os.urandom(12)
    ct = aes_gcm_encrypt(enc_key, nonce, data, _aad(header))
    header["nonce"] = _b64e(nonce)
    header["ciphertext"] = _b64e(ct)
    return (json.dumps(header, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def is_envelope(blob: bytes) -> bool:
    if not blob:
        return False
    head = blob.lstrip()[:1]
    if head != b"{":
        return False
    try:
        doc = json.loads(blob.decode("utf-8"))
    except Exception:
        return False
    return isinstance(doc, dict) and doc.get("format") == ENVELOPE_FORMAT


def envelope_info(blob: bytes) -> dict:
    """只读取不涉密的信封头（不返回密文/盐值也可显示 kdf）。"""
    try:
        doc = json.loads(blob.decode("utf-8"))
    except Exception as exc:
        raise CryptoError("加密文件格式损坏") from exc
    if not isinstance(doc, dict) or doc.get("format") != ENVELOPE_FORMAT:
        raise CryptoError("不是 agykeep 加密文件")
    return {"version": doc.get("version"), "alg": doc.get("alg"),
            "kdf": doc.get("kdf"), "iter": doc.get("iter")}


def unwrap_envelope(blob: bytes, *, passphrase: str | None = None,
                    key: bytes | None = None) -> bytes:
    try:
        doc = json.loads(blob.decode("utf-8"))
    except Exception as exc:
        raise CryptoError("加密文件格式损坏") from exc
    if not isinstance(doc, dict) or doc.get("format") != ENVELOPE_FORMAT:
        raise CryptoError("不是 agykeep 加密文件")
    if doc.get("version") != ENVELOPE_VERSION or doc.get("alg") != "AES-256-GCM":
        raise CryptoError("不支持的加密文件版本或算法")
    kdf = doc.get("kdf")
    try:
        if kdf == _RAW_KDF:
            if key is None:
                raise CryptoError("该文件需要本机快照密钥")
            if len(key) != 32:
                raise CryptoError("密钥必须是 32 字节")
            enc_key = key
            iterations = 0
        elif kdf == _PBKDF2_KDF:
            if passphrase is None:
                raise CryptoError("该文件需要口令")
            try:
                iterations = int(doc.get("iter") or 0)
            except (TypeError, ValueError) as exc:
                raise CryptoError("PBKDF2 迭代次数异常") from exc
            if iterations < 10_000 or iterations > MAX_ITERATIONS:
                raise CryptoError("PBKDF2 迭代次数异常")
            enc_key = derive_key(passphrase, _b64d(doc.get("salt") or ""), iterations)
        else:
            raise CryptoError("不支持的密钥派生方式")
        nonce = _b64d(doc.get("nonce") or "")
        ct = _b64d(doc.get("ciphertext") or "")
        header = {
            "format": doc.get("format"), "version": doc.get("version"),
            "alg": doc.get("alg"), "kdf": kdf, "iter": doc.get("iter"),
            "salt": doc.get("salt") or "",
        }
        return aes_gcm_decrypt(enc_key, nonce, ct, _aad(header))
    except CryptoError:
        raise
    except Exception as exc:
        raise CryptoError("解密失败：文件格式损坏") from exc
