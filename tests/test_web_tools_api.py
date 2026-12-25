#!/usr/bin/env python3
"""Web UI 安全/诊断接口回归：preflight、netcheck、snapshots、backup。"""
from __future__ import annotations

import http.client
import http.server
import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402
from agykeep import crypto, credentials, netcheck, state, vault  # noqa: E402

PATH_NAMES = ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "LIVE_TOKEN", "BACKUP_DIR",
              "PROFILE_DIR", "LOGIN_FLOWS_PATH", "QUOTA_HISTORY_PATH", "CLI_DIR",
              "GEMINI_DIR", "JETSKI_TOKEN_PATH", "OAUTH_CREDS_PATH", "GOOGLE_ACCOUNTS_PATH")
TOKEN = "test-token-tools"


def fake_account(aid: str = "a1", email: str = "a1@example.com") -> dict:
    return {
        "id": aid,
        "email": email,
        "sub": "sub-" + aid,
        "created_at": 1,
        "credential": {
            "auth_method": "consumer",
            "id_token_email": email,
            "token": {"access_token": "at-" + aid,
                      "refresh_token": "rt-secret-" + aid,
                      "token_type": "Bearer",
                      "expiry": "2035-01-01T00:00:00Z"},
        },
    }


class WebToolsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = {name: getattr(state, name) for name in PATH_NAMES}
        state.CONFIG_DIR = root / "cfg"
        state.STORE_PATH = state.CONFIG_DIR / "accounts.json"
        state.LOCK_PATH = state.CONFIG_DIR / "lock"
        state.BACKUP_DIR = state.CONFIG_DIR / "backups"
        state.LOGIN_FLOWS_PATH = state.CONFIG_DIR / "login_flows.json"
        state.QUOTA_HISTORY_PATH = state.CONFIG_DIR / "quota_history.jsonl"
        gem = root / ".gemini"
        state.GEMINI_DIR = gem
        state.JETSKI_TOKEN_PATH = gem / "jetski-standalone-oauth-token"
        state.OAUTH_CREDS_PATH = gem / "oauth_creds.json"
        state.GOOGLE_ACCOUNTS_PATH = gem / "google_accounts.json"
        state.CLI_DIR = gem / "antigravity-cli"
        state.CLI_DIR.mkdir(parents=True, exist_ok=True)
        state.LIVE_TOKEN = state.CLI_DIR / state.LEGACY_TOKEN_NAME
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1

        self._saved_env = {k: os.environ.get(k) for k in
                           ("AGY_DESKTOP_HOME", "XDG_CONFIG_HOME", "AGYKEEP_PASSPHRASE",
                            "AGYKEEP_SNAPSHOT_KEY_FILE")}
        os.environ["AGY_DESKTOP_HOME"] = str(root / "desktop-antigravity")
        os.environ.pop("XDG_CONFIG_HOME", None)
        os.environ.pop("AGYKEEP_PASSPHRASE", None)
        os.environ.pop("AGYKEEP_SNAPSHOT_KEY_FILE", None)

        self._pids = credentials.agy_pids
        self._ring = credentials.keyring_tool
        self._ring_read = credentials.keyring_read
        self._ring_write = credentials.keyring_write
        credentials.agy_pids = lambda: []
        credentials.keyring_tool = lambda: None
        credentials.keyring_read = lambda: None
        credentials.keyring_write = lambda cred: "skipped: test"

        store = agy.empty_store()
        store["accounts"]["a1"] = fake_account()
        store["active"] = "a1"
        agy.save_store(store)
        state.LIVE_TOKEN.write_text(
            json.dumps(store["accounts"]["a1"]["credential"]), "utf-8")

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), agy.UIHandler)
        self.srv.agy_token = TOKEN
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        credentials.agy_pids = self._pids
        credentials.keyring_tool = self._ring
        credentials.keyring_read = self._ring_read
        credentials.keyring_write = self._ring_write
        for name, value in self._saved.items():
            setattr(state, name, value)
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def request(self, method: str, path: str, payload: dict | None = None,
                token: str | None = TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {}
            if token is not None:
                headers[agy.TOKEN_HEADER] = token
            body = None
            if payload is not None:
                body = json.dumps(payload)
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, json.loads(raw or b"{}"), raw
        finally:
            conn.close()


class PreflightApiTest(WebToolsBase):
    def test_preflight_is_guarded_and_read_only(self):
        status, _, _ = self.request("GET", "/api/preflight", token=None)
        self.assertEqual(status, 401)
        before = state.STORE_PATH.read_bytes()
        status, data, _ = self.request("GET", "/api/preflight?account=a1")
        self.assertEqual(status, 200)
        self.assertEqual(data["target"]["id"], "a1")
        self.assertEqual(data["targets"], ["cli"])
        self.assertIn("checks", data)
        self.assertTrue(any(c["id"] == "store" for c in data["checks"]))
        self.assertEqual(state.STORE_PATH.read_bytes(), before)
        status, data, _ = self.request("GET", "/api/preflight?account=missing")
        self.assertEqual(status, 400)
        self.assertIn("error", data)

    def test_preflight_reflects_sync_settings(self):
        store = agy.get_store()
        store["settings"] = {"desktop_sync": True, "full_sync": True,
                             "keyring": False, "restart_after_switch": False}
        agy.save_store(store)
        status, data, _ = self.request("GET", "/api/preflight?account=a1")
        self.assertEqual(status, 200)
        self.assertEqual(set(data["targets"]), {"cli", "desktop", "ide"})
        self.assertEqual(data["target"]["id"], "a1")


class NetcheckApiTest(WebToolsBase):
    def test_netcheck_endpoint_parameters_and_token(self):
        fake = {"ok": True, "platform": "test"}
        with mock.patch.object(netcheck, "run_netcheck", return_value=fake) as patched:
            status, data, _ = self.request("GET", "/api/netcheck?no_connect=1&timeout=2")
            self.assertEqual(status, 200)
            self.assertEqual(data, fake)
            self.assertEqual(patched.call_args.kwargs, {"timeout": 2.0, "connect": False})
            status, _, _ = self.request("GET", "/api/netcheck?timeout=abc")
            self.assertEqual(status, 200)
            self.assertEqual(patched.call_args.kwargs, {"timeout": 6.0, "connect": True})
            status, _, _ = self.request("GET", "/api/netcheck?timeout=999")
            self.assertEqual(status, 200)
            self.assertEqual(patched.call_args.kwargs["timeout"], 30.0)
        status, _, _ = self.request("GET", "/api/netcheck", token=None)
        self.assertEqual(status, 401)


class SnapshotApiTest(WebToolsBase):
    def test_snapshot_list_restore_and_prune(self):
        snap = vault.create_snapshot(agy.get_store(), "pre-switch")
        store = agy.get_store()
        store["accounts"]["a2"] = fake_account("a2", "a2@example.com")
        store["active"] = "a2"
        agy.save_store(store)

        status, data, _ = self.request("GET", "/api/snapshots")
        self.assertEqual(status, 200)
        self.assertEqual(data["dir"], str(vault.snapshot_dir()))
        self.assertEqual([row["name"] for row in data["snapshots"]], [snap.name])
        self.assertTrue(data["snapshots"][0]["encrypted"])

        status, data, _ = self.request("POST", "/api/snapshots/restore", {"name": snap.name})
        self.assertEqual(status, 400)
        self.assertIn("force", data["error"])
        status, _, _ = self.request("POST", "/api/snapshots/restore",
                                    {"name": "../x.tar.gz.enc", "force": True})
        self.assertEqual(status, 400)
        status, _, _ = self.request("POST", "/api/snapshots/restore",
                                    {"name": "missing.tar.gz.enc", "force": True})
        self.assertEqual(status, 404)
        status, _, _ = self.request("POST", "/api/snapshots/restore",
                                    {"name": snap.name, "force": True}, token=None)
        self.assertEqual(status, 401)

        status, data, _ = self.request("POST", "/api/snapshots/restore",
                                       {"name": snap.name, "force": True})
        self.assertEqual(status, 200)
        self.assertEqual(data["restored"], ["accounts.json"])
        self.assertTrue(Path(data["safety_backup"]).is_file())
        restored = agy.get_store()
        self.assertEqual(set(restored["accounts"]), {"a1"})
        self.assertEqual(restored["active"], "a1")

        vault.create_snapshot(restored, "pre-switch")
        vault.create_snapshot(restored, "pre-switch")
        status, data, _ = self.request("GET", "/api/snapshots")
        self.assertEqual(len(data["snapshots"]), 3)
        status, data, _ = self.request("POST", "/api/snapshots/prune", {"keep": 1})
        self.assertEqual(status, 200)
        self.assertEqual(data["deleted"], 2)
        self.assertEqual(len(data["snapshots"]), 1)
        status, _, _ = self.request("POST", "/api/snapshots/prune", {"keep": 0})
        self.assertEqual(status, 400)
        status, _, _ = self.request("POST", "/api/snapshots/prune", {"keep": True})
        self.assertEqual(status, 400)


class BackupApiTest(WebToolsBase):
    def test_backup_plain_and_encrypted_endpoint(self):
        status, _, _ = self.request("POST", "/api/backup", {"encrypt": False}, token=None)
        self.assertEqual(status, 401)
        status, data, _ = self.request("POST", "/api/backup", {"encrypt": True})
        self.assertEqual(status, 400)
        self.assertIn("口令", data["error"])
        status, _, _ = self.request("POST", "/api/backup",
                                    {"encrypt": False, "passphrase": "unused"})
        self.assertEqual(status, 400)

        status, data, raw_resp = self.request(
            "POST", "/api/backup", {"encrypt": True, "passphrase": "pw-ui-secret"})
        self.assertEqual(status, 200)
        self.assertTrue(data["encrypted"])
        self.assertTrue(data["name"].endswith(".tar.gz.enc"))
        self.assertNotIn(b"pw-ui-secret", raw_resp)
        out = Path(data["path"])
        self.assertTrue(out.is_file())
        self.assertEqual(oct(out.stat().st_mode & 0o777), "0o600")
        blob = out.read_bytes()
        self.assertTrue(vault.is_encrypted_blob(blob))
        self.assertNotIn(b"rt-secret-a1", blob)
        self.assertNotIn(b"a1@example.com", blob)
        plain = crypto.unwrap_envelope(blob, passphrase="pw-ui-secret")
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
            self.assertIn("accounts.json", tar.getnames())

        status, data, _ = self.request("POST", "/api/backup", {"encrypt": False})
        self.assertEqual(status, 200)
        self.assertFalse(data["encrypted"])
        self.assertTrue(data["name"].endswith(".tar.gz"))
        self.assertFalse(data["name"].endswith(".enc"))
        self.assertTrue(Path(data["path"]).is_file())


class StatePayloadGcpTest(unittest.TestCase):
    def setUp(self):
        self._orig = {n: getattr(agy, n) for n in
                      ("record_quota_history", "_all_calls", "list_conversations",
                       "agy_daemon_status", "agy_version", "notify_if_enabled",
                       "read_live_credential", "agy_running", "_log_files",
                       "quota_all")}
        self._orig_cache = agy._quota_cache
        agy._quota_cache = {}
        agy.record_quota_history = lambda *a, **k: None
        agy._all_calls = lambda: []
        agy.list_conversations = lambda *a, **k: []
        agy.agy_daemon_status = lambda: {"running": False}
        agy.agy_version = lambda: "1.6.4"
        agy.notify_if_enabled = lambda *a, **k: False
        agy.read_live_credential = lambda: None
        agy.agy_running = lambda: []
        agy._log_files = lambda: []
        agy.quota_all = lambda *a, **k: {}

    def tearDown(self):
        for name, value in self._orig.items():
            setattr(agy, name, value)
        agy._quota_cache = self._orig_cache

    def test_account_payload_includes_gcp_project_and_auth_method(self):
        store = agy.empty_store()
        store["accounts"]["a1"] = fake_account("a1", "one@example.com")
        gcp = fake_account("a2", "one@example.com")
        gcp["auth_method"] = "gcp"
        gcp["project_id"] = "proj-x"
        gcp["credential"]["auth_method"] = "gcp"
        gcp["credential"]["project_id"] = "proj-x"
        gcp["credential"]["region"] = "us"
        store["accounts"]["a2"] = gcp
        payload = agy.state_payload(store)
        rows = {a["id"]: a for a in payload["accounts"]}
        self.assertEqual(rows["a1"]["gcp_project"], "")
        self.assertEqual(rows["a1"]["auth_method"], "consumer")
        self.assertEqual(rows["a2"]["gcp_project"], "proj-x")
        self.assertEqual(rows["a2"]["auth_method"], "gcp")


if __name__ == "__main__":
    unittest.main()
