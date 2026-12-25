#!/usr/bin/env python3
"""预检、--target 同步（桌面端/IDE 兼容文件/GCP settings）与 use --json 回归。"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402
from agykeep import accounts, cli, credentials, preflight, state, targets, vault  # noqa: E402


def _cred(email: str, rt: str, *, sub: str = "", auth_method: str = "consumer",
          project: str = "", region: str = "") -> dict:
    cred = {
        "auth_method": auth_method,
        "id_token_email": email,
        "token": {"access_token": "at-" + rt, "refresh_token": rt,
                  "token_type": "Bearer", "expiry": "2035-01-01T00:00:00Z"},
    }
    if sub:
        import base64
        payload = base64.urlsafe_b64encode(json.dumps(
            {"sub": sub, "email": email, "name": email.split("@")[0]}).encode()).decode().rstrip("=")
        cred["id_token"] = "e30." + payload + ".sig"
    if project:
        cred["project_id"] = project
    if region:
        cred["region"] = region
    return cred


class TargetsCase(unittest.TestCase):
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
        state.CLI_DIR.mkdir(parents=True, exist_ok=True)
        state.LIVE_TOKEN = state.CLI_DIR / state.LEGACY_TOKEN_NAME
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        self._saved_env = {k: os.environ.get(k) for k in
                           ("AGY_DESKTOP_HOME", "XDG_CONFIG_HOME", "AGYKEEP_PASSPHRASE")}
        self.desktop = self.root / "desktop-antigravity"
        os.environ["AGY_DESKTOP_HOME"] = str(self.desktop)
        os.environ.pop("AGYKEEP_PASSPHRASE", None)
        self._pids = credentials.agy_pids
        self._ring = credentials.keyring_tool
        self._ring_read = credentials.keyring_read
        self._ring_write = credentials.keyring_write
        credentials.agy_pids = lambda: []
        credentials.keyring_tool = lambda: None
        credentials.keyring_read = lambda: None
        credentials.keyring_write = lambda cred: "skipped: test"
        self.store = agy.empty_store()
        self.store["accounts"]["a1"] = {
            "id": "a1", "email": "a1@example.com", "sub": "sub-a1",
            "credential": _cred("a1@example.com", "rt-a1", sub="sub-a1")}
        self.store["accounts"]["a2"] = {
            "id": "a2", "email": "a2@example.com", "sub": "sub-a2",
            "credential": _cred("a2@example.com", "rt-a2", sub="sub-a2")}
        self.store["active"] = "a1"
        agy.save_store(self.store)
        state.LIVE_TOKEN.write_text(json.dumps(self.store["accounts"]["a1"]["credential"]), "utf-8")

    def tearDown(self):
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

    def _switch(self, needle, **kwargs):
        defaults = dict(do_refresh=False, verbose=False, keyring=False)
        defaults.update(kwargs)
        return agy.switch_to(needle, agy.get_store(), **defaults)


class PreflightAndGuardTest(TargetsCase):
    def test_normalize_sync_targets(self):
        self.assertEqual(targets.normalize_sync_targets(None), ["cli"])
        self.assertEqual(targets.normalize_sync_targets("all"), ["cli", "desktop", "ide"])
        self.assertEqual(targets.normalize_sync_targets(["desktop"]), ["cli", "desktop"])
        self.assertEqual(targets.normalize_sync_targets(["ide", "ide"]), ["cli", "ide"])
        self.assertEqual(targets.normalize_sync_targets(None, full_sync=True), ["cli", "ide"])
        with self.assertRaises(ValueError):
            targets.normalize_sync_targets(["nope"])

    def test_disabled_account_blocked_unless_force(self):
        self.store = agy.get_store()
        self.store["accounts"]["a1"]["disabled"] = True
        self.store["accounts"]["a1"]["disabled_reason"] = "手动停用"
        agy.save_store(self.store)
        with self.assertRaises(SystemExit) as ctx:
            self._switch("a1")
        self.assertIn("已禁用", str(ctx.exception))
        self.assertEqual(agy.read_live_credential()["id_token_email"], "a1@example.com")
        res = preflight.run_preflight(agy.get_store(), agy.get_store()["accounts"]["a1"],
                                      keyring=False, include_runtime=False)
        self.assertFalse(res["ok"])
        self.assertTrue(any(c["id"] == "disabled" and not c["ok"] for c in res["checks"]))
        target = self._switch("a1", force=True)
        self.assertIn("已禁用", target.get("_switch_warning") or "")

    def test_aicode_scope_recorded_is_checked_but_missing_metadata_is_unknown(self):
        store = agy.get_store()
        self.assertEqual(accounts.credential_scope_state(store["accounts"]["a1"]["credential"]), None)
        store["accounts"]["a1"]["credential"]["scope"] = "openid email"
        store["accounts"]["a2"]["credential"]["scope"] = (
            "openid " + accounts.AICODE_SCOPE + " email")
        agy.save_store(store)
        res_unknown = preflight.run_preflight(store, store["accounts"]["a2"], keyring=False)
        by_id = {c["id"]: c for c in res_unknown["checks"]}
        self.assertTrue(by_id["aicode"]["ok"])
        res = preflight.run_preflight(store, store["accounts"]["a1"], keyring=False)
        by_id = {c["id"]: c for c in res["checks"]}
        self.assertFalse(by_id["aicode"]["ok"])
        self.assertEqual(by_id["aicode"]["level"], "error")
        with self.assertRaises(SystemExit) as ctx:
            self._switch("a1")
        self.assertIn("aicode scope", str(ctx.exception))
        target = self._switch("a1", force=True)
        self.assertIn("aicode scope", target.get("_switch_warning") or "")

    def test_preflight_warnings_and_errors(self):
        store = agy.get_store()
        target = store["accounts"]["a2"]
        target["requires_reauth"] = True
        target["reauth_reason"] = "refresh_token 失效"
        credentials.agy_pids = lambda: [4321]
        res = preflight.run_preflight(store, target, keyring=True, sync=False)
        self.assertFalse(res["ok"])
        by_id = {c["id"]: c for c in res["checks"]}
        self.assertFalse(by_id["reauth"]["ok"])
        self.assertFalse(by_id["running"]["ok"])
        self.assertEqual(by_id["running"]["level"], "warn")
        self.assertFalse(by_id["keyring"]["ok"])
        self.assertFalse(by_id["sync"]["ok"])
        res2 = preflight.run_preflight(store, store["accounts"]["a2"], keyring=False,
                                       restart=True, targets=["all"])
        by_id2 = {c["id"]: c for c in res2["checks"]}
        self.assertTrue(by_id2["running"]["ok"])
        self.assertIn("重启", by_id2["running"]["detail"])
        self.assertFalse(by_id2["desktop"]["ok"])  # 桌面目录不存在 → 提醒
        self.assertIn("跳过", by_id2["desktop"]["detail"])

    def test_switch_with_targets_desktop_and_ide_compat(self):
        self.desktop.mkdir(parents=True)
        (self.desktop / "app_storage.json").write_text(json.dumps(
            {"keep": {"x": 1}, "agy.onboarding.lastLoginUsername": "old@example.com"}), "utf-8")
        (self.desktop / "credential-user-scope").write_text("scope", "utf-8")
        # 预置 google_accounts.json，验证合并保留旧历史
        state.GOOGLE_ACCOUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        state.GOOGLE_ACCOUNTS_PATH.write_text(json.dumps(
            {"active": "old@example.com", "old": ["older@example.com"], "extra": True}), "utf-8")
        target = self._switch("a2", targets=["desktop", "ide"])
        extra = target["_switch_extra"]
        self.assertEqual(set(extra["desktop"]["storage_updated"]),
                         {str(self.desktop / "app_storage.json")})
        self.assertEqual(extra["desktop"]["removed_scope"], [str(self.desktop / "credential-user-scope")])
        self.assertFalse((self.desktop / "credential-user-scope").exists())
        storage = json.loads((self.desktop / "app_storage.json").read_text("utf-8"))
        self.assertEqual(storage["agy.onboarding.lastLoginUsername"], "a2@example.com")
        self.assertEqual(storage["agy.onboarding.lastLoginIsGcpTos"], "false")
        self.assertEqual(storage["keep"], {"x": 1})
        ga = json.loads(state.GOOGLE_ACCOUNTS_PATH.read_text("utf-8"))
        self.assertEqual(ga["active"], "a2@example.com")
        self.assertEqual(ga["old"], ["older@example.com", "old@example.com"])
        self.assertTrue(ga["extra"])
        self.assertEqual(set(extra["ide"]["files"]),
                         {str(state.JETSKI_TOKEN_PATH), str(state.OAUTH_CREDS_PATH),
                          str(state.GOOGLE_ACCOUNTS_PATH)})
        self.assertTrue(state.JETSKI_TOKEN_PATH.is_file())
        self.assertTrue(state.OAUTH_CREDS_PATH.is_file())
        self.assertIn("desktop", target["_switch_targets"])
        self.assertIn("ide", target["_switch_targets"])

    def test_corrupt_desktop_storage_is_skipped_not_overwritten(self):
        self.desktop.mkdir(parents=True)
        bad = self.desktop / "app_storage.json"
        bad.write_text("not-json", encoding="utf-8")
        res = targets.sync_desktop_state(agy.get_store()["accounts"]["a2"]["credential"])
        self.assertTrue(res["available"])
        self.assertEqual(res["storage_updated"], [])
        self.assertTrue(res["errors"])
        self.assertEqual(bad.read_text("utf-8"), "not-json")
        target = self._switch("a2", targets=["desktop"])
        self.assertIn("桌面端同步有警告", target.get("_switch_warning") or "")
        self.assertEqual(bad.read_text("utf-8"), "not-json")

    def test_desktop_missing_dir_is_reported_without_error(self):
        res = targets.sync_desktop_state(agy.get_store()["accounts"]["a2"]["credential"])
        self.assertFalse(res["available"])
        target = self._switch("a2", targets=["desktop"])
        self.assertFalse(target["_switch_extra"]["desktop"]["available"])
        self.assertEqual(target["id"], "a2")

    def test_consumer_account_without_gcp_block_leaves_settings_untouched(self):
        settings = state.CLI_DIR / "settings.json"
        settings.write_text(json.dumps({"model": "x"}), "utf-8")
        target = self._switch("a2")
        res = target["_switch_extra"]["settings"]
        self.assertEqual(res["action"], "none")
        self.assertEqual(json.loads(settings.read_text("utf-8")), {"model": "x"})

    def test_previous_switch_warning_is_cleared_on_next_clean_switch(self):
        self.store = agy.get_store()
        self.store["accounts"]["a2"]["_switch_warning"] = "上一次的旧警告"
        self.store["accounts"]["a2"]["_switch_extra"] = {"stale": True}
        agy.save_store(self.store)
        target = self._switch("a2")
        self.assertFalse(target.get("_switch_warning"))
        self.assertNotIn("stale", target.get("_switch_extra") or {})
        on_disk = agy.get_store()["accounts"]["a2"]
        self.assertFalse(on_disk.get("_switch_warning"))

    def test_use_json_outputs_sanitized_result_and_snapshot(self):
        settings = state.CLI_DIR / "settings.json"
        settings.write_text(json.dumps({"model": "x"}), "utf-8")
        args = SimpleNamespace(
            account="a2", best=False, no_sync=False, no_refresh=True, verify=False,
            force=False, restart=False, full_sync=False, targets=["desktop"], keyring=False,
            continue_after=False, conversation=None, switch_only=False, json=True)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.cmd_use(args)
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        data = json.loads(text)
        self.assertTrue(data["ok"])
        self.assertEqual(data["id"], "a2")
        self.assertEqual(data["active"], "a2")
        self.assertIn("cli", data["targets"])
        self.assertIn("desktop", data["targets"])
        self.assertTrue(data["snapshot"])
        self.assertNotIn("rt-a2", text)
        self.assertNotIn("at-rt-a2", text)
        self.assertNotIn("refresh_token", text)
        self.assertTrue(Path(data["snapshot"]).is_file())
        self.assertEqual(len(vault.list_snapshots()), 1)


class GcpAccountTest(TargetsCase):
    def test_gcp_settings_sync_and_restore_consumer(self):
        settings = state.CLI_DIR / "settings.json"
        settings.write_text(json.dumps({
            "model": "keep-me",
            "modelProvider": "gemini",
            "gcp": {"project": "old-proj", "location": "global", "custom": 7},
        }), "utf-8")
        store = agy.get_store()
        gcp_cred = _cred("a1@example.com", "rt-gcp", sub="sub-a1",
                         auth_method="gcp", project="proj-new", region="us")
        aid = accounts.upsert_live(store, gcp_cred, touch_active=False)
        agy.save_store(store)
        target = self._switch(aid)
        self.assertEqual(target["_switch_extra"]["settings"]["action"], "set")
        doc = json.loads(settings.read_text("utf-8"))
        self.assertEqual(doc["model"], "keep-me")
        # 对齐 agysw：modelProvider=gemini 被清理，gcp 块整体替换为 project/location
        self.assertNotIn("modelProvider", doc)
        self.assertEqual(doc["gcp"], {"project": "proj-new", "location": "us"})
        self.assertEqual(oct(settings.stat().st_mode & 0o777), "0o600")
        self.assertEqual(agy.read_live_credential()["project_id"], "proj-new")
        # 切回 consumer：清理 gcp 块但保留其他设置
        target2 = self._switch("a2")
        self.assertEqual(target2["_switch_extra"]["settings"]["action"], "removed")
        doc2 = json.loads(settings.read_text("utf-8"))
        self.assertEqual(doc2, {"model": "keep-me"})

    def test_consumer_cleans_model_provider_and_gcp_does_not_create_for_consumer(self):
        # consumer + 只有 modelProvider=gemini 残留：清理并报告 cleaned
        settings = state.CLI_DIR / "settings.json"
        settings.write_text(json.dumps({"model": "x", "modelProvider": "Gemini"}), "utf-8")
        res = targets.sync_gcp_settings(agy.get_store()["accounts"]["a2"]["credential"])
        self.assertEqual((res["action"], res["changed"]), ("cleaned", True))
        self.assertEqual(json.loads(settings.read_text("utf-8")), {"model": "x"})
        # settings.json 不存在：consumer 不创建，GCP 自动创建并写入默认 location=global
        settings.unlink()
        res2 = targets.sync_gcp_settings(agy.get_store()["accounts"]["a2"]["credential"])
        self.assertEqual((res2["action"], res2["changed"]), ("none", False))
        self.assertFalse(settings.exists())
        gcp_cred = _cred("a1@example.com", "rt-gcp", sub="sub-a1",
                         auth_method="gcp", project="proj-only")
        res3 = targets.sync_gcp_settings(gcp_cred)
        self.assertEqual(res3["action"], "set")
        self.assertEqual(json.loads(settings.read_text("utf-8")),
                         {"gcp": {"project": "proj-only", "location": "global"}})

    def test_consumer_credential_with_project_id_is_not_gcp(self):
        store = agy.empty_store()
        consumer = _cred("same@example.com", "rt-c", sub="sub-same",
                         auth_method="consumer", project="quota-proj")
        self.assertFalse(accounts.credential_is_gcp(consumer))
        self.assertEqual(accounts.credential_identity_project(consumer), "")
        aid = accounts.upsert_live(store, consumer, touch_active=False)
        self.assertEqual(aid, "sub-same")
        acct = store["accounts"][aid]
        self.assertEqual(accounts.account_project(acct), "")
        self.assertFalse(accounts.credential_is_gcp(acct["credential"]))
        # 无 auth_method 但有 project_id 的凭据也不推断为 GCP
        bare = {"token": {"refresh_token": "rt-bare"}, "id_token_email": "bare@example.com",
                "project_id": "p"}
        self.assertFalse(accounts.credential_is_gcp(bare))
        self.assertEqual(accounts.credential_auth_method(bare), "consumer")

    def test_import_credential_identity_wins_over_mismatched_top_level_fields(self):
        store = agy.empty_store()
        payload = {"format": "agykeep", "version": 1, "creds": True, "accounts": [{
            "id": "sub-x:gcp:proj-x", "email": "x@example.com", "auth_method": "consumer",
            "project_id": "", "credential": _cred(
                "x@example.com", "rt-x", sub="sub-x", auth_method="gcp", project="proj-x"),
        }]}
        accounts.import_store_payload(store, payload, mode="replace")
        acct = store["accounts"]["sub-x:gcp:proj-x"]
        self.assertEqual(accounts.account_project(acct), "proj-x")
        self.assertEqual(acct.get("auth_method"), "gcp")
        self.assertEqual(acct.get("project_id"), "proj-x")

    def test_gcp_identity_is_separate_from_consumer_same_email(self):
        store = agy.empty_store()
        consumer = _cred("same@example.com", "rt-c", sub="sub-same")
        gcp_a = _cred("same@example.com", "rt-g", sub="sub-same",
                      auth_method="gcp", project="proj-a", region="eu")
        gcp_b = _cred("same@example.com", "rt-gb", sub="sub-same",
                      auth_method="gcp", project="proj-b")
        aid_c = accounts.upsert_live(store, consumer, touch_active=False)
        aid_a = accounts.upsert_live(store, gcp_a, touch_active=False)
        aid_b = accounts.upsert_live(store, gcp_b, touch_active=False)
        self.assertEqual(aid_c, "sub-same")
        self.assertEqual(aid_a, "sub-same:gcp:proj-a")
        self.assertEqual(aid_b, "sub-same:gcp:proj-b")
        self.assertEqual(len(store["accounts"]), 3)
        self.assertEqual(accounts.account_project(store["accounts"][aid_a]), "proj-a")
        self.assertEqual(accounts.account_project(store["accounts"][aid_c]), "")
        self.assertEqual(accounts.find_account(store, consumer)[0], aid_c)
        self.assertEqual(accounts.find_account(store, gcp_a)[0], aid_a)
        self.assertIn("GCP proj-a", accounts.account_label(store["accounts"][aid_a]))
        self.assertEqual(accounts.dedupe_store(store), [])
        self.assertEqual(len(store["accounts"]), 3)
        # upsert 同一 GCP 凭据只更新，不再新建
        self.assertEqual(accounts.upsert_live(store, dict(gcp_a), touch_active=False), aid_a)
        self.assertEqual(len(store["accounts"]), 3)
        # 导出/完整覆盖导入保留 3 个身份
        payload = accounts.export_store_payload(store, include_creds=True)
        target = agy.empty_store()
        accounts.import_store_payload(target, payload, mode="replace")
        self.assertEqual(set(target["accounts"]), {aid_c, aid_a, aid_b})
        self.assertEqual(accounts.account_project(target["accounts"][aid_b]), "proj-b")
        self.assertEqual(accounts.account_project(target["accounts"][aid_c]), "")

    def test_gcp_without_project_reports_settings_error_without_corruption(self):
        settings = state.CLI_DIR / "settings.json"
        original = json.dumps({"gcp": {"project": "keep", "location": "global"}})
        settings.write_text(original, "utf-8")
        res = targets.sync_gcp_settings({"auth_method": "gcp", "token": {}})
        self.assertFalse(res["ok"])
        self.assertEqual(res["action"], "error")
        self.assertEqual(settings.read_text("utf-8"), original)

    def test_plan_gcp_settings_matches_sync_for_all_modes(self):
        settings = state.CLI_DIR / "settings.json"
        consumer = _cred("a1@example.com", "rt-c", sub="sub-a1")
        gcp = _cred("a1@example.com", "rt-g", sub="sub-a1",
                    auth_method="gcp", project="proj-new", region="us")
        no_project = {"auth_method": "gcp", "token": {}}
        raw_invalid = "{broken"
        scenarios = [
            ("consumer-missing", consumer, None),
            ("consumer-gemini-only", consumer, {"model": "x", "modelProvider": "Gemini"}),
            ("consumer-gcp-and-gemini", consumer, {
                "model": "x", "modelProvider": "gemini", "keep": 1,
                "gcp": {"project": "old", "location": "global"}}),
            ("gcp-set", gcp, {"model": "x", "other": 2,
                              "gcp": {"project": "old", "location": "global"}}),
            ("gcp-set-and-gemini", gcp, {
                "model": "x", "modelProvider": "gemini",
                "gcp": {"project": "old", "location": "global"}}),
            ("gcp-already", gcp, {
                "model": "x", "gcp": {"project": "proj-new", "location": "us"}}),
            ("gcp-missing-project", no_project, {
                "gcp": {"project": "keep", "location": "global"}}),
            ("invalid-json", consumer, raw_invalid),
        ]
        keys = ("ok", "changed", "action", "path", "project", "location", "is_gcp",
                "exists", "model_provider_removed", "gcp_removed", "gcp_set",
                "error", "before", "after")
        for name, cred, initial in scenarios:
            with self.subTest(name=name):
                if initial is None:
                    if settings.exists():
                        settings.unlink()
                elif isinstance(initial, str):
                    settings.write_text(initial, "utf-8")
                else:
                    settings.write_text(json.dumps(initial), "utf-8")
                original = settings.read_bytes() if settings.exists() else None
                plan = targets.plan_gcp_settings(cred)
                # 预览必须只读
                self.assertEqual(settings.read_bytes() if settings.exists() else None, original)
                result = targets.sync_gcp_settings(cred)
                for key in keys:
                    self.assertEqual(result.get(key), plan.get(key), (name, key))
                if not plan["changed"]:
                    self.assertEqual(settings.read_bytes() if settings.exists() else None, original)
                if plan["ok"] and plan["changed"]:
                    doc = json.loads(settings.read_text("utf-8"))
                    self.assertEqual(
                        doc.get("gcp") if isinstance(doc.get("gcp"), dict) else None,
                        plan["after"]["gcp"])
                    self.assertEqual(doc.get("modelProvider") or "", plan["after"]["model_provider"])
                    if initial is not None and not isinstance(initial, str):
                        for keep_key in ("model", "keep", "other"):
                            if keep_key in initial:
                                self.assertEqual(doc.get(keep_key), initial[keep_key])

    def test_gcp_status_payload_is_read_only_and_reports_live_target_plan(self):
        settings = state.CLI_DIR / "settings.json"
        settings.write_text(json.dumps({
            "keep": 1, "modelProvider": "gemini",
            "gcp": {"project": "old", "location": "global"}}), "utf-8")
        before = settings.read_bytes()
        payload = targets.gcp_status_payload()
        self.assertEqual(settings.read_bytes(), before)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["live"]["email"], "a1@example.com")
        self.assertEqual(payload["live"]["auth_method"], "consumer")
        self.assertEqual(payload["live"]["gcp_project"], "")
        self.assertEqual(payload["settings"]["path"], str(settings))
        self.assertTrue(payload["settings"]["exists"])
        self.assertEqual(payload["settings"]["gcp"], {"project": "old", "location": "global"})
        self.assertEqual(payload["settings"]["model_provider"], "gemini")
        self.assertTrue(payload["settings"]["model_provider_conflict"])
        self.assertEqual(payload["settings"]["other_keys"], 1)
        self.assertIsNone(payload["target"])
        self.assertIsNone(payload["plan"])

        store = agy.get_store()
        aid = accounts.upsert_live(store, _cred(
            "gcp@example.com", "rt-g", sub="sub-g", auth_method="gcp",
            project="proj-status", region="eu"), touch_active=False)
        target = store["accounts"][aid]
        payload2 = targets.gcp_status_payload(target)
        self.assertEqual(settings.read_bytes(), before)
        self.assertEqual(payload2["target"]["id"], aid)
        self.assertEqual(payload2["target"]["auth_method"], "gcp")
        self.assertEqual(payload2["target"]["gcp_project"], "proj-status")
        self.assertEqual(payload2["plan"]["action"], "set")
        self.assertEqual(payload2["plan"]["after"]["gcp"],
                         {"project": "proj-status", "location": "eu"})
        self.assertTrue(payload2["plan"]["model_provider_removed"])

        settings.write_text("{not json", "utf-8")
        payload3 = targets.gcp_status_payload(target)
        self.assertTrue(payload3["settings"]["exists"])
        self.assertIn("无法解析", payload3["settings"]["error"])
        self.assertFalse(payload3["plan"]["ok"])
        self.assertEqual(payload3["plan"]["action"], "error")
        self.assertEqual(settings.read_text("utf-8"), "{not json")

        settings.unlink()
        payload4 = targets.gcp_status_payload()
        self.assertFalse(payload4["settings"]["exists"])
        self.assertIsNone(payload4["settings"]["gcp"])
        self.assertEqual(payload4["settings"]["error"], "")

    def test_desktop_plan_lists_dirs_storage_and_scope_without_changes(self):
        self.desktop.mkdir(parents=True)
        storage = self.desktop / "app_storage.json"
        storage.write_text('{"k": 1}', "utf-8")
        scope = self.desktop / "credential-user-scope"
        scope.write_text("scope", "utf-8")
        plan = targets.desktop_plan()
        self.assertTrue(plan["available"])
        self.assertEqual(plan["dirs"], [str(self.desktop)])
        self.assertEqual(plan["app_storage"], [str(storage)])
        self.assertEqual(plan["scope_files"], [str(scope)])
        self.assertEqual(storage.read_text("utf-8"), '{"k": 1}')
        self.assertEqual(scope.read_text("utf-8"), "scope")


if __name__ == "__main__":
    unittest.main(verbosity=2)
