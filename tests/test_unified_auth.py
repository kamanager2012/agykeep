#!/usr/bin/env python3
"""agy 1.6.1 unified/legacy 凭据双格式、/usage 快速失败、cc-switch 导入与模型名回归测试。"""
from __future__ import annotations

import io
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agykeep import accounts, cli, oauth, profiles, quota, state, switch  # noqa: E402


def _cred(email: str, rt: str, *, unified: bool = False,
          expiry: str = "2030-01-01T00:00:00Z", auth_method: str = "consumer") -> dict:
    obj = {
        "token": {
            "access_token": f"at-{rt}",
            "refresh_token": rt,
            "token_type": "Bearer",
            "expiry": expiry,
        },
        "auth_method": auth_method,
        "id_token_email": email,
    }
    if unified:
        obj["unified"] = True
    return obj


class UnifiedTokenIOTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cli_dir = self.root / ".gemini" / "antigravity-cli"
        self.cli_dir.mkdir(parents=True, exist_ok=True)
        self.saved = {
            name: getattr(state, name)
            for name in ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "BACKUP_DIR",
                         "LIVE_TOKEN", "PROFILE_DIR", "SHARED_CONFIG", "CLI_DIR")
        }
        state.CONFIG_DIR = self.root / "cfg"
        state.STORE_PATH = state.CONFIG_DIR / "accounts.json"
        state.LOCK_PATH = state.CONFIG_DIR / "lock"
        state.BACKUP_DIR = state.CONFIG_DIR / "backups"
        state.PROFILE_DIR = state.CONFIG_DIR / "profiles"
        state.SHARED_CONFIG = self.root / "shared-config"
        state.CLI_DIR = self.cli_dir
        state.LIVE_TOKEN = self.cli_dir / state.LEGACY_TOKEN_NAME
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(state, name, value)
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        self.tmp.cleanup()

    def test_precedence_and_session_marker_requirement(self):
        unified_path = self.cli_dir / state.UNIFIED_TOKEN_NAME
        session_path = self.cli_dir / state.UNIFIED_SESSION_NAME
        legacy_path = self.cli_dir / state.LEGACY_TOKEN_NAME
        u = _cred("uni@example.com", "r-uni", unified=True)
        lg = _cred("leg@example.com", "r-leg", unified=False)

        # -unified without -session: agy 1.6.1 ignores -unified and falls back to legacy
        unified_path.write_text(json.dumps(u), encoding="utf-8")
        legacy_path.write_text(json.dumps(lg), encoding="utf-8")
        self.assertEqual(accounts.active_live_token_path(), legacy_path)
        self.assertEqual(accounts.read_live_credential()["id_token_email"], "leg@example.com")

        # -unified WITH -session: takes precedence over legacy
        session_path.write_text("", encoding="utf-8")
        self.assertEqual(accounts.active_live_token_path(), unified_path)
        self.assertEqual(accounts.read_live_credential()["id_token_email"], "uni@example.com")

        # Non-standard single-file override stays single-file
        custom = self.root / "live.json"
        custom.write_text(json.dumps(lg), encoding="utf-8")
        state.LIVE_TOKEN = custom
        self.assertEqual(accounts.active_live_token_path(), custom)
        self.assertEqual(accounts.read_live_credential()["id_token_email"], "leg@example.com")

    def test_write_switches_formats_and_cleans_stale_files(self):
        unified_path = self.cli_dir / state.UNIFIED_TOKEN_NAME
        session_path = self.cli_dir / state.UNIFIED_SESSION_NAME
        legacy_path = self.cli_dir / state.LEGACY_TOKEN_NAME

        u = _cred("uni@example.com", "r-uni", unified=True)
        written_u = accounts.write_live_credential(u)
        self.assertEqual(written_u, [unified_path, session_path])
        self.assertTrue(unified_path.exists())
        self.assertTrue(session_path.exists())
        self.assertFalse(legacy_path.exists())
        self.assertEqual(unified_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)

        # Writing legacy cleans -unified and -unified-session and backs up unified file
        lg = _cred("leg@example.com", "r-leg", unified=False)
        written_l = accounts.write_live_credential(lg)
        self.assertEqual(written_l, [legacy_path])
        self.assertTrue(legacy_path.exists())
        self.assertFalse(unified_path.exists())
        self.assertFalse(session_path.exists())
        self.assertEqual(legacy_path.stat().st_mode & 0o777, 0o600)
        backups = list(state.BACKUP_DIR.glob("antigravity-oauth-token.*"))
        self.assertGreaterEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text("utf-8"))["id_token_email"], "uni@example.com")

    def test_switch_to_between_unified_and_legacy(self):
        store = accounts.empty_store()
        store["accounts"]["u1"] = {"id": "u1", "email": "uni@example.com",
                                   "credential": _cred("uni@example.com", "r-u1", unified=True)}
        store["accounts"]["l1"] = {"id": "l1", "email": "leg@example.com",
                                   "credential": _cred("leg@example.com", "r-l1", unified=False)}
        accounts.save_store(store)

        res_u = switch.switch_to("u1", store, sync=False, do_refresh=False,
                                 verbose=False, keyring=False)
        self.assertTrue(res_u["_switch_verified"])
        self.assertEqual(len(res_u["_switch_files"]), 2)
        self.assertTrue((self.cli_dir / state.UNIFIED_TOKEN_NAME).exists())
        self.assertTrue((self.cli_dir / state.UNIFIED_SESSION_NAME).exists())
        self.assertFalse((self.cli_dir / state.LEGACY_TOKEN_NAME).exists())

        res_l = switch.switch_to("l1", store, sync=False, do_refresh=False,
                                 verbose=False, keyring=False)
        self.assertTrue(res_l["_switch_verified"])
        self.assertEqual(res_l["_switch_files"], [str(self.cli_dir / state.LEGACY_TOKEN_NAME)])
        self.assertTrue((self.cli_dir / state.LEGACY_TOKEN_NAME).exists())
        self.assertFalse((self.cli_dir / state.UNIFIED_TOKEN_NAME).exists())
        self.assertFalse((self.cli_dir / state.UNIFIED_SESSION_NAME).exists())

    def test_same_live_state_detects_unified_and_auth_method(self):
        acct = {"id": "a1", "email": "a@example.com",
                "credential": _cred("a@example.com", "r1", unified=False)}
        self.assertTrue(accounts._same_live_state(acct, _cred("a@example.com", "r1", unified=False)))
        self.assertFalse(accounts._same_live_state(acct, _cred("a@example.com", "r1", unified=True)))
        self.assertFalse(accounts._same_live_state(
            acct, _cred("a@example.com", "r1", unified=False, auth_method="business")))

        store = accounts.empty_store()
        aid = accounts.upsert_live(store, _cred("a@example.com", "r1", unified=False))
        self.assertFalse(accounts.is_unified_credential(store["accounts"][aid]["credential"]))
        accounts.upsert_live(store, _cred("a@example.com", "r1", unified=True))
        self.assertTrue(accounts.is_unified_credential(store["accounts"][aid]["credential"]))

    def test_profiles_support_unified_and_reject_foreign(self):
        store = accounts.empty_store()
        store["accounts"]["u1"] = {"id": "u1", "email": "uni@example.com",
                                   "credential": _cred("uni@example.com", "r-u1", unified=True)}
        profile = profiles._prepare_profile(store, store["accounts"]["u1"])
        cli_dir = profile / "antigravity-cli"
        self.assertTrue((cli_dir / state.UNIFIED_TOKEN_NAME).exists())
        self.assertTrue((cli_dir / state.UNIFIED_SESSION_NAME).exists())
        self.assertFalse((cli_dir / state.LEGACY_TOKEN_NAME).exists())

        # Sync back updated unified token
        updated = _cred("uni@example.com", "r-u1-new", unified=True)
        (cli_dir / state.UNIFIED_TOKEN_NAME).write_text(json.dumps(updated), encoding="utf-8")
        with mock.patch.object(accounts, "store_txn") as txn:
            txn.return_value.__enter__.return_value = store
            txn.return_value.__exit__.return_value = False
            profiles._sync_profile_token(profile)
        self.assertEqual(store["accounts"]["u1"]["credential"]["token"]["refresh_token"], "r-u1-new")

        # Foreign unified token must be rejected
        foreign = _cred("other@example.com", "r-other", unified=True)
        (cli_dir / state.UNIFIED_TOKEN_NAME).write_text(json.dumps(foreign), encoding="utf-8")
        with self.assertRaises(ValueError):
            profiles._prepare_profile(store, store["accounts"]["u1"])


class UnifiedOAuthAndUsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self._old_path = os.environ.get("PATH", "")
        self._old_testing = os.environ.pop("AGYKEEP_TESTING", None)
        self._old_testing2 = os.environ.pop("TESTING", None)
        os.environ["PATH"] = str(self.bin) + os.pathsep + self._old_path

    def tearDown(self):
        os.environ["PATH"] = self._old_path
        if self._old_testing is not None:
            os.environ["AGYKEEP_TESTING"] = self._old_testing
        if self._old_testing2 is not None:
            os.environ["TESTING"] = self._old_testing2
        self.tmp.cleanup()

    def _install_fake_agy(self, script: str) -> None:
        fake = self.bin / "agy"
        fake.write_text(script, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)

    def test_oauth_read_login_token_and_flow_with_unified(self):
        uni_cred = _cred("uni-login@example.com", "1//uni", unified=True)
        self._install_fake_agy(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "sys.stdout.reconfigure(line_buffering=True)\n"
            "print('Open this link in a browser to log in with Google:')\n"
            "print('  https://accounts.google.com/o/oauth2/auth?client_id=fake&state=s')\n"
            "line = sys.stdin.readline()\n"
            "if not line.strip(): raise SystemExit(1)\n"
            "d = Path(os.environ['HOME']) / '.gemini' / 'antigravity-cli'\n"
            "d.mkdir(parents=True, exist_ok=True)\n"
            f"(d / '{state.UNIFIED_TOKEN_NAME}').write_text(json.dumps({uni_cred!r}), 'utf-8')\n"
            f"(d / '{state.UNIFIED_SESSION_NAME}').write_text('', 'utf-8')\n"
        )
        flow = oauth.LoginFlow().start()
        try:
            flow.exchange("fake-code")
            deadline = time.time() + 8
            kind, data = "pending", None
            while time.time() < deadline:
                kind, data = flow.poll()
                if kind != "pending":
                    break
                time.sleep(0.05)
            self.assertEqual(kind, "ok", data)
            self.assertTrue(data.get("unified"))
            self.assertEqual(data["id_token_email"], "uni-login@example.com")
        finally:
            flow.forget()

    def test_usage_token_roundtrip_unified_and_legacy(self):
        home = self.root / "usage-home"
        cli_dir = home / ".gemini" / "antigravity-cli"

        u = _cred("u@example.com", "r-u", unified=True)
        quota._write_usage_token(home, u)
        self.assertTrue((cli_dir / state.UNIFIED_TOKEN_NAME).exists())
        self.assertTrue((cli_dir / state.UNIFIED_SESSION_NAME).exists())
        self.assertFalse((cli_dir / state.LEGACY_TOKEN_NAME).exists())
        self.assertEqual(quota._read_usage_token(home)["id_token_email"], "u@example.com")

        lg = _cred("l@example.com", "r-l", unified=False)
        quota._write_usage_token(home, lg)
        self.assertTrue((cli_dir / state.LEGACY_TOKEN_NAME).exists())
        self.assertFalse((cli_dir / state.UNIFIED_TOKEN_NAME).exists())
        self.assertFalse((cli_dir / state.UNIFIED_SESSION_NAME).exists())
        self.assertEqual(quota._read_usage_token(home)["id_token_email"], "l@example.com")

    def test_run_usage_fast_fails_on_interactive_auth_prompt(self):
        self._install_fake_agy(
            "#!/usr/bin/env python3\n"
            "import sys, time\n"
            "sys.stderr.write('Waiting for authentication (timeout 60s)...\\n')\n"
            "sys.stderr.flush()\n"
            "time.sleep(30)\n"
        )
        t0 = time.monotonic()
        with self.assertRaises(oauth.ReauthNeeded):
            quota._run_usage(_cred("stale@example.com", "r-stale", unified=True))
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 5.0, f"expected fail-fast <5s, got {elapsed:.2f}s")

    def test_model_label_maps_agy_161_models(self):
        cases = {
            "gemini-helium-xhigh": "Gemini Helium (XHigh)",
            "gemini-4-helium": "Gemini 4 Helium",
            "gemini-4-hydrogen-tiered-xhigh": "Gemini 4 Hydrogen (XHigh)",
            "gemini-4-hydrogen-a": "Gemini 4 Hydrogen",
            "gemini-4-argon-trial": "Gemini 4 Argon (Trial)",
            "gemini-pro-orchestrator-neon": "Orchestrator (Neon)",
            "gemini-pro-orchestrator": "Orchestrator (Carbon)",
            "gemini-future-tiered-low": "Gemini Future (Low)",
        }
        for mid, expected in cases.items():
            self.assertEqual(quota.model_label(mid), expected, mid)


class CCSwitchImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.saved = {
            name: getattr(state, name)
            for name in ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "BACKUP_DIR", "CC_STORE")
        }
        state.CONFIG_DIR = self.root / "cfg"
        state.STORE_PATH = state.CONFIG_DIR / "accounts.json"
        state.LOCK_PATH = state.CONFIG_DIR / "lock"
        state.BACKUP_DIR = state.CONFIG_DIR / "backups"
        state.CC_STORE = self.root / "agy_accounts.json"
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(state, name, value)
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        self.tmp.cleanup()

    def _write_cc_source(self) -> Path:
        payload = {
            "version": 1,
            "accounts": {
                "sub-uni": {
                    "sub": "sub-uni",
                    "email": "uni@example.com",
                    "credential": _cred("uni@example.com", "r-old-uni", unified=True,
                                        expiry="2020-01-01T00:00:00Z"),
                },
                "sub-leg": {
                    "sub": "sub-leg",
                    "email": "leg@example.com",
                    "credential": _cred("leg@example.com", "r-leg", unified=False,
                                        expiry="2020-01-01T00:00:00Z"),
                },
            },
        }
        state.CC_STORE.write_text(json.dumps(payload), encoding="utf-8")
        return state.CC_STORE

    def test_import_ccswitch_store_offline_preserves_sub_and_fresher_local(self):
        src = self._write_cc_source()
        store = accounts.empty_store()
        accounts.upsert_live(store, _cred("uni@example.com", "r-fresh-uni", unified=True,
                                          expiry="2035-01-01T00:00:00Z"))
        with mock.patch.object(quota, "refresh_credential") as refresh_mock:
            added = cli.import_ccswitch_store(store, src)
        refresh_mock.assert_not_called()
        self.assertEqual(set(added), {"uni@example.com", "leg@example.com"})
        self.assertEqual(len(store["accounts"]), 2)
        by_email = {accounts.account_email(a): a for a in store["accounts"].values()}
        # Fresher local token kept, sub backfilled from cc-switch entry
        self.assertEqual(by_email["uni@example.com"]["credential"]["token"]["refresh_token"], "r-fresh-uni")
        self.assertEqual(by_email["uni@example.com"]["sub"], "sub-uni")
        # Legacy account imported with unified untouched and sub preserved
        self.assertFalse(accounts.is_unified_credential(by_email["leg@example.com"]["credential"]))
        self.assertEqual(by_email["leg@example.com"]["sub"], "sub-leg")

    def test_cmd_import_ccswitch_refreshes_outside_lock_when_requested(self):
        src = self._write_cc_source()
        store = accounts.empty_store()
        accounts.upsert_live(store, _cred("uni@example.com", "r-fresh-uni", unified=True,
                                          expiry="2035-01-01T00:00:00Z"))
        accounts.save_store(store)

        calls = []
        lock_held_during_refresh = []

        def fake_refresh(cred):
            calls.append(cred["id_token_email"])
            lock_held_during_refresh.append(bool(getattr(state._LOCK_STATE, "depth", 0)))
            out = json.loads(json.dumps(cred))
            out["token"]["access_token"] = "at-refreshed"
            out["token"]["expiry"] = "2036-01-01T00:00:00Z"
            return out

        buf = io.StringIO()
        with mock.patch.object(quota, "refresh_credential", side_effect=fake_refresh), \
             redirect_stdout(buf):
            rc = cli.cmd_import_ccswitch(SimpleNamespace(path=str(src), refresh=True))
        self.assertEqual(rc, 0)
        # Only the expired legacy account (not the fresher local unified account) is refreshed
        self.assertEqual(calls, ["leg@example.com"])
        self.assertEqual(lock_held_during_refresh, [False])
        saved = accounts.load_store()
        by_email = {accounts.account_email(a): a for a in saved["accounts"].values()}
        self.assertEqual(by_email["uni@example.com"]["credential"]["token"]["refresh_token"], "r-fresh-uni")
        self.assertEqual(by_email["leg@example.com"]["credential"]["token"]["access_token"], "at-refreshed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
