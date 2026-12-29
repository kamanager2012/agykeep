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
from agykeep import accounts, conversations, crypto, credentials, netcheck, state, vault  # noqa: E402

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


def fake_gcp_account(aid: str = "g1", email: str = "g1@example.com",
                     project: str = "proj-gcp", region: str = "us") -> dict:
    acct = fake_account(aid, email)
    acct["auth_method"] = "gcp"
    acct["project_id"] = project
    acct["credential"].update({"auth_method": "gcp", "project_id": project, "region": region})
    return acct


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


class SwitchPreviewApiTest(WebToolsBase):
    def _set_settings(self, **updates):
        store = agy.get_store()
        store["settings"] = updates
        agy.save_store(store)

    def test_preview_is_guarded_read_only_and_targets_normalized(self):
        status, _, _ = self.request("GET", "/api/switch/preview?id=a1&target=all", token=None)
        self.assertEqual(status, 401)
        status, _, _ = self.request("GET", "/api/switch/preview")
        self.assertEqual(status, 400)
        status, _, _ = self.request("GET", "/api/switch/preview?id=missing")
        self.assertEqual(status, 400)
        status, _, _ = self.request("GET", "/api/switch/preview?id=a1&target=bogus")
        self.assertEqual(status, 400)

        # 桌面端目录存在，用于只读计划；settings.json 含残留与其余键，预览不得改动任何文件
        desktop = Path(os.environ["AGY_DESKTOP_HOME"])
        desktop.mkdir(parents=True)
        (desktop / "app_storage.json").write_text('{"old": true}', "utf-8")
        (desktop / "credential-user-scope").write_text("scope", "utf-8")
        settings_path = state.CLI_DIR / "settings.json"
        original_settings = json.dumps({
            "keep": {"x": 1}, "modelProvider": "gemini",
            "gcp": {"project": "old-proj", "location": "global"}}, indent=2)
        settings_path.write_text(original_settings, "utf-8")
        self._set_settings(desktop_sync=True, full_sync=True, keyring=False,
                           restart_after_switch=False)
        before_store = state.STORE_PATH.read_bytes()
        before_settings = settings_path.read_bytes()

        status, data, _ = self.request("GET", "/api/switch/preview?id=a1")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["account"]["id"], "a1")
        self.assertEqual(data["account"]["gcp_project"], "")
        self.assertEqual(data["account"]["auth_method"], "consumer")
        self.assertEqual(data["targets"], ["cli", "desktop", "ide"])
        self.assertFalse(data["restart"])
        self.assertTrue(data["desktop"]["available"])
        self.assertEqual(data["desktop"]["scope_files"], [str(desktop / "credential-user-scope")])
        self.assertEqual(data["settings"]["action"], "removed")
        self.assertTrue(data["settings"]["model_provider_removed"])
        self.assertEqual(data["settings"]["before"]["other_keys"], 1)
        self.assertEqual(data["settings"]["after"]["gcp"], None)
        self.assertEqual(data["settings"]["after"]["model_provider"], "")
        self.assertEqual(data["snapshot"]["keep"], 30)
        self.assertEqual(data["snapshot"]["count"], 0)
        self.assertTrue(data["snapshot"]["will_create"])
        self.assertEqual(data["preflight"]["targets"], ["cli", "desktop", "ide"])
        self.assertTrue(data["preflight"]["ok"])

        # 显式 target 覆盖设置；目标归一为有序列表
        for target, expected in (("cli", ["cli"]), ("desktop", ["cli", "desktop"]),
                                 ("ide", ["cli", "ide"]), ("all", ["cli", "desktop", "ide"])):
            with self.subTest(target=target):
                status, data, _ = self.request(
                    "GET", "/api/switch/preview?id=a1&target=" + target)
                self.assertEqual(status, 200)
                self.assertEqual(data["targets"], expected)

        self.assertEqual(state.STORE_PATH.read_bytes(), before_store)
        self.assertEqual(settings_path.read_bytes(), before_settings)
        self.assertFalse(vault.snapshot_dir().exists())
        self.assertFalse(vault.snapshot_key_path().exists())
        self.assertTrue((desktop / "credential-user-scope").exists())
        self.assertEqual((desktop / "app_storage.json").read_text("utf-8"), '{"old": true}')

    def test_preview_gcp_target_settings_and_restart_flag(self):
        store = agy.get_store()
        store["accounts"]["g1"] = fake_gcp_account("g1", "g1@example.com", "proj-new", "us")
        store["settings"] = {"keyring": False, "restart_after_switch": True,
                             "desktop_sync": False, "full_sync": False}
        agy.save_store(store)
        settings_path = state.CLI_DIR / "settings.json"
        settings_path.write_text(json.dumps({
            "keep": True, "modelProvider": "gemini",
            "gcp": {"project": "old", "location": "global"}}), "utf-8")
        before = settings_path.read_bytes()
        credentials.agy_pids = lambda: [4321]

        status, data, _ = self.request(
            "GET", "/api/switch/preview?id=g1&target=cli&restart=1")
        self.assertEqual(status, 200)
        self.assertEqual(data["account"]["auth_method"], "gcp")
        self.assertEqual(data["account"]["gcp_project"], "proj-new")
        self.assertTrue(data["restart"])
        self.assertEqual(data["settings"]["action"], "set")
        self.assertEqual(data["settings"]["after"]["gcp"],
                         {"project": "proj-new", "location": "us"})
        self.assertTrue(data["settings"]["model_provider_removed"])
        checks = {c["id"]: c for c in data["preflight"]["checks"]}
        self.assertTrue(checks["running"]["ok"])
        self.assertIn("重启", checks["running"]["detail"])
        self.assertEqual(settings_path.read_bytes(), before)

        # 未显式传 restart 时跟随设置；restart=0 覆盖设置
        status, data, _ = self.request("GET", "/api/switch/preview?id=g1&target=cli")
        self.assertEqual(status, 200)
        self.assertTrue(data["restart"])
        status, data, _ = self.request("GET", "/api/switch/preview?id=g1&target=cli&restart=0")
        self.assertEqual(status, 200)
        self.assertFalse(data["restart"])
        checks = {c["id"]: c for c in data["preflight"]["checks"]}
        self.assertFalse(checks["running"]["ok"])
        self.assertEqual(checks["running"]["level"], "warn")


class SwitchApiV2Test(WebToolsBase):
    def setUp(self):
        super().setUp()
        store = agy.get_store()
        store["accounts"]["a2"] = fake_account("a2", "a2@example.com")
        agy.save_store(store)

    def _set_settings(self, **updates):
        store = agy.get_store()
        store["settings"] = updates
        agy.save_store(store)

    def test_explicit_all_switch_returns_full_sanitized_result(self):
        desktop = Path(os.environ["AGY_DESKTOP_HOME"])
        desktop.mkdir(parents=True)
        storage = desktop / "app_storage.json"
        storage.write_text(json.dumps({"old": {"x": 1}}), "utf-8")
        scope = desktop / "credential-user-scope"
        scope.write_text("scope", "utf-8")
        settings_path = state.CLI_DIR / "settings.json"
        settings_path.write_text(json.dumps({
            "keep": {"secret": "do-not-leak-in-response"},
            "modelProvider": "gemini",
            "gcp": {"project": "old-proj", "location": "global"}}), "utf-8")
        self._set_settings(desktop_sync=False, full_sync=False, keyring=False,
                           restart_after_switch=False)

        status, data, raw = self.request(
            "POST", "/api/switch", {"id": "a2", "target": "all"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["id"], "a2")
        self.assertEqual(data["email"], "a2@example.com")
        self.assertTrue(data["verified"])
        self.assertEqual(data["active"], "a2")
        self.assertEqual(data["targets"], ["cli", "desktop", "ide"])
        self.assertTrue(Path(data["snapshot"]).is_file())
        self.assertEqual(Path(data["snapshot"]).suffix, ".enc")
        self.assertEqual(data["snapshot_error"], "")
        self.assertEqual(len(data["ide_files"]), 3)
        self.assertGreaterEqual(len(data["files"]), 4)
        self.assertTrue(data["desktop"]["available"])
        self.assertEqual(data["desktop"]["storage_updated"], [str(storage)])
        self.assertEqual(data["desktop"]["removed_scope"], [str(scope)])
        self.assertEqual(data["desktop"]["errors"], [])
        self.assertEqual(data["settings"]["action"], "removed")
        self.assertTrue(data["settings"]["model_provider_removed"])
        self.assertEqual(data["settings"]["after"]["gcp"], None)
        self.assertEqual(data["label"], "a2@example.com")
        for secret in ("rt-secret-a1", "rt-secret-a2", "at-a1", "at-a2",
                       "do-not-leak-in-response", "refresh_token", "access_token"):
            self.assertNotIn(secret.encode(), raw)

        self.assertFalse(scope.exists())
        updated = json.loads(storage.read_text("utf-8"))
        self.assertEqual(updated["agy.onboarding.lastLoginUsername"], "a2@example.com")
        self.assertEqual(updated["agy.onboarding.lastLoginIsGcpTos"], "false")
        self.assertEqual(updated["old"], {"x": 1})
        self.assertEqual(json.loads(settings_path.read_text("utf-8")),
                         {"keep": {"secret": "do-not-leak-in-response"}})
        self.assertEqual(agy.get_store()["active"], "a2")
        self.assertEqual(agy.read_live_credential()["id_token_email"], "a2@example.com")
        self.assertEqual(len(vault.list_snapshots()), 1)

    def test_explicit_targets_ignore_sync_settings_unless_full_sync_is_explicit(self):
        self._set_settings(desktop_sync=True, full_sync=True, keyring=False,
                           restart_after_switch=False)
        desktop = Path(os.environ["AGY_DESKTOP_HOME"])
        desktop.mkdir(parents=True)
        storage = desktop / "app_storage.json"
        storage.write_text(json.dumps({"keep": 1}), "utf-8")
        scope = desktop / "credential-user-scope"
        scope.write_text("scope", "utf-8")

        status, data, _ = self.request(
            "POST", "/api/switch", {"id": "a2", "targets": ["cli"]})
        self.assertEqual(status, 200)
        self.assertEqual(data["targets"], ["cli"])
        self.assertIsNone(data["desktop"])
        self.assertEqual(data["ide_files"], [])
        self.assertTrue(scope.exists())
        self.assertEqual(json.loads(storage.read_text("utf-8")), {"keep": 1})
        self.assertFalse(state.JETSKI_TOKEN_PATH.exists())
        self.assertIn(data["settings"]["action"], ("none", "cleaned"))

        # 显式 targets + 显式 full_sync：只额外叠加 IDE，不会叠加设置里的 desktop_sync
        status, data, _ = self.request(
            "POST", "/api/switch", {"id": "a1", "targets": ["cli"], "full_sync": True})
        self.assertEqual(status, 200)
        self.assertEqual(data["targets"], ["cli", "ide"])
        self.assertIsNone(data["desktop"])
        self.assertEqual(len(data["ide_files"]), 3)
        self.assertTrue(scope.exists())
        self.assertEqual(json.loads(storage.read_text("utf-8")), {"keep": 1})

    def test_default_switch_follows_settings_and_omitted_restart(self):
        self._set_settings(desktop_sync=True, full_sync=True, keyring=False,
                           restart_after_switch=True)
        desktop = Path(os.environ["AGY_DESKTOP_HOME"])
        desktop.mkdir(parents=True)
        storage = desktop / "app_storage.json"
        storage.write_text("{}", "utf-8")
        scope = desktop / "credential-user-scope"
        scope.write_text("scope", "utf-8")
        fake_rr = {"killed": 1, "respawned": [], "failed": [], "total": 1, "terminal": {}}
        with mock.patch.object(credentials, "restart_agy_sessions",
                               return_value=fake_rr) as restarted:
            status, data, _ = self.request("POST", "/api/switch", {"id": "a2"})
        self.assertEqual(status, 200)
        self.assertEqual(data["targets"], ["cli", "desktop", "ide"])
        self.assertEqual(len(data["ide_files"]), 3)
        self.assertTrue(data["desktop"]["available"])
        self.assertEqual(data["restarted"]["killed"], 1)
        restarted.assert_called_once_with(conversation="")
        self.assertFalse(scope.exists())

    def test_switch_rejects_bad_target_types_without_side_effects(self):
        before_store = state.STORE_PATH.read_bytes()
        before_live = state.LIVE_TOKEN.read_bytes()
        cases = (
            {"id": "a2", "targets": "all"},
            {"id": "a2", "target": 123},
            {"id": "a2", "targets": ["bogus"]},
            {"id": "a2", "target": "bogus"},
        )
        for body in cases:
            with self.subTest(body=body):
                status, data, _ = self.request("POST", "/api/switch", body)
                self.assertEqual(status, 400)
                self.assertIn("error", data)
        status, _, _ = self.request("POST", "/api/switch", {"id": "a2"}, token=None)
        self.assertEqual(status, 401)
        self.assertEqual(state.STORE_PATH.read_bytes(), before_store)
        self.assertEqual(state.LIVE_TOKEN.read_bytes(), before_live)
        self.assertFalse(vault.snapshot_dir().exists())

    def test_gcp_switch_writes_and_cleans_settings_json(self):
        store = agy.get_store()
        store["accounts"]["g1"] = fake_gcp_account("g1", "g1@example.com", "proj-new", "us")
        store["settings"] = {"keyring": False, "restart_after_switch": False}
        agy.save_store(store)
        settings_path = state.CLI_DIR / "settings.json"
        settings_path.write_text(json.dumps({
            "model": "keep-me", "modelProvider": "gemini",
            "gcp": {"project": "old", "location": "global"}}), "utf-8")

        status, data, raw = self.request(
            "POST", "/api/switch", {"id": "g1", "targets": ["cli"]})
        self.assertEqual(status, 200)
        self.assertEqual(data["settings"]["action"], "set")
        self.assertTrue(data["settings"]["model_provider_removed"])
        self.assertEqual(data["settings"]["after"]["gcp"],
                         {"project": "proj-new", "location": "us"})
        self.assertEqual(data["settings"]["after"]["model_provider"], "")
        self.assertNotIn(b"rt-secret", raw)
        self.assertEqual(json.loads(settings_path.read_text("utf-8")), {
            "model": "keep-me", "gcp": {"project": "proj-new", "location": "us"}})
        self.assertEqual(agy.read_live_credential()["project_id"], "proj-new")

        status, data, _ = self.request(
            "POST", "/api/switch", {"id": "a1", "targets": ["cli"]})
        self.assertEqual(status, 200)
        self.assertEqual(data["settings"]["action"], "removed")
        self.assertFalse(data["settings"]["gcp_set"])
        self.assertEqual(json.loads(settings_path.read_text("utf-8")), {"model": "keep-me"})


class GcpStatusApiTest(WebToolsBase):
    def test_gcp_status_live_settings_target_and_plan_are_read_only(self):
        status, _, _ = self.request("GET", "/api/gcp/status", token=None)
        self.assertEqual(status, 401)
        store = agy.get_store()
        store["accounts"]["g1"] = fake_gcp_account("g1", "g1@example.com", "proj-new", "us")
        agy.save_store(store)
        settings_path = state.CLI_DIR / "settings.json"
        settings_path.write_text(json.dumps({
            "keep": {"x": 1}, "modelProvider": "gemini",
            "gcp": {"project": "old", "location": "global"}}), "utf-8")
        before = settings_path.read_bytes()

        status, data, _ = self.request("GET", "/api/gcp/status")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["live"]["email"], "a1@example.com")
        self.assertEqual(data["live"]["auth_method"], "consumer")
        self.assertTrue(data["settings"]["exists"])
        self.assertEqual(data["settings"]["path"], str(settings_path))
        self.assertEqual(data["settings"]["gcp"], {"project": "old", "location": "global"})
        self.assertEqual(data["settings"]["model_provider"], "gemini")
        self.assertTrue(data["settings"]["model_provider_conflict"])
        self.assertEqual(data["settings"]["other_keys"], 1)
        self.assertIsNone(data["target"])
        self.assertIsNone(data["plan"])

        status, data, _ = self.request("GET", "/api/gcp/status?id=g1")
        self.assertEqual(status, 200)
        self.assertEqual(data["target"]["id"], "g1")
        self.assertEqual(data["target"]["auth_method"], "gcp")
        self.assertEqual(data["target"]["gcp_project"], "proj-new")
        self.assertEqual(data["plan"]["action"], "set")
        self.assertEqual(data["plan"]["after"]["gcp"],
                         {"project": "proj-new", "location": "us"})
        self.assertTrue(data["plan"]["model_provider_removed"])
        self.assertEqual(settings_path.read_bytes(), before)

        status, data, _ = self.request("GET", "/api/gcp/status?account=g1")
        self.assertEqual(status, 200)
        self.assertEqual(data["target"]["id"], "g1")
        status, data, _ = self.request("GET", "/api/gcp/status?id=missing")
        self.assertEqual(status, 400)
        self.assertIn("error", data)

        settings_path.unlink()
        status, data, _ = self.request("GET", "/api/gcp/status")
        self.assertEqual(status, 200)
        self.assertFalse(data["settings"]["exists"])
        self.assertIsNone(data["settings"]["gcp"])
        self.assertEqual(data["settings"]["error"], "")


class BackupManageApiTest(WebToolsBase):
    def _make_backup(self, encrypt=False, passphrase=None):
        body = {"encrypt": encrypt}
        if passphrase is not None:
            body["passphrase"] = passphrase
        status, data, raw = self.request("POST", "/api/backup", body)
        self.assertEqual(status, 200)
        if passphrase:
            self.assertNotIn(passphrase.encode(), raw)
        return data

    def _touch_backup(self, name, content=b"data", mtime=None, mode="wb"):
        state.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        path = state.BACKUP_DIR / name
        with open(path, mode) as fh:
            fh.write(content)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_backup_list_filters_and_guards(self):
        status, _, _ = self.request("GET", "/api/backups", token=None)
        self.assertEqual(status, 401)
        plain = self._make_backup(encrypt=False)
        enc = self._make_backup(encrypt=True, passphrase="pw-list-secret")
        state.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        (state.BACKUP_DIR / ".hidden.tar.gz").write_bytes(b"x")
        (state.BACKUP_DIR / "note.txt").write_bytes(b"x")
        (state.BACKUP_DIR / "other.tar.gz.bak").write_bytes(b"x")
        (state.BACKUP_DIR / "dir.tar.gz").mkdir()
        link = state.BACKUP_DIR / "link.tar.gz"
        link.symlink_to(state.BACKUP_DIR / plain["name"])

        status, data, raw = self.request("GET", "/api/backups")
        self.assertEqual(status, 200)
        self.assertEqual(data["dir"], str(state.BACKUP_DIR))
        self.assertEqual(data["keep"], 10)
        names = [row["name"] for row in data["backups"]]
        self.assertIn(plain["name"], names)
        self.assertIn(enc["name"], names)
        self.assertNotIn(".hidden.tar.gz", names)
        self.assertNotIn("note.txt", names)
        self.assertNotIn("other.tar.gz.bak", names)
        self.assertNotIn("dir.tar.gz", names)
        self.assertNotIn("link.tar.gz", names)
        rows = {row["name"]: row for row in data["backups"]}
        self.assertFalse(rows[plain["name"]]["encrypted"])
        self.assertTrue(rows[enc["name"]]["encrypted"])
        self.assertFalse(rows[plain["name"]]["safety"])
        for row in data["backups"]:
            self.assertEqual(set(row), {"name", "path", "size", "modified", "encrypted", "safety"})
            self.assertEqual(row["path"], str(state.BACKUP_DIR / row["name"]))
        self.assertNotIn(b"pw-list-secret", raw)

    def test_restore_validation_plain_and_encrypted_with_safety_backup(self):
        plain = self._make_backup(encrypt=False)
        plain_path = Path(plain["path"])
        encrypted = self._make_backup(encrypt=True, passphrase="pw-restore-secret")
        enc_name = encrypted["name"]
        enc_path = Path(encrypted["path"])

        # 修改当前 store，便于验证恢复真的覆盖
        store = agy.get_store()
        store["accounts"]["a2"] = fake_account("a2", "a2@example.com")
        store["active"] = "a2"
        agy.save_store(store)
        before_restore = state.STORE_PATH.read_bytes()

        # 路径/文件名/符号链接/缺失/force 校验
        outside = Path(self.tmp.name) / "outside.tar.gz"
        outside.write_bytes(plain_path.read_bytes())
        bad_bodies = (
            ({"name": "../outside.tar.gz", "force": True}, 400),
            ({"name": str(outside), "force": True}, 400),
            ({"name": "..\\\\outside.tar.gz", "force": True}, 400),
            ({"name": ".hidden.tar.gz", "force": True}, 400),
            ({"name": "missing.tar.gz", "force": True}, 404),
            ({"name": plain["name"]}, 400),
            ({"name": plain["name"], "force": False}, 400),
            ({"name": plain["name"], "force": True, "passphrase": "unused"}, 400),
            ({"name": enc_name, "force": True}, 400),
            ({"name": enc_name, "force": True, "passphrase": ""}, 400),
            ({"name": enc_name, "force": True, "passphrase": 123}, 400),
            ({"name": enc_name, "force": True, "passphrase": "x" * 1025}, 400),
        )
        for body, expected in bad_bodies:
            with self.subTest(body={k: (v if k != "passphrase" or not isinstance(v, str) else len(v))
                                    for k, v in body.items()}):
                status, data, raw = self.request("POST", "/api/backups/restore", body)
                self.assertEqual(status, expected)
                self.assertIn("error", data)
                if isinstance(body.get("passphrase"), str) and body["passphrase"]:
                    self.assertNotIn(body["passphrase"].encode(), raw)
        # 符号链接（即使指向备份目录内的合法文件）必须拒绝
        link = state.BACKUP_DIR / "link-inside.tar.gz"
        link.symlink_to(plain_path)
        status, data, _ = self.request(
            "POST", "/api/backups/restore", {"name": link.name, "force": True})
        self.assertEqual(status, 404)
        self.assertIn("error", data)
        link.unlink()

        # 内容与扩展名不匹配
        fake_enc = self._touch_backup("fake.tar.gz.enc", b"not-an-envelope")
        status, data, _ = self.request(
            "POST", "/api/backups/restore",
            {"name": fake_enc.name, "force": True, "passphrase": "pw"})
        self.assertEqual(status, 400)
        status, data, _ = self.request(
            "POST", "/api/backups/restore", {"name": fake_enc.name, "force": True})
        self.assertEqual(status, 400)
        fake_enc.unlink()
        fake_plain = self._touch_backup("fake-plain.tar.gz", enc_path.read_bytes())
        status, data, raw = self.request(
            "POST", "/api/backups/restore", {"name": fake_plain.name, "force": True})
        self.assertEqual(status, 400)
        self.assertNotIn(b"pw-restore-secret", raw)
        fake_plain.unlink()

        status, _, _ = self.request(
            "POST", "/api/backups/restore",
            {"name": plain["name"], "force": True}, token=None)
        self.assertEqual(status, 401)
        self.assertEqual(state.STORE_PATH.read_bytes(), before_restore)

    def test_encrypted_restore_uses_memory_passphrase_and_writes_safety_backup(self):
        encrypted = self._make_backup(encrypt=True, passphrase="pw-restore-secret")
        plain = self._make_backup(encrypt=False)
        store = agy.get_store()
        store["accounts"]["a2"] = fake_account("a2", "a2@example.com")
        store["active"] = "a2"
        agy.save_store(store)
        before_count = len(accounts.list_backups())

        # 错口令：400，不产生安全备份，不改当前账号库
        status, data, raw = self.request(
            "POST", "/api/backups/restore",
            {"name": encrypted["name"], "force": True, "passphrase": "wrong-passphrase"})
        self.assertEqual(status, 400)
        self.assertIn("error", data)
        self.assertNotIn(b"wrong-passphrase", raw)
        self.assertEqual(agy.get_store()["active"], "a2")
        self.assertEqual(len(accounts.list_backups()), before_count)

        # 正确口令：内存传递，不落响应/审计日志；恢复前自动安全备份
        with mock.patch.object(conversations, "audit_log",
                               wraps=conversations.audit_log) as audit:
            status, data, raw = self.request(
                "POST", "/api/backups/restore",
                {"name": encrypted["name"], "force": True, "passphrase": "pw-restore-secret"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(data["encrypted"])
        self.assertEqual(data["name"], encrypted["name"])
        self.assertEqual(data["restored"], ["accounts.json"])
        self.assertNotIn(b"pw-restore-secret", raw)
        safety = Path(data["safety_backup"])
        self.assertTrue(safety.is_file())
        self.assertTrue(safety.name.startswith("pre-restore-"))
        self.assertTrue(safety.name.endswith(".tar.gz"))
        self.assertEqual(oct(safety.stat().st_mode & 0o777), "0o600")
        restored = agy.get_store()
        self.assertEqual(set(restored["accounts"]), {"a1"})
        self.assertEqual(restored["active"], "a1")
        # 审计只记 name / encrypted，不出现口令
        audit_calls = [c for c in audit.call_args_list if c.args and c.args[0] == "backup_restore"]
        self.assertTrue(audit_calls)
        for call in audit.call_args_list:
            self.assertNotIn("pw-restore-secret", repr(call))
            if call.args and call.args[0] == "backup_restore":
                self.assertEqual(set(call.kwargs), {"name", "encrypted"})
                self.assertEqual(call.kwargs, {"name": encrypted["name"], "encrypted": True})
        listed = {row["name"]: row for row in accounts.list_backups()}
        self.assertIn(safety.name, listed)
        self.assertTrue(listed[safety.name]["safety"])
        self.assertTrue(listed[safety.name]["encrypted"] is False)
        self.assertIn(plain["name"], listed)

        # 明文备份恢复（无需口令）同样生成安全备份
        store = agy.get_store()
        store["accounts"]["a3"] = fake_account("a3", "a3@example.com")
        store["active"] = "a3"
        agy.save_store(store)
        status, data, raw = self.request(
            "POST", "/api/backups/restore", {"name": plain["name"], "force": True})
        self.assertEqual(status, 200)
        self.assertFalse(data["encrypted"])
        self.assertTrue(Path(data["safety_backup"]).is_file())
        # 明文备份也是最初只含 a1 的版本，恢复后回到 a1
        self.assertEqual(agy.get_store()["active"], "a1")
        self.assertEqual(set(agy.get_store()["accounts"]), {"a1"})

    def test_prune_keeps_newest_valid_backups_only(self):
        status, _, _ = self.request("POST", "/api/backups/prune", {"keep": 1}, token=None)
        self.assertEqual(status, 401)
        state.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        base_time = 1_700_000_000
        valid = []
        for idx in range(5):
            name = ("pre-restore-2026010%d-000000.tar.gz" % idx) if idx == 0 else \
                   ("agykeep-2026010%d-000000.%s" % (idx, "tar.gz.enc" if idx % 2 else "tar.gz"))
            path = self._touch_backup(name, ("v%d" % idx).encode(), base_time + idx * 10)
            valid.append((name, base_time + idx * 10, path))
        unrelated = self._touch_backup("unrelated.txt", b"keep", base_time + 999)
        hidden = self._touch_backup(".hidden.tar.gz", b"keep", base_time + 999)
        link_target = self._touch_backup("target-without-ext", b"keep", base_time + 1)
        link = state.BACKUP_DIR / "link.tar.gz"
        link.symlink_to(link_target)

        for bad in ({"keep": 0}, {"keep": -1}, {"keep": 1001}, {"keep": True},
                    {"keep": "2"}, {"keep": 1.5}):
            with self.subTest(keep=bad):
                status, data, _ = self.request("POST", "/api/backups/prune", bad)
                self.assertEqual(status, 400)
                self.assertIn("error", data)

        status, data, raw = self.request("POST", "/api/backups/prune", {"keep": 2})
        self.assertEqual(status, 200)
        self.assertEqual(data["deleted"], 3)
        kept = [row["name"] for row in data["backups"]]
        self.assertEqual(set(kept), {valid[3][0], valid[4][0]})
        self.assertEqual(len(data["backups"]), 2)
        self.assertTrue(valid[0][2].exists() is False)
        self.assertTrue(valid[2][2].exists() is False)
        self.assertTrue(valid[3][2].exists() and valid[4][2].exists())
        self.assertTrue(unrelated.exists() and hidden.exists() and link.is_symlink())
        self.assertTrue(link_target.exists())

        status, data, _ = self.request("POST", "/api/backups/prune", {"keep": 1})
        self.assertEqual(status, 200)
        self.assertEqual(data["deleted"], 1)
        self.assertEqual([row["name"] for row in data["backups"]], [valid[4][0]])

    def test_default_prune_keep_ten(self):
        state.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        for idx in range(12):
            self._touch_backup("agykeep-20260101-0000%02d.tar.gz" % idx, b"x",
                               1_700_000_000 + idx)
        status, data, _ = self.request("POST", "/api/backups/prune", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["deleted"], 2)
        self.assertEqual(len(data["backups"]), 10)


class GcpImportNoticeApiTest(WebToolsBase):
    def _gcp_cred(self, email="gimport@example.com", project="proj-import", region="us"):
        return {
            "auth_method": "gcp", "project_id": project, "region": region,
            "id_token_email": email,
            "token": {"access_token": "at-" + project, "refresh_token": "rt-" + project,
                      "token_type": "Bearer", "expiry": "2035-01-01T00:00:00Z"},
        }

    def test_full_import_dry_run_merge_reports_gcp_accounts(self):
        payload = {
            "format": "agykeep", "version": 1, "creds": True, "settings": {},
            "accounts": [{
                "id": "gimport", "email": "gimport@example.com",
                "credential": self._gcp_cred(),
            }],
        }
        body = {"kind": "full", "json": json.dumps(payload), "mode": "merge"}
        before = state.STORE_PATH.read_bytes()
        status, data, raw = self.request("POST", "/api/import/apply", dict(body, dry_run=True))
        self.assertEqual(status, 200)
        self.assertEqual(data["gcp_accounts"],
                         [{"email": "gimport@example.com", "project": "proj-import"}])
        self.assertEqual(state.STORE_PATH.read_bytes(), before)
        self.assertNotIn(b"rt-proj-import", raw)

        status, data, raw = self.request("POST", "/api/import/apply", body)
        self.assertEqual(status, 200)
        self.assertEqual(data["gcp_accounts"],
                         [{"email": "gimport@example.com", "project": "proj-import"}])
        self.assertTrue(data["added"])
        account = next(a for a in agy.get_store()["accounts"].values()
                       if a.get("email") == "gimport@example.com")
        self.assertEqual(accounts.account_project(account), "proj-import")
        self.assertNotIn(b"rt-proj-import", raw)

    def test_batch_and_live_import_report_gcp_accounts(self):
        items = [
            self._gcp_cred("batch@example.com", "proj-batch", "eu"),
            {"id_token_email": "consumer@example.com", "project_id": "ignored-quota-project",
             "token": {"access_token": "at-c", "refresh_token": "rt-c",
                       "token_type": "Bearer", "expiry": "2035-01-01T00:00:00Z"}},
        ]
        status, data, raw = self.request(
            "POST", "/api/import/apply", {"kind": "batch", "json": json.dumps(items)})
        self.assertEqual(status, 200)
        self.assertEqual(set(data["added"]), {"batch@example.com", "consumer@example.com"})
        self.assertEqual(data["gcp_accounts"],
                         [{"email": "batch@example.com", "project": "proj-batch"}])
        self.assertNotIn(b"rt-proj-batch", raw)
        self.assertNotIn(b"rt-c", raw)

        # live 导入：按导入后的账号库识别 GCP 邮箱
        state.LIVE_TOKEN.write_text(json.dumps(
            self._gcp_cred("livegcp@example.com", "proj-live", "global")), "utf-8")
        status, data, _ = self.request("POST", "/api/import/apply", {"kind": "live"})
        self.assertEqual(status, 200)
        self.assertIn("livegcp@example.com", data["added"])
        self.assertEqual(data["gcp_accounts"],
                         [{"email": "livegcp@example.com", "project": "proj-live"}])

    def test_add_poll_ok_includes_gcp_fields(self):
        class FakeFlow:
            listener_ok = True
            created = 0.0

            def __init__(self):
                self.forgotten = False

            def poll(self):
                return "ok", {
                    "auth_method": "gcp", "project_id": "proj-poll", "region": "us",
                    "id_token_email": "poll@example.com",
                    "token": {"access_token": "at-poll", "refresh_token": "rt-poll",
                              "token_type": "Bearer", "expiry": "2035-01-01T00:00:00Z"},
                }

            def forget(self):
                self.forgotten = True

        flow = FakeFlow()
        with mock.patch.dict(agy.UIHandler.flows, {"f-poll": flow}, clear=False):
            status, data, raw = self.request("GET", "/api/add/poll?flow=f-poll")
            self.assertEqual(status, 200)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["email"], "poll@example.com")
            self.assertEqual(data["gcp_project"], "proj-poll")
            self.assertEqual(data["auth_method"], "gcp")
            self.assertTrue(flow.forgotten)
            self.assertNotIn(b"rt-poll", raw)
            acct = agy.get_store()["accounts"][data["id"]]
            self.assertEqual(accounts.account_project(acct), "proj-poll")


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


class ConversationExportApiTest(WebToolsBase):
    def _raw_get(self, path: str, token: str | None = TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {}
            if token is not None:
                headers[agy.TOKEN_HEADER] = token
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def test_conversation_export_returns_markdown_attachment(self):
        cid = "11111111-2222-3333-4444-555555555555"
        data = {"ok": True, "id": cid, "title": "Demo", "messages": [{"idx": 0}]}
        with mock.patch.object(conversations, "read_conversation_all", return_value=data) as read_all, \
             mock.patch.object(conversations, "conversation_markdown", return_value="# Demo\n") as md, \
             mock.patch.object(conversations, "audit_log") as audit:
            status, headers, raw = self._raw_get(
                "/api/conversation/export?id=%s&lang=en" % cid)
        self.assertEqual(status, 200)
        self.assertEqual(raw.decode("utf-8"), "# Demo\n")
        self.assertIn("text/markdown", headers.get("Content-Type", ""))
        self.assertIn('attachment; filename="agykeep-conversation-11111111.md"',
                      headers.get("Content-Disposition", ""))
        read_all.assert_called_once_with(cid)
        md.assert_called_once_with(data, lang="en")
        self.assertEqual(audit.call_args[0][0], "conversation_export")

    def test_conversation_export_validation_and_auth(self):
        status, data, _ = self.request("GET", "/api/conversation/export")
        self.assertEqual(status, 400)
        with mock.patch.object(conversations, "read_conversation_all",
                               return_value={"ok": False, "error": "missing"}):
            status, data, _ = self.request("GET", "/api/conversation/export?id=no-such")
        self.assertEqual(status, 404)
        status, _headers, _raw = self._raw_get("/api/conversation/export?id=no-such", token=None)
        self.assertEqual(status, 401)


class StateLiveReadTest(WebToolsBase):
    def test_state_reads_live_credential_only_once_per_poll(self):
        with mock.patch.object(accounts, "read_live_credential",
                               wraps=accounts.read_live_credential) as spy:
            status, data, _ = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(data["live"]["email"], "a1@example.com")
        self.assertEqual(spy.call_count, 1)

    def test_state_reads_missing_live_credential_only_once_per_poll(self):
        state.LIVE_TOKEN.unlink()
        with mock.patch.object(accounts, "read_live_credential",
                               wraps=accounts.read_live_credential) as spy:
            status, data, _ = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertFalse(data["live"]["known"])
        self.assertEqual(spy.call_count, 1)


if __name__ == "__main__":
    unittest.main()
