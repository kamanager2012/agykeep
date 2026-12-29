#!/usr/bin/env python3
"""v1.6.5 额度刷新韧性：清过期 reauth、瞬时失败重试/保留旧额度、CLI 早停与错误分类。"""
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402

PATH_NAMES = ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "LIVE_TOKEN", "BACKUP_DIR",
              "PROFILE_DIR", "LOGIN_FLOWS_PATH", "QUOTA_HISTORY_PATH",
              "_QUOTA_CACHE_FILE")

USAGE_TSV = (
    "Gemini Models\tWeekly Limit Remaining\t90%\t2027-01-01T15:36:43Z\n"
    "Gemini Models\tFive Hour Limit Remaining\t76%\t2026-12-29T09:48:14Z\n"
    "Claude and GPT models\tWeekly Limit Remaining\t100%\t\n"
    "Claude and GPT models\tFive Hour Limit Remaining\t100%\t\n"
)


def make_acct(aid: str, email: str, requires_reauth: bool = False) -> dict:
    acct = {"id": aid, "email": email, "created_at": int(agy.now()),
            "credential": {"id_token_email": email, "token": {
                "access_token": "ya29.old", "refresh_token": "1//fake-r",
                "expiry": agy.rfc3339(agy.now() + 3600)}}}
    if requires_reauth:
        acct["requires_reauth"] = True
        acct["reauth_reason"] = "上次刷新失败"
    return acct


class QuotaResilienceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agykeep-resil-"))
        self._paths = {n: getattr(agy, n) for n in PATH_NAMES}
        agy.CONFIG_DIR = self.tmp
        agy.STORE_PATH = self.tmp / "accounts.json"
        agy.LOCK_PATH = self.tmp / "lock"
        agy.LIVE_TOKEN = self.tmp / "antigravity-oauth-token"
        agy.BACKUP_DIR = self.tmp / "backups"
        agy.PROFILE_DIR = self.tmp / "profiles"
        agy.LOGIN_FLOWS_PATH = self.tmp / "login_flows.json"
        agy.QUOTA_HISTORY_PATH = self.tmp / "quota_history.jsonl"
        agy._QUOTA_CACHE_FILE = self.tmp / "quota_cache.json"
        agy._STORE_CACHE = None
        agy._STORE_MTIME_NS = -1
        self._orig_cache = dict(agy._quota_cache)
        self._orig_cache_loaded = agy._QUOTA_CACHE_LOADED
        self._orig_save_ts = agy._QUOTA_SAVE_TS
        with agy._quota_lock:
            agy._quota_cache.clear()
        agy._QUOTA_CACHE_LOADED = False
        agy._QUOTA_SAVE_TS = 0.0
        self.store = agy.empty_store()
        self.store["accounts"]["a1"] = make_acct("a1", "a1@example.com", requires_reauth=True)
        agy.save_store(self.store)
        self.store = agy.get_store()
        self.acct = self.store["accounts"]["a1"]

    def tearDown(self):
        for n, v in self._paths.items():
            setattr(agy, n, v)
        with agy._quota_lock:
            agy._quota_cache.clear()
            agy._quota_cache.update(self._orig_cache)
        agy._QUOTA_CACHE_LOADED = self._orig_cache_loaded
        agy._QUOTA_SAVE_TS = self._orig_save_ts
        agy._STORE_CACHE = None
        agy._STORE_MTIME_NS = -1
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _good_cache(self, old_ts: float) -> dict:
        prev = {
            "plan": "pro", "tier": None, "tier_kind": "pro", "has_5h": True,
            "groups": [{"name": "Gemini Models", "family": "gemini", "family_order": 0,
                        "buckets": [{"id": "gemini-5h", "remaining": 0.5, "label": "5H",
                                     "cadence": "5h", "cadence_order": 0, "order": 0,
                                     "bucket_order": 0, "window": "5h", "reset": None}]}],
            "models": [], "_ts": old_ts,
            "raw": {"source": "agy -p /usage", "output": "old"},
        }
        with agy._quota_lock:
            agy._quota_cache["a1"] = dict(prev)
        return prev

    def test_successful_refresh_clears_reauth_and_persists(self):
        updated = {"token": dict(self.acct["credential"]["token"])}
        with mock.patch.object(agy, "_run_usage", return_value=(updated, USAGE_TSV)):
            got = agy.fetch_quota(self.store, self.acct, persist=True)
        self.assertFalse(got.get("error"))
        self.assertEqual(len(got["groups"]), 2)
        self.assertFalse(self.acct.get("requires_reauth"))
        self.assertNotIn("reauth_reason", self.acct)
        fresh = agy.get_store()["accounts"]["a1"]
        self.assertFalse(fresh.get("requires_reauth"))
        self.assertNotIn("reauth_reason", fresh)

    def test_success_without_usage_rows_still_clears_reauth(self):
        updated = {"token": dict(self.acct["credential"]["token"])}
        with mock.patch.object(agy, "_run_usage", return_value=(updated, "not usage output")):
            got = agy.fetch_quota(self.store, self.acct, persist=True)
        self.assertIn("error", got)
        self.assertFalse(self.acct.get("requires_reauth"))
        self.assertFalse(agy.get_store()["accounts"]["a1"].get("requires_reauth"))

    def test_clear_reauth_without_persistence_only_updates_memory(self):
        acct = make_acct("a9", "a9@example.com", requires_reauth=True)
        agy._clear_usage_reauth(acct, persist=False)
        self.assertFalse(acct.get("requires_reauth"))
        self.assertNotIn("reauth_reason", acct)

    def test_transient_retry_success_clears_reauth(self):
        calls = []
        updated = {"token": dict(self.acct["credential"]["token"])}

        def fake_usage(_cred):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('官方 agy -p /usage 失败（退出码 1）：Post "x": EOF')
            return updated, USAGE_TSV

        with mock.patch.object(agy, "_run_usage", side_effect=fake_usage), \
                mock.patch.object(agy, "_USAGE_RETRY_DELAY", 0.0):
            got = agy.fetch_quota(self.store, self.acct, persist=True)
        self.assertEqual(len(calls), 2)
        self.assertFalse(got.get("error"))
        self.assertEqual(len(got["groups"]), 2)
        self.assertFalse(agy.get_store()["accounts"]["a1"].get("requires_reauth"))

    def test_reauth_failure_keeps_reauth_flag(self):
        with mock.patch.object(agy, "_run_usage", side_effect=agy.ReauthNeeded("expired")):
            got = agy.fetch_quota(self.store, self.acct, persist=True)
        self.assertTrue(got.get("requires_reauth"))
        self.assertTrue(self.acct.get("requires_reauth"))
        fresh = agy.get_store()["accounts"]["a1"]
        self.assertTrue(fresh.get("requires_reauth"))
        self.assertIn("expired", fresh.get("reauth_reason", ""))

    def test_retry_helper_policy(self):
        cred = make_acct("a1", "a1@example.com")["credential"]
        ok = (cred, USAGE_TSV)

        # 瞬时错误重试一次后成功
        calls = []
        def transient_then_ok(_c):
            calls.append("x")
            if len(calls) == 1:
                raise RuntimeError("request failed: i/o timeout")
            return ok
        with mock.patch.object(agy, "_run_usage", side_effect=transient_then_ok), \
                mock.patch.object(agy, "_USAGE_RETRY_DELAY", 0.0):
            self.assertEqual(agy._run_usage_with_retry(cred), ok)
        self.assertEqual(len(calls), 2)

        # ReauthNeeded 不重试
        calls = []
        def reauth(_c):
            calls.append("x")
            raise agy.ReauthNeeded("login required")
        with mock.patch.object(agy, "_run_usage", side_effect=reauth), \
                mock.patch.object(agy, "_USAGE_RETRY_DELAY", 0.0):
            with self.assertRaises(agy.ReauthNeeded):
                agy._run_usage_with_retry(cred)
        self.assertEqual(len(calls), 1)

        # 非瞬时错误不重试
        calls = []
        def permanent(_c):
            calls.append("x")
            raise RuntimeError("官方 agy 判定该账号不可用：not eligible")
        with mock.patch.object(agy, "_run_usage", side_effect=permanent), \
                mock.patch.object(agy, "_USAGE_RETRY_DELAY", 0.0):
            with self.assertRaises(RuntimeError):
                agy._run_usage_with_retry(cred)
        self.assertEqual(len(calls), 1)

        # 连续两次瞬时失败：共尝试两次并抛出最终错误
        calls = []
        def always_transient(_c):
            calls.append("x")
            raise RuntimeError("EOF #%d" % len(calls))
        with mock.patch.object(agy, "_run_usage", side_effect=always_transient), \
                mock.patch.object(agy, "_USAGE_RETRY_DELAY", 0.0):
            with self.assertRaises(RuntimeError) as cm:
                agy._run_usage_with_retry(cred)
        self.assertEqual(len(calls), 2)
        self.assertIn("EOF #2", str(cm.exception))

    def test_quota_for_preserves_last_good_quota_on_transient_failure(self):
        old_ts = agy.now() - 500
        prev = self._good_cache(old_ts)
        with mock.patch.object(agy, "fetch_quota", return_value={
                "error": "上游 EOF", "groups": [], "plan": None, "tier": None}):
            got = agy.quota_for(self.store, self.acct, force=True)
        self.assertEqual(got["error"], "上游 EOF")
        self.assertTrue(got.get("stale"))
        self.assertGreaterEqual(got.get("error_at", 0), old_ts)
        self.assertEqual(got["_ts"], old_ts)
        self.assertEqual(got["groups"], prev["groups"])
        self.assertEqual(got["plan"], "pro")
        with agy._quota_lock:
            cached = dict(agy._quota_cache["a1"])
        self.assertTrue(cached.get("stale"))
        self.assertEqual(cached["_ts"], old_ts)
        self.assertEqual(cached["groups"], prev["groups"])
        on_disk = json.loads(agy._QUOTA_CACHE_FILE.read_text("utf-8"))
        self.assertTrue(on_disk["a1"].get("stale"))

        # 后续成功刷新应覆盖旧数据并清掉 stale/error，更新时间戳
        fresh = {"plan": "pro", "groups": [{"name": "Gemini Models", "buckets": [
                    {"id": "gemini-5h", "remaining": 0.8, "label": "5H"}]}],
                 "models": [], "tier_kind": "pro", "has_5h": True}
        with mock.patch.object(agy, "fetch_quota", return_value=fresh):
            recovered = agy.quota_for(self.store, self.acct, force=True)
        self.assertNotIn("error", recovered)
        self.assertNotIn("stale", recovered)
        self.assertGreater(recovered["_ts"], old_ts)
        self.assertEqual(recovered["groups"][0]["buckets"][0]["remaining"], 0.8)
        with agy._quota_lock:
            self.assertEqual(agy._quota_cache["a1"]["groups"],
                             recovered["groups"])

    def test_quota_for_does_not_preserve_old_quota_for_reauth_error(self):
        old_ts = agy.now() - 500
        self._good_cache(old_ts)
        with mock.patch.object(agy, "fetch_quota", return_value={
                "error": "需要重新登录", "groups": [], "plan": None, "tier": None,
                "requires_reauth": True}):
            got = agy.quota_for(self.store, self.acct, force=True)
        self.assertTrue(got.get("requires_reauth"))
        self.assertFalse(got.get("stale"))
        self.assertEqual(got["groups"], [])
        self.assertGreater(got["_ts"], old_ts)

    def test_quota_for_failure_without_previous_quota_stays_plain_error(self):
        with mock.patch.object(agy, "fetch_quota", return_value={
                "error": "EOF", "groups": [], "plan": None, "tier": None}):
            got = agy.quota_for(self.store, self.acct, force=True)
        self.assertEqual(got["error"], "EOF")
        self.assertNotIn("stale", got)
        self.assertIn("_ts", got)


class UsageCliEarlyStopTest(unittest.TestCase):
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

    def _install(self, body: str, name: str = "agy") -> Path:
        fake = self.bin / name
        fake.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        return fake

    def _cred(self, access: str = "tok-old") -> dict:
        return {"id_token_email": "u@example.com", "token": {
            "access_token": access, "refresh_token": "1//fake-r",
            "expiry": agy.rfc3339(agy.now() + 3600)}}

    @staticmethod
    def _tsv_body() -> str:
        lines = [line for line in USAGE_TSV.splitlines()]
        return "lines = %r\nfor line in lines:\n    sys.stdout.write(line + '\\n')\nsys.stdout.flush()\n" % lines

    def test_early_stop_after_complete_output_and_unchanged_token(self):
        self._install("import sys, time\n" + self._tsv_body() + "time.sleep(10)\n")
        cred = self._cred()
        t0 = time.monotonic()
        updated, output = agy._run_usage(cred)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 3.0, "expected early stop, took %.2fs" % elapsed)
        self.assertEqual(updated["token"]["access_token"], "tok-old")
        parsed = agy.parse_usage_text(output)
        self.assertEqual(len(parsed["groups"]), 2)
        self.assertEqual(sum(len(g["buckets"]) for g in parsed["groups"]), 4)

    def test_early_stop_single_group_single_bucket(self):
        body = (
            "import sys, time\n"
            "sys.stdout.write('Gemini Models\\tWeekly Limit Remaining\\t100%\\t\\n')\n"
            "sys.stdout.flush()\n"
            "time.sleep(10)\n"
        )
        self._install(body)
        t0 = time.monotonic()
        updated, output = agy._run_usage(self._cred())
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 3.0, "expected early stop, took %.2fs" % elapsed)
        self.assertEqual(updated["token"]["access_token"], "tok-old")
        parsed = agy.parse_usage_text(output)
        self.assertEqual(len(parsed["groups"]), 1)
        self.assertEqual(len(parsed["groups"][0]["buckets"]), 1)

    def test_token_change_prevents_early_stop_and_returns_new_token(self):
        body = (
            "import json, os, sys, time\n"
            "from pathlib import Path\n"
            "p = Path(os.environ['HOME']) / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token'\n"
            "d = json.loads(p.read_text('utf-8'))\n"
            "d['token']['access_token'] = 'tok-new'\n"
            "p.write_text(json.dumps(d), 'utf-8')\n"
            + self._tsv_body() +
            "time.sleep(1.2)\n"
        )
        self._install(body)
        t0 = time.monotonic()
        updated, output = agy._run_usage(self._cred())
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(elapsed, 1.0, "should wait for CLI to exit when token changed")
        self.assertEqual(updated["token"]["access_token"], "tok-new")
        self.assertEqual(len(agy.parse_usage_text(output)["groups"]), 2)

    def test_unexpected_output_line_prevents_early_stop(self):
        body = (
            "import sys, time\n"
            "sys.stdout.write('starting usage check...\\n')\n"
            "sys.stdout.flush()\n"
            "time.sleep(0.9)\n"
            + self._tsv_body()
        )
        self._install(body)
        t0 = time.monotonic()
        _updated, output = agy._run_usage(self._cred())
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(elapsed, 0.75)
        parsed = agy.parse_usage_text(output)
        self.assertIn("starting usage check", output)
        self.assertEqual(len(parsed["groups"]), 2)
        self.assertEqual(sum(len(g["buckets"]) for g in parsed["groups"]), 4)

    def test_eof_error_with_token_wording_is_transient_not_reauth(self):
        self._install(
            "import sys\n"
            "sys.stderr.write('error: auth token refresh failed: unexpected EOF\\n')\n"
            "sys.exit(1)\n"
        )
        with self.assertRaises(RuntimeError) as cm:
            agy._run_usage(self._cred())
        self.assertNotIsInstance(cm.exception, agy.ReauthNeeded)
        self.assertIn("EOF", str(cm.exception))

    def test_auth_error_still_maps_to_reauth(self):
        self._install(
            "import sys\n"
            "sys.stderr.write('error: invalid_grant: token has been revoked\\n')\n"
            "sys.exit(1)\n"
        )
        with self.assertRaises(agy.ReauthNeeded):
            agy._run_usage(self._cred())

    def test_real_cli_transient_failure_retried_by_helper(self):
        counter = self.root / "count.txt"
        body = (
            "from pathlib import Path\n"
            "import sys, time\n"
            "p = Path(%r)\n"
            "n = int(p.read_text()) if p.exists() else 0\n"
            "p.write_text(str(n + 1))\n"
            "if n == 0:\n"
            "    sys.stderr.write('error: Eligibility check failed: unexpected EOF\\n')\n"
            "    sys.exit(1)\n"
            % str(counter)
            + self._tsv_body()
        )
        self._install(body)
        with mock.patch.object(agy, "_USAGE_RETRY_DELAY", 0.0):
            updated, output = agy._run_usage_with_retry(self._cred())
        self.assertEqual(counter.read_text(), "2")
        self.assertEqual(updated["token"]["access_token"], "tok-old")
        self.assertEqual(len(agy.parse_usage_text(output)["groups"]), 2)


if __name__ == "__main__":
    unittest.main()
