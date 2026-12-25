#!/usr/bin/env python3
"""加密备份 / 切号前自动快照回归：AES-256-GCM 向量、口令与快照密钥、恢复链路。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402
from agykeep import crypto, state, vault, watch  # noqa: E402


def _cred(email: str, rt: str) -> dict:
    return {
        "auth_method": "consumer",
        "id_token_email": email,
        "token": {"access_token": "at-" + rt, "refresh_token": rt,
                  "token_type": "Bearer", "expiry": "2035-01-01T00:00:00Z"},
    }


class CryptoTests(unittest.TestCase):
    def test_aes256_fips197_vector(self):
        key = bytes.fromhex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f")
        pt = bytes.fromhex("00112233445566778899aabbccddeeff")
        self.assertEqual(crypto.AES256(key).encrypt_block(pt).hex(),
                         "8ea2b7ca516745bfeafc49904b496089")

    def test_aes_gcm_nist_vectors(self):
        key, iv = bytes(32), bytes(12)
        self.assertEqual(crypto.aes_gcm_encrypt(key, iv, b"").hex(),
                         "530f8afbc74536b9a963b4f1c4cb738b")
        ct = crypto.aes_gcm_encrypt(key, iv, bytes(16))
        self.assertEqual(ct[:16].hex(), "cea7403d4d606b6e074ec5d3baf39d18")
        self.assertEqual(ct[16:].hex(), "d0d1c8a799996bf0265b98b5d48ab919")
        self.assertEqual(crypto.aes_gcm_decrypt(key, iv, ct), bytes(16))

    def test_envelope_roundtrip_wrong_passphrase_and_tamper(self):
        data = "账号库 secret-token-123".encode("utf-8")
        blob = crypto.wrap_envelope(data, passphrase="correct horse", iterations=20000)
        self.assertTrue(crypto.is_envelope(blob))
        self.assertNotIn(b"secret-token-123", blob)
        self.assertEqual(crypto.unwrap_envelope(blob, passphrase="correct horse"), data)
        with self.assertRaises(crypto.CryptoError):
            crypto.unwrap_envelope(blob, passphrase="wrong")
        doc = json.loads(blob.decode("utf-8"))
        raw = bytearray(crypto._b64d(doc["ciphertext"]))
        raw[0] ^= 0x01
        doc["ciphertext"] = crypto._b64e(bytes(raw))
        tampered = json.dumps(doc).encode("utf-8")
        with self.assertRaises(crypto.CryptoError):
            crypto.unwrap_envelope(tampered, passphrase="correct horse")
        # 篡改头部字段也会因 AAD 认证失败
        doc2 = json.loads(blob.decode("utf-8"))
        doc2["iter"] = 20001
        with self.assertRaises(crypto.CryptoError):
            crypto.unwrap_envelope(json.dumps(doc2).encode("utf-8"), passphrase="correct horse")

    def test_raw_key_envelope(self):
        key = crypto.generate_key()
        data = b"hello snapshot" * 100
        blob = crypto.wrap_envelope(data, key=key)
        self.assertEqual(crypto.envelope_info(blob)["kdf"], "raw-256")
        self.assertNotIn(b"hello snapshot", blob)
        self.assertEqual(crypto.unwrap_envelope(blob, key=key), data)
        with self.assertRaises(crypto.CryptoError):
            crypto.unwrap_envelope(blob, key=bytes(32))
        with self.assertRaises(crypto.CryptoError):
            crypto.unwrap_envelope(blob, passphrase="anything")

    def test_envelope_rejects_absurd_pbkdf2_iterations(self):
        blob = crypto.wrap_envelope(b"x", passphrase="pw", iterations=20000)
        doc = json.loads(blob.decode("utf-8"))
        doc["iter"] = 999_999_999
        with self.assertRaises(crypto.CryptoError) as ctx:
            crypto.unwrap_envelope(json.dumps(doc).encode("utf-8"), passphrase="pw")
        self.assertIn("迭代次数", str(ctx.exception))


class EncryptedBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = {}
        for name in ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "BACKUP_DIR",
                     "LOGIN_FLOWS_PATH", "QUOTA_HISTORY_PATH", "LIVE_TOKEN"):
            self._saved[name] = getattr(state, name)
        state.CONFIG_DIR = root / "cfg"
        state.STORE_PATH = state.CONFIG_DIR / "accounts.json"
        state.LOCK_PATH = state.CONFIG_DIR / "lock"
        state.BACKUP_DIR = state.CONFIG_DIR / "backups"
        state.LOGIN_FLOWS_PATH = state.CONFIG_DIR / "login_flows.json"
        state.QUOTA_HISTORY_PATH = state.CONFIG_DIR / "quota_history.jsonl"
        state.LIVE_TOKEN = root / "live.json"
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        self._saved_env = os.environ.pop("AGYKEEP_PASSPHRASE", None)
        self.store = agy.empty_store()
        self.store["accounts"]["a1"] = {"id": "a1", "email": "enc@example.com",
                                        "credential": _cred("enc@example.com", "rt-secret-xyz")}
        self.store["active"] = "a1"
        agy.save_store(self.store)

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(state, name, value)
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        if self._saved_env is not None:
            os.environ["AGYKEEP_PASSPHRASE"] = self._saved_env
        else:
            os.environ.pop("AGYKEEP_PASSPHRASE", None)
        self.tmp.cleanup()

    def test_encrypted_backup_hides_plaintext_and_restores_with_passphrase(self):
        archive = agy.backup_config(encrypt=True, passphrase="pw-123")
        self.assertEqual(archive.suffix, ".enc")
        raw = archive.read_bytes()
        self.assertTrue(vault.is_encrypted_blob(raw))
        self.assertNotIn(b"rt-secret-xyz", raw)
        self.assertNotIn(b"enc@example.com", raw)
        self.assertEqual(oct(archive.stat().st_mode & 0o777), "0o600")
        # 换内容
        self.store["accounts"]["a2"] = {"id": "a2", "email": "b@example.com",
                                        "credential": _cred("b@example.com", "rt-2")}
        agy.save_store(self.store)
        with self.assertRaises(SystemExit) as ctx:
            agy.restore_config(str(archive), force=True)
        self.assertIn("口令", str(ctx.exception))
        with self.assertRaises(SystemExit) as ctx2:
            agy.restore_config(str(archive), force=True, passphrase="wrong")
        self.assertIn("解密失败", str(ctx2.exception))
        info = agy.restore_config(str(archive), force=True, passphrase="pw-123")
        self.assertTrue(info["ok"])
        self.assertTrue(info["encrypted"])
        self.assertEqual(set(agy.load_store()["accounts"]), {"a1"})

    def test_passphrase_file_and_env(self):
        pw_file = Path(self.tmp.name) / "pw.txt"
        pw_file.write_text("file-pass\n", encoding="utf-8")
        archive = agy.backup_config(passphrase_file=str(pw_file))
        self.assertTrue(vault.is_encrypted_blob(archive.read_bytes()))
        os.environ["AGYKEEP_PASSPHRASE"] = "file-pass"
        agy.restore_config(str(archive), force=True)
        self.assertEqual(set(agy.load_store()["accounts"]), {"a1"})

    def test_safety_backup_is_created_for_encrypted_restore(self):
        archive = agy.backup_config(encrypt=True, passphrase="pw")
        info = agy.restore_config(str(archive), force=True, passphrase="pw")
        self.assertTrue(Path(info["safety_backup"]).exists())
        self.assertEqual(oct(Path(info["safety_backup"]).stat().st_mode & 0o777), "0o600")


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._saved = {}
        for name in ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "BACKUP_DIR",
                     "LIVE_TOKEN", "LOGIN_FLOWS_PATH", "QUOTA_HISTORY_PATH",
                     "CLI_DIR", "GEMINI_DIR", "JETSKI_TOKEN_PATH", "OAUTH_CREDS_PATH",
                     "GOOGLE_ACCOUNTS_PATH"):
            self._saved[name] = getattr(state, name)
        state.CONFIG_DIR = self.root / "cfg"
        state.STORE_PATH = state.CONFIG_DIR / "accounts.json"
        state.LOCK_PATH = state.CONFIG_DIR / "lock"
        state.BACKUP_DIR = state.CONFIG_DIR / "backups"
        state.LOGIN_FLOWS_PATH = state.CONFIG_DIR / "login_flows.json"
        state.QUOTA_HISTORY_PATH = state.CONFIG_DIR / "quota_history.jsonl"
        gem = self.root / ".gemini"
        state.GEMINI_DIR = gem
        state.JETSKI_TOKEN_PATH = gem / "jetski-standalone-oauth-token"
        state.OAUTH_CREDS_PATH = gem / "oauth_creds.json"
        state.GOOGLE_ACCOUNTS_PATH = gem / "google_accounts.json"
        state.CLI_DIR = gem / "antigravity-cli"
        state.LIVE_TOKEN = state.CLI_DIR / state.LEGACY_TOKEN_NAME
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        self._pids = agy.agy_pids
        agy.agy_pids = lambda: []
        self._ring = agy.keyring_tool
        agy.keyring_tool = lambda: None
        self.store = agy.empty_store()
        for aid, email in (("a1", "a1@example.com"), ("a2", "a2@example.com")):
            self.store["accounts"][aid] = {
                "id": aid, "email": email,
                "credential": _cred(email, "rt-" + aid + "-secret")}
        self.store["active"] = "a1"
        agy.save_store(self.store)
        state.CLI_DIR.mkdir(parents=True, exist_ok=True)
        state.LIVE_TOKEN.write_text(json.dumps(_cred("a1@example.com", "rt-a1-secret")), "utf-8")

    def tearDown(self):
        agy.agy_pids = self._pids
        agy.keyring_tool = self._ring
        for name, value in self._saved.items():
            setattr(state, name, value)
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        self.tmp.cleanup()

    def test_switch_creates_encrypted_snapshot_and_restores(self):
        before = json.dumps(agy.get_store(), sort_keys=True)
        agy.switch_to("a2", agy.get_store(), do_refresh=False, verbose=False,
                      keyring=False, snapshot=True)
        snaps = vault.list_snapshots()
        self.assertEqual(len(snaps), 1)
        snap = Path(snaps[0]["path"])
        self.assertEqual(snap.name.count(".tar.gz.enc"), 1)
        self.assertEqual(oct(snap.stat().st_mode & 0o777), "0o600")
        raw = snap.read_bytes()
        self.assertTrue(vault.is_encrypted_blob(raw))
        self.assertNotIn(b"rt-a1-secret", raw)
        self.assertNotIn(b"a1@example.com", raw)
        key_path = vault.snapshot_key_path()
        self.assertEqual(key_path.stat().st_size, 32)
        self.assertEqual(oct(key_path.stat().st_mode & 0o777), "0o600")
        # 当前活跃是 a2；恢复快照（自动用本机快照密钥）回到切前 a1
        self.assertEqual(agy.load_store()["active"], "a2")
        info = agy.restore_config(str(snap), force=True)
        self.assertTrue(info["ok"])
        restored = agy.load_store()
        self.assertEqual(restored["active"], "a1")
        self.assertEqual(set(restored["accounts"]), {"a1", "a2"})
        self.assertTrue(before)

    def test_snapshot_restore_without_key_fails_cleanly(self):
        snap = vault.create_snapshot(agy.get_store(), "unit")
        vault.snapshot_key_path().unlink()
        with self.assertRaises(SystemExit) as ctx:
            agy.restore_config(str(snap), force=True)
        self.assertIn("快照密钥", str(ctx.exception))

    def test_corrupt_snapshot_key_is_not_overwritten_and_switch_still_works(self):
        key_path = vault.snapshot_key_path()
        key_path.write_bytes(b"short")
        with self.assertRaises(vault.VaultError):
            vault.load_snapshot_key(create=True)
        self.assertEqual(key_path.read_bytes(), b"short")
        target = agy.switch_to("a2", self.store, do_refresh=False, verbose=False,
                               keyring=False, snapshot=True)
        self.assertEqual(target["id"], "a2")
        self.assertIn("快照失败", target.get("_switch_warning") or "")
        self.assertEqual(key_path.read_bytes(), b"short")

    def test_snapshot_key_file_override_and_permissions(self):
        root = Path(self.tmp.name)
        shared = root / "shared"
        shared.mkdir(mode=0o755)
        os.chmod(shared, 0o755)
        key_file = shared / "custom.key"
        old = os.environ.get("AGYKEEP_SNAPSHOT_KEY_FILE")
        os.environ["AGYKEEP_SNAPSHOT_KEY_FILE"] = str(key_file)
        try:
            self.assertEqual(vault.snapshot_key_path(), key_file)
            snap = vault.create_snapshot(agy.get_store(), "envkey")
            self.assertEqual(key_file.stat().st_size, 32)
            self.assertEqual(oct(key_file.stat().st_mode & 0o777), "0o600")
            # 共享父目录权限不应被快照逻辑收紧
            self.assertEqual(oct(shared.stat().st_mode & 0o777), "0o755")
            self.assertEqual(agy.restore_config(str(snap), force=True)["ok"], True)
        finally:
            if old is None:
                os.environ.pop("AGYKEEP_SNAPSHOT_KEY_FILE", None)
            else:
                os.environ["AGYKEEP_SNAPSHOT_KEY_FILE"] = old

    def test_snapshot_prune_and_cli_helpers(self):
        for i in range(3):
            vault.create_snapshot(agy.get_store(), "t%d" % i)
        self.assertEqual(len(vault.list_snapshots()), 3)
        vault.prune_snapshots(keep=1)
        self.assertEqual(len(vault.list_snapshots()), 1)
        # cmd_snapshots list --json
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = watch.cmd_snapshots(SimpleNamespace(snapshot_action="list", json=True))
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["count"], 1)
        name = data["snapshots"][0]["name"]
        with self.assertRaises(SystemExit):
            watch.cmd_snapshots(SimpleNamespace(snapshot_action="restore", name=name, force=False))
        rc = watch.cmd_snapshots(SimpleNamespace(snapshot_action="restore", name=name, force=True))
        self.assertEqual(rc, 0)

    def test_snapshot_failure_does_not_block_switch(self):
        # CONFIG_DIR 是普通文件时无法创建 snapshots 目录：切号仍要成功并给出警告
        self.store = agy.get_store()
        saved_cfg = state.CONFIG_DIR
        bad = self.root / "not-a-dir"
        bad.write_text("x", encoding="utf-8")
        # store 路径还在旧目录，只把 CONFIG_DIR 指到不可用路径会连带影响 save_store；
        # 改为 mock create_snapshot 抛错
        orig = vault.create_snapshot
        vault.create_snapshot = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
        try:
            target = agy.switch_to("a2", self.store, do_refresh=False, verbose=False,
                                   keyring=False, snapshot=True)
        finally:
            vault.create_snapshot = orig
            state.CONFIG_DIR = saved_cfg
        self.assertEqual(target["id"], "a2")
        self.assertIn("快照失败", target.get("_switch_warning") or "")
        self.assertEqual(target.get("_switch_snapshot"), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
