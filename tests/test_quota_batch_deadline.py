#!/usr/bin/env python3
"""整批额度刷新总时限：超预算不再启动新账号，排队与拉取共享剩余预算。"""
import io
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402


def make_store(count: int = 3) -> dict:
    return {"active": "a0", "accounts": {
        f"a{i}": {"id": f"a{i}", "email": f"a{i}@example.com"} for i in range(count)}}


class QuotaBatchDeadlineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="agykeep-batch-deadline-")
        self._saved = {name: getattr(agy, name) for name in
                       ("_QUOTA_CACHE_FILE", "_quota_cache", "_QUOTA_CACHE_LOADED",
                        "_QUOTA_SAVE_TS")}
        agy._QUOTA_CACHE_FILE = Path(self.tmp) / "quota_cache.json"
        agy._quota_cache = {}
        agy._QUOTA_CACHE_LOADED = True
        agy._QUOTA_SAVE_TS = 0.0

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(agy, name, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_batch_does_not_fetch_after_budget_is_spent(self):
        clock = {"now": 1000.0}
        fetch_calls = []

        def fake_monotonic():
            return clock["now"]

        def fake_fetch(store, acct, persist=False, timeout=None,
                       timeout_error=None):
            fetch_calls.append((acct["id"], timeout))
            clock["now"] += 60.0
            return {"groups": [], "models": []}

        with mock.patch("agykeep.quota.time.monotonic", fake_monotonic), \
                mock.patch.object(agy, "fetch_quota", side_effect=fake_fetch):
            out = agy.quota_all(make_store(3), force=True, total_timeout=50)

        self.assertEqual(fetch_calls, [("a0", 50.0)])
        self.assertNotIn("error", out["a0"])
        for aid in ("a1", "a2"):
            self.assertEqual(out[aid].get("error"), agy._QUOTA_ALL_TIMEOUT_ERROR)
            self.assertIn("_ts", out[aid])
        self.assertEqual(agy.cached_quotas(make_store(3))["a1"].get("error"),
                         agy._QUOTA_ALL_TIMEOUT_ERROR)

    def test_batch_uses_one_shared_deadline(self):
        seen = []

        def fake_quota_for(store, acct, force=False, *, deadline=None):
            seen.append((acct["id"], force, deadline))
            return {"groups": [], "models": []}

        before = time.monotonic()
        with mock.patch.object(agy, "quota_for", side_effect=fake_quota_for):
            agy.quota_all(make_store(2), force=True, total_timeout=30)
        after = time.monotonic()

        self.assertEqual([(aid, force) for aid, force, _deadline in seen],
                         [("a0", True), ("a1", True)])
        deadlines = [deadline for _aid, _force, deadline in seen]
        self.assertEqual(len(set(deadlines)), 1)
        self.assertGreaterEqual(deadlines[0], before + 30)
        self.assertLessEqual(deadlines[0], after + 30)

    def test_quota_for_expired_deadline_skips_fetch(self):
        store = make_store(1)
        fetch = mock.Mock()
        with mock.patch.object(agy, "fetch_quota", fetch):
            out = agy.quota_for(store, store["accounts"]["a0"], force=True,
                                deadline=time.monotonic() - 1)

        fetch.assert_not_called()
        self.assertEqual(out.get("error"), agy._QUOTA_ALL_TIMEOUT_ERROR)
        self.assertIn("_ts", out)

    def test_lock_wait_consumes_batch_deadline(self):
        store = make_store(1)
        acct = store["accounts"]["a0"]
        fetch = mock.Mock(return_value={"groups": [], "models": []})
        self.assertTrue(agy._QUOTA_REFRESH_LOCK.acquire(timeout=1))
        try:
            started = time.monotonic()
            with mock.patch.object(agy, "fetch_quota", fetch):
                out = agy.quota_for(store, acct, force=True,
                                    deadline=started + 0.05)
            elapsed = time.monotonic() - started
        finally:
            agy._QUOTA_REFRESH_LOCK.release()

        fetch.assert_not_called()
        self.assertEqual(out.get("error"), agy._QUOTA_ALL_TIMEOUT_ERROR)
        self.assertGreaterEqual(elapsed, 0.03)
        self.assertLess(elapsed, 2.0)

    def test_fetch_gets_remaining_budget_and_batch_error(self):
        store = make_store(1)
        acct = store["accounts"]["a0"]
        seen = {}

        def fake_fetch(store, acct, persist=False, timeout=None,
                       timeout_error=None):
            seen.update(persist=persist, timeout=timeout,
                        timeout_error=timeout_error)
            return {"groups": [], "models": [], "plan": None, "tier": None}

        before = time.monotonic()
        with mock.patch.object(agy, "fetch_quota", side_effect=fake_fetch):
            out = agy.quota_for(store, acct, force=True, deadline=before + 5.0)

        self.assertTrue(seen["persist"])
        self.assertGreater(seen["timeout"], 0.0)
        self.assertLessEqual(seen["timeout"], 5.0)
        self.assertEqual(seen["timeout_error"], agy._QUOTA_ALL_TIMEOUT_ERROR)
        self.assertNotIn("error", out)
        self.assertIn("_ts", out)


class _TimeoutProc:
    def __init__(self):
        self.pid = 4242
        self.stdout = io.StringIO("")
        self.stderr = io.StringIO("")
        self.wait_calls = []

    def wait(self, timeout=None):
        self.wait_calls.append(timeout)
        if len(self.wait_calls) == 1:
            raise subprocess.TimeoutExpired("agy", timeout)
        return 1


class UsageOnceTimeoutTest(unittest.TestCase):
    def _run_and_capture(self, **kwargs):
        proc = _TimeoutProc()
        with mock.patch("agykeep.quota.subprocess.Popen", return_value=proc), \
                mock.patch("agykeep.quota._kill_usage_process") as kill, \
                mock.patch("agykeep.quota.mod_conversations.agy_binary",
                           return_value="agy"):
            with self.assertRaises(RuntimeError) as caught:
                agy._run_usage_once({"token": {}}, **kwargs)
        kill.assert_called_once_with(proc)
        return str(caught.exception), proc.wait_calls

    def test_caller_timeout_message_is_used(self):
        message, waits = self._run_and_capture(
            timeout=0.01, timeout_error=agy._QUOTA_ALL_TIMEOUT_ERROR)
        self.assertEqual(message, agy._QUOTA_ALL_TIMEOUT_ERROR)
        self.assertEqual(waits, [0.01, None])

    def test_default_timeout_keeps_90s_message(self):
        message, waits = self._run_and_capture()
        self.assertEqual(message, "官方 agy -p /usage 超时（90s）")
        self.assertEqual(waits, [90, None])


if __name__ == "__main__":
    unittest.main()
