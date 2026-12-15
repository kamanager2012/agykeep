#!/usr/bin/env python3
"""额度刷新健壮性：串行刷新、瞬时失败自愈、登录提示快速失败。"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402


def make_store(count: int = 4) -> dict:
    return {"active": "a0", "accounts": {
        f"a{i}": {"id": f"a{i}", "email": f"a{i}@example.com"} for i in range(count)}}


class SerialRefreshTest(unittest.TestCase):
    """quota_all 串行执行：并发跑官方 agy 是超时的根因。"""

    def setUp(self):
        self._orig = agy.quota_for

    def tearDown(self):
        agy.quota_for = self._orig

    def test_no_overlapping_usage_queries(self):
        inflight = {"now": 0, "peak": 0}

        def fake(store, acct, force=False, deadline=None):
            inflight["now"] += 1
            inflight["peak"] = max(inflight["peak"], inflight["now"])
            time.sleep(0.02)
            inflight["now"] -= 1
            return {"groups": [], "models": [], "has_5h": False}

        agy.quota_for = fake
        out = agy.quota_all(make_store(5), force=True)
        self.assertEqual(len(out), 5)
        self.assertEqual(inflight["peak"], 1)

    def test_failure_does_not_abort_remaining_accounts(self):
        def fake(store, acct, force=False, deadline=None):
            if acct["id"] == "a1":
                raise RuntimeError("boom")
            return {"groups": [], "models": []}

        agy.quota_for = fake
        out = agy.quota_all(make_store(3), force=True)
        self.assertIn("boom", out["a1"].get("error", ""))
        self.assertIn("a2", out)


class ReauthSelfHealTest(unittest.TestCase):
    """取回额度即证明凭据可用，必须清掉之前留下的重登标记。"""

    def test_successful_fetch_clears_requires_reauth(self):
        acct = {"id": "a1", "requires_reauth": True, "reauth_reason": "瞬时失败",
                "credential": {"token": {"access_token": "a", "refresh_token": "r"}}}
        old = agy._run_usage
        agy._run_usage = lambda cred: (cred, "Gemini Models\tWeekly Limit Remaining\t50%\t")
        try:
            agy.fetch_quota({"accounts": {"a1": acct}}, acct, persist=False)
        finally:
            agy._run_usage = old
        self.assertFalse(acct.get("requires_reauth"))
        self.assertNotIn("reauth_reason", acct)

    def test_repeated_reauth_still_marks_account(self):
        acct = {"id": "a1", "credential": {"token": {"access_token": "a", "refresh_token": "r"}}}

        def boom(cred):
            raise agy.ReauthNeeded("refresh_token 失效")

        old = agy._run_usage
        agy._run_usage = boom
        try:
            agy.fetch_quota({"accounts": {"a1": acct}}, acct, persist=False)
        finally:
            agy._run_usage = old
        self.assertTrue(acct.get("requires_reauth"))


class LoginPromptFastFailTest(unittest.TestCase):
    """官方 agy 的登录提示要立刻识别，不能白等到超时。"""

    def test_markers_detected(self):
        for line in ("Authentication required. Please visit the URL to log in:",
                     "open https://accounts.google.com/o/oauth2/auth?client_id=x",
                     "Please visit the URL to log in"):
            self.assertTrue(agy._login_prompted(line), line)

    def test_normal_output_not_mistaken(self):
        for line in ("Gemini Models\tWeekly Limit Remaining\t74%",
                     "Claude and GPT models\tFive Hour Limit Remaining\tdisabled"):
            self.assertFalse(agy._login_prompted(line), line)


class ReauthRetryTest(unittest.TestCase):
    """一次瞬时登录失败不该把好账号钉成「需重新登录」。"""

    def setUp(self):
        self._orig_once = agy._run_usage_once
        self._orig_sleep = agy.time.sleep
        self._env = {k: os.environ.pop(k, None) for k in ("AGYKEEP_TESTING", "TESTING")}
        agy.time.sleep = lambda _s: None

    def tearDown(self):
        agy._run_usage_once = self._orig_once
        agy.time.sleep = self._orig_sleep
        for k, v in self._env.items():
            if v is not None:
                os.environ[k] = v

    def test_retries_once_then_recovers(self):
        calls = {"n": 0}

        def flaky(cred):
            calls["n"] += 1
            if calls["n"] == 1:
                raise agy.ReauthNeeded("瞬时")
            return cred, "ok"

        agy._run_usage_once = flaky
        self.assertEqual(agy._run_usage({"token": {}})[1], "ok")
        self.assertEqual(calls["n"], 2)

    def test_gives_up_after_retry(self):
        calls = {"n": 0}

        def boom(cred):
            calls["n"] += 1
            raise agy.ReauthNeeded("一直失败")

        agy._run_usage_once = boom
        with self.assertRaises(agy.ReauthNeeded):
            agy._run_usage({"token": {}})
        self.assertEqual(calls["n"], agy._USAGE_REAUTH_RETRIES + 1)


class QuotaFetchLockTest(unittest.TestCase):
    """quota_for 的真实拉取在进程内互斥：并发请求不能同时启动多个官方 agy。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="agykeep-qlock-")
        self._saved = {name: getattr(agy, name) for name in
                       ("_QUOTA_CACHE_FILE", "_quota_cache", "_QUOTA_CACHE_LOADED",
                        "_QUOTA_SAVE_TS")}
        self._orig_fetch = agy.fetch_quota
        agy._QUOTA_CACHE_FILE = Path(self.tmp) / "quota_cache.json"
        agy._quota_cache = {}
        agy._QUOTA_CACHE_LOADED = True
        agy._QUOTA_SAVE_TS = 0.0

    def tearDown(self):
        agy.fetch_quota = self._orig_fetch
        for name, value in self._saved.items():
            setattr(agy, name, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parallel_quota_for_calls_do_not_overlap_fetches(self):
        inflight = {"now": 0, "peak": 0}
        guard = threading.Lock()

        def fake(store, acct, persist=False):
            with guard:
                inflight["now"] += 1
                inflight["peak"] = max(inflight["peak"], inflight["now"])
            time.sleep(0.05)
            with guard:
                inflight["now"] -= 1
            return {"groups": [], "models": [], "raw": {}}

        agy.fetch_quota = fake
        store = make_store(2)
        errors = []

        def worker(i):
            try:
                agy.quota_for(store, store["accounts"][f"a{i}"], force=True)
            except Exception as exc:  # noqa: BLE001 - 测试里要把线程异常带回主线程
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(inflight["peak"], 1)
        self.assertEqual(inflight["now"], 0)


if __name__ == "__main__":
    unittest.main()
