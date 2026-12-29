#!/usr/bin/env python3
"""`POST /api/quota/refresh` 异步刷新：立即返回、并发拉取、逐账号上报进度。"""
import http.client
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402

PATH_NAMES = ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "LIVE_TOKEN", "BACKUP_DIR",
              "PROFILE_DIR", "LOGIN_FLOWS_PATH", "QUOTA_HISTORY_PATH",
              "_QUOTA_CACHE_FILE")
TOKEN = "test-token-quota-refresh"


def acct(aid: str, email: str) -> dict:
    return {"id": aid, "email": email, "created_at": int(agy.now()),
            "credential": {"token": {"access_token": "ya29.fake", "refresh_token": "1//f",
                                     "expiry": agy.rfc3339(agy.now() + 3600)}}}


class QuotaRefreshSingleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agykeep-qr-"))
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
        store = agy.empty_store()
        store["accounts"]["a1"] = acct("a1", "a1@example.com")
        store["accounts"]["a2"] = acct("a2", "a2@example.com")
        agy.save_store(store)

        self.calls = {"one": [], "all": 0}
        self.gate = None
        self.barrier = None
        self.barrier_errors = []
        self._finish_before = None
        self._orig = {
            "quota_for": agy.quota_for, "quota_all": agy.quota_all,
            "record_quota_history": agy.record_quota_history,
            "notify_if_enabled": agy.notify_if_enabled,
            "_all_calls": agy._all_calls,
            "list_conversations": agy.list_conversations,
            "agy_daemon_status": agy.agy_daemon_status,
            "agy_version": agy.agy_version,
            "read_live_credential": agy.read_live_credential,
            "agy_running": agy.agy_running,
            "_log_files": agy._log_files,
        }

        def fake_quota_for(store_, acct_, force=False):
            self.calls["one"].append((acct_["id"], force))
            if self.gate is not None:
                self.gate.wait(3.0)
            if self.barrier is not None:
                try:
                    self.barrier.wait(timeout=2.0)
                except threading.BrokenBarrierError:
                    self.barrier_errors.append(acct_["id"])
            return {"groups": [], "models": [], "tier_kind": "pro", "has_5h": True}

        agy.quota_for = fake_quota_for
        agy.quota_all = lambda store_, force=False: (
            self.calls.__setitem__("all", self.calls["all"] + 1) or
            {"a1": {"groups": []}, "a2": {"groups": []}})
        agy.record_quota_history = lambda *a, **k: None
        agy.notify_if_enabled = lambda *a, **k: False
        agy._all_calls = lambda: []
        agy.list_conversations = lambda *a, **k: []
        agy.agy_daemon_status = lambda: {"running": False}
        agy.agy_version = lambda: "1.6.5"
        agy.read_live_credential = lambda: None
        agy.agy_running = lambda: []
        agy._log_files = lambda: []

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), agy.UIHandler)
        self.srv.agy_token = TOKEN
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        if self.gate is not None:
            self.gate.set()
        if self.barrier is not None:
            self.barrier.abort()
        if self._finish_before is not None:
            try:
                self.wait_idle(self._finish_before, timeout=5.0)
            except AssertionError:
                pass
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self._orig.items():
            setattr(agy, k, v)
        for k, v in self._paths.items():
            setattr(agy, k, v)
        agy._STORE_CACHE = None
        agy._STORE_MTIME_NS = -1

    def post(self, path: str) -> tuple:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", path, body="{}",
                         headers={agy.TOKEN_HEADER: TOKEN, "Content-Type": "application/json"})
            r = conn.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        finally:
            conn.close()

    def get(self, path: str) -> tuple:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", path, headers={agy.TOKEN_HEADER: TOKEN})
            r = conn.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        finally:
            conn.close()

    def wait_idle(self, before: float, timeout: float = 5.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = agy.quota_refresh_status()
            if (not st["pending"] and not st.get("finishing")
                    and st["finished_at"] != before):
                return st
            time.sleep(0.02)
        raise AssertionError("quota refresh did not finish: %r" % (agy.quota_refresh_status(),))

    def refresh(self, path: str) -> tuple:
        before = agy.quota_refresh_status()["finished_at"]
        status, data = self.post(path)
        if status == 200 and data.get("started", 0) > 0:
            self._finish_before = before
        return status, data

    def test_single_account_refresh_only_touches_that_account(self):
        status, data = self.refresh("/api/quota/refresh?id=a1")
        self.assertEqual(status, 200)
        self.assertTrue(data["async"])
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["started"], 1)
        self.assertEqual(data["already_running"], 0)
        self.assertEqual(data["pending"], ["a1"])
        self.wait_idle(self._finish_before)
        self.assertEqual(self.calls["one"], [("a1", True)])
        self.assertEqual(self.calls["all"], 0)

    def test_refresh_all_still_default(self):
        status, data = self.refresh("/api/quota/refresh")
        self.assertEqual(status, 200)
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["started"], 2)
        self.assertEqual(data["pending"], ["a1", "a2"])
        self.wait_idle(self._finish_before)
        self.assertEqual(sorted(self.calls["one"]), [("a1", True), ("a2", True)])
        self.assertEqual(self.calls["all"], 0)

    def test_unknown_id_returns_404(self):
        status, _ = self.post("/api/quota/refresh?id=nope")
        self.assertEqual(status, 404)

    def test_refresh_is_async_and_reports_progress(self):
        self.gate = threading.Event()
        before = agy.quota_refresh_status()["finished_at"]
        t0 = time.perf_counter()
        status, data = self.post("/api/quota/refresh?id=a1")
        elapsed = time.perf_counter() - t0
        self._finish_before = before
        self.assertEqual(status, 200)
        self.assertLess(elapsed, 1.0, "refresh endpoint blocked for %.2fs" % elapsed)
        self.assertEqual(data["started"], 1)
        self.assertEqual(data["pending"], ["a1"])

        deadline = time.time() + 2.0
        while not self.calls["one"] and time.time() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.calls["one"])
        self.assertEqual(agy.quota_refresh_status()["pending"], ["a1"])

        # 同一账号重复提交：不重复启动，返回 already_running。
        status, data = self.post("/api/quota/refresh?id=a1")
        self.assertEqual(status, 200)
        self.assertEqual(data["started"], 0)
        self.assertEqual(data["already_running"], 1)
        self.assertEqual(data["pending"], ["a1"])

        # 刷新期间 /api/state 暴露进行中的账号，前端据此逐账号更新。
        status, state = self.get("/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(state["quota_pending"])
        self.assertEqual(state["quota_refreshing"], ["a1"])
        rows = {a["id"]: a for a in state["accounts"]}
        self.assertTrue(rows["a1"]["quota_refreshing"])
        self.assertFalse(rows["a2"]["quota_refreshing"])

        self.gate.set()
        self.wait_idle(before)
        self.assertEqual(self.calls["one"], [("a1", True)])
        status, state = self.get("/api/state")
        self.assertEqual(status, 200)
        self.assertFalse(state["quota_pending"])
        self.assertEqual(state["quota_refreshing"], [])

    def test_multiple_accounts_refresh_concurrently(self):
        self.barrier = threading.Barrier(2)
        old = os.environ.get("AGYKEEP_QUOTA_WORKERS")
        os.environ["AGYKEEP_QUOTA_WORKERS"] = "2"
        try:
            status, data = self.refresh("/api/quota/refresh")
            self.assertEqual(status, 200)
            self.assertEqual(data["started"], 2)
            self.wait_idle(self._finish_before)
        finally:
            if old is None:
                os.environ.pop("AGYKEEP_QUOTA_WORKERS", None)
            else:
                os.environ["AGYKEEP_QUOTA_WORKERS"] = old
        self.assertEqual(self.barrier_errors, [])
        self.assertEqual(sorted(self.calls["one"]), [("a1", True), ("a2", True)])

    def test_worker_count_env_is_clamped(self):
        old = os.environ.get("AGYKEEP_QUOTA_WORKERS")
        try:
            os.environ["AGYKEEP_QUOTA_WORKERS"] = "99"
            self.assertEqual(agy._quota_worker_count(), agy._QUOTA_REFRESH_WORKERS_MAX)
            os.environ["AGYKEEP_QUOTA_WORKERS"] = "0"
            self.assertEqual(agy._quota_worker_count(), 1)
            os.environ["AGYKEEP_QUOTA_WORKERS"] = "bad"
            self.assertEqual(agy._quota_worker_count(), agy._QUOTA_REFRESH_WORKERS_DEFAULT)
        finally:
            if old is None:
                os.environ.pop("AGYKEEP_QUOTA_WORKERS", None)
            else:
                os.environ["AGYKEEP_QUOTA_WORKERS"] = old

    def test_partial_failure_is_reported_in_refresh_last(self):
        def fake(store_, acct_, force=False):
            self.calls["one"].append((acct_["id"], force))
            if acct_["id"] == "a2":
                return {"error": "上游 EOF", "groups": [], "plan": None, "tier": None}
            return {"groups": [], "models": [], "tier_kind": "pro", "has_5h": True}

        agy.quota_for = fake
        status, data = self.refresh("/api/quota/refresh")
        self.assertEqual(status, 200)
        self.assertEqual(data["started"], 2)
        self.wait_idle(self._finish_before)
        st = agy.quota_refresh_status()
        self.assertEqual(st["last_count"], 2)
        self.assertEqual(st["last_failed"], 1)
        status, state = self.get("/api/state")
        self.assertEqual(status, 200)
        self.assertFalse(state["quota_pending"])
        last = state["quota_refresh_last"]
        self.assertEqual(last["count"], 2)
        self.assertEqual(last["failed"], 1)
        self.assertGreater(last["finished_at"], 0)

    def test_pending_stays_true_until_finish_updates_last(self):
        entered = threading.Event()
        release = threading.Event()
        orig_finish = agy._finish_quota_refresh

        def slow_finish(store_, results):
            entered.set()
            release.wait(3.0)
            orig_finish(store_, results)

        agy._finish_quota_refresh = slow_finish
        try:
            status, data = self.refresh("/api/quota/refresh?id=a1")
            self.assertEqual(status, 200)
            self.assertTrue(entered.wait(2.0), "finish hook was not entered")
            self.assertTrue(agy.quota_refresh_status()["finishing"])
            self.assertEqual(agy.quota_refresh_status()["pending"], [])
            status, state = self.get("/api/state")
            self.assertEqual(status, 200)
            # pending 已清空但收尾还没写完 last：此时仍应视为刷新中，避免前端提前收尾。
            self.assertTrue(state["quota_pending"])
            self.assertEqual(state["quota_refreshing"], [])
            release.set()
            self.wait_idle(self._finish_before)
        finally:
            release.set()
            agy._finish_quota_refresh = orig_finish
        status, state = self.get("/api/state")
        self.assertEqual(status, 200)
        self.assertFalse(state["quota_pending"])
        self.assertEqual(state["quota_refresh_last"]["count"], 1)
        self.assertEqual(state["quota_refresh_last"]["failed"], 0)


if __name__ == "__main__":
    unittest.main()
