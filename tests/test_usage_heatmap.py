#!/usr/bin/env python3
"""全年热力图、单日详情与日期区间筛选回归。"""
from __future__ import annotations

import http.client
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402
from agykeep import (calls, quota_stats, request_log, usage_events,  # noqa: E402
                     usage_export, usage_heatmap, usage_hours)

TODAY = datetime.now().date()


def day_key(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).strftime("%Y-%m-%d")


def day_data(inp=0, cached=0, out=0, thoughts=0, cost=0.0, saved=0.0,
             runs=1, hours=None, model="gemini-4-neon"):
    return {
        "in": inp, "cached": cached, "out": out, "thoughts": thoughts,
        "cost": cost, "saved": saved,
        "models": {model: {"in": inp, "cached": cached, "out": out,
                           "thoughts": thoughts, "runs": runs,
                           "cost": cost, "saved": saved}} if model else {},
        "hours": hours if hours is not None else [0] * 24,
    }


def make_usage(labels, days):
    totals = {"in": 0, "cached": 0, "out": 0, "thoughts": 0, "runs": 0,
              "cost": 0.0, "saved": 0.0}
    for key in labels:
        dv = days.get(key) or {}
        for k in ("in", "cached", "out", "thoughts"):
            totals[k] += int(dv.get(k) or 0)
        totals["runs"] += sum(int((m or {}).get("runs") or 0)
                              for m in (dv.get("models") or {}).values())
        totals["cost"] += float(dv.get("cost") or 0)
        totals["saved"] += float(dv.get("saved") or 0)
    return {
        "ok": True, "days": len(labels), "all": False,
        "day_labels": labels, "days_data": days,
        "model_labels": {"gemini-4-neon": "Gemini 4 Neon"},
        "totals": totals, "total_tokens": totals["in"] + totals["cached"] + totals["out"] + totals["thoughts"],
        "cache_hit_rate": None, "files_failed": 0, "price_version": "v-test",
    }


class UsageRangeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agykeep-range-"))
        (self.tmp / "conv.db").write_bytes(b"")
        self._orig = {
            "dirs": usage_hours._agy_conv_dirs,
            "load": usage_hours.mod_usage_events._load_agy_conv_usage,
            "cache": agy.USAGE_CACHE_FILE,
        }
        d1, d2, d3 = day_key(-2), day_key(-1), day_key(-5)
        self.d1, self.d2, self.d3 = d1, d2, d3
        self.payload = {
            "project": "/home/me/proj-range",
            "days": {
                d1: day_data(100, 300, 50, 10, cost=0.5, saved=0.1, runs=1, hours=[5] * 24),
                d2: day_data(200, 400, 60, 20, cost=0.8, saved=0.2, runs=2),
                d3: day_data(999, 0, 0, 0, cost=9.0, runs=3),
            },
            "events": [(1800000000, "gemini-4-neon", 100, 50, 300, 10, 2.0, 0.5)],
        }
        usage_hours._agy_conv_dirs = lambda: [str(self.tmp)]
        usage_hours.mod_usage_events._load_agy_conv_usage = lambda path: self.payload
        agy.USAGE_CACHE_FILE = self.tmp / "usage-cache.json"
        agy._USAGE_DISK.update({"loaded": True, "dirty": False})
        agy._AGY_USAGE_FILE_CACHE = {}
        agy._AGY_USAGE_AGG.clear()
        agy._REQ_FILE_CACHE = {}

    def tearDown(self):
        usage_hours._agy_conv_dirs = self._orig["dirs"]
        usage_hours.mod_usage_events._load_agy_conv_usage = self._orig["load"]
        agy.USAGE_CACHE_FILE = self._orig["cache"]
        agy._USAGE_DISK.update({"loaded": False, "dirty": False})
        agy._AGY_USAGE_FILE_CACHE = {}
        agy._AGY_USAGE_AGG.clear()

    def test_agy_token_usage_date_range_filters_and_recomputes(self):
        out = usage_hours.agy_token_usage(0, start=self.d1, end=self.d2)
        self.assertEqual(out["start"], self.d1)
        self.assertEqual(out["end"], self.d2)
        self.assertEqual(out["days"], 2)
        self.assertFalse(out["all"])
        self.assertEqual(out["day_labels"], [self.d1, self.d2])
        self.assertEqual(set(out["days_data"]), {self.d1, self.d2})
        self.assertEqual(out["totals"]["in"], 300)
        self.assertEqual(out["totals"]["cached"], 700)
        self.assertEqual(out["totals"]["runs"], 3)
        self.assertGreater(out["days_data"][self.d1]["cost"], 0)
        self.assertAlmostEqual(out["totals"]["cost"],
                               round(sum(d["cost"] for d in out["days_data"].values()), 2),
                               places=2)
        self.assertEqual(len(out["models"]), 1)
        self.assertEqual(out["models"][0]["in"], 300)
        self.assertEqual(out["projects"][0]["name"], "proj-range")
        self.assertEqual(out["projects"][0]["tokens"], 300 + 700 + 110 + 30)
        # 结果缓存键按区间隔离，不污染近 2 天窗口
        p2 = usage_hours.agy_token_usage(2, force=True)
        self.assertEqual(len(p2["day_labels"]), 2)
        self.assertEqual(p2["day_labels"][-1], day_key(0))
        self.assertNotEqual(p2["totals"]["in"], out["totals"]["in"])

        reversed_out = usage_hours.agy_token_usage(0, start=self.d2, end=self.d1)
        self.assertEqual(reversed_out["day_labels"], [self.d1, self.d2])
        single = usage_hours.agy_token_usage(7, start=self.d2, end=self.d2)
        self.assertEqual(single["days"], 1)
        self.assertEqual(single["totals"]["in"], 200)

    def test_agy_token_usage_range_invalid_and_future(self):
        with self.assertRaises(ValueError):
            usage_hours.agy_token_usage(7, start="2026/12/01", end=self.d1)
        with self.assertRaises(ValueError):
            usage_hours.agy_token_usage(7, start="2000-01-01", end="2030-01-01")
        future = day_key(10)
        out = usage_hours.agy_token_usage(7, start=future, end=future)
        self.assertEqual(out["end"], day_key(0))       # 未来日期夹到今天
        self.assertEqual(out["days"], 1)

    def test_agy_token_events_date_range(self):
        d1, d2 = self.d1, self.d2
        evs = [
            (datetime.strptime(d1, "%Y-%m-%d").timestamp() + 3600, "gemini-4-neon", 100, 50, 300, 10, 2.0, 0.5),
            (datetime.strptime(d2, "%Y-%m-%d").timestamp() + 3600, "gemini-4-neon", 200, 60, 400, 20, 3.0, 0.8),
        ]
        payload = dict(self.payload, events=evs)
        usage_hours.mod_usage_events._load_agy_conv_usage = lambda path: payload
        agy._AGY_USAGE_FILE_CACHE = {}
        agy._AGY_USAGE_AGG.clear()
        out = usage_hours.mod_usage_events.agy_token_events(0, limit=50, start=d2, end=d2)
        self.assertEqual(len(out["rows"]), 1)
        self.assertEqual(out["rows"][0]["input"], 200)
        self.assertEqual(out["rows"][0]["model"], "gemini-4-neon")

    def test_request_log_rows_date_range(self):
        # _load_agy_conv_requests 需要一个 transcript 与 db；直接用假行替换解析函数。
        # 同时把 transcript 的 mtime 设为区间开始前 2 小时，验证 mtime 预筛不会
        # 因时钟偏移/cp -p 回拨漏掉当天事件（预筛余量为 24 小时）。
        conv = self.tmp / "conversations"
        conv.mkdir()
        cid = "aaaaaaaa-1111-4111-8111-111111111111"
        (conv / (cid + ".db")).write_bytes(b"")
        transcript = self.tmp / "brain" / cid / ".system_generated" / "logs" / "transcript_full.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("")
        day2_start = datetime.strptime(self.d2, "%Y-%m-%d").timestamp()
        transcript.touch()
        os.utime(transcript, (day2_start - 7200, day2_start - 7200))
        usage_hours._agy_conv_dirs = lambda: [str(conv)]
        fake_rows = [
            {"ts": int(datetime.strptime(self.d1, "%Y-%m-%d").timestamp()) + 100,
             "model": "gemini-4-neon", "model_label": "Gemini 4 Neon", "status": 200,
             "input": 1, "output": 1, "cached": 0, "cache_write": 0, "cost": 0.01,
             "input_cost": 0.01, "read_cost": 0, "write_cost": 0, "output_cost": 0,
             "hit_rate": 0.0, "speed": None, "first": None, "total": None,
             "conv": "c", "step": 0, "project": ""},
            {"ts": int(datetime.strptime(self.d2, "%Y-%m-%d").timestamp()) + 100,
             "model": "gemini-4-neon", "model_label": "Gemini 4 Neon", "status": 200,
             "input": 2, "output": 2, "cached": 0, "cache_write": 0, "cost": 0.02,
             "input_cost": 0.02, "read_cost": 0, "write_cost": 0, "output_cost": 0,
             "hit_rate": 0.0, "speed": None, "first": None, "total": None,
             "conv": "c", "step": 1, "project": ""},
        ]
        with mock.patch.object(request_log, "_load_agy_conv_requests", return_value=fake_rows):
            rows, meta = request_log.agy_request_log_rows(days=0, start=self.d2, end=self.d2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["input"], 2)
        self.assertEqual((meta["start"], meta["end"]), (self.d2, self.d2))
        with mock.patch.object(request_log, "_load_agy_conv_requests", return_value=fake_rows):
            rows2, meta2 = request_log.agy_request_log_rows(days=0, start=self.d1, end=self.d2)
        self.assertEqual(len(rows2), 2)
        self.assertEqual(meta2["days"], 2)


class HeatmapUnitTest(unittest.TestCase):
    def test_heatmap_payload_metrics_and_week_grid(self):
        labels = [day_key(-3), day_key(-2), day_key(-1), day_key(0)]
        days = {
            labels[1]: day_data(1000, 3000, 500, 100, cost=1.25, runs=2),
            labels[2]: day_data(0, 0, 0, 0, cost=0.0, runs=0, model=""),
        }
        with mock.patch.object(usage_hours, "agy_token_usage", return_value=make_usage(labels, days)):
            out = usage_heatmap.heatmap_payload()
        self.assertTrue(out["ok"])
        self.assertEqual(out["start"], labels[0])
        self.assertEqual(out["end"], labels[-1])
        self.assertEqual(out["today"], labels[-1])
        self.assertEqual(len(out["days"]), 4)
        first_dow = datetime.strptime(labels[0], "%Y-%m-%d").weekday()
        self.assertEqual(out["first_dow"], first_dow)
        self.assertEqual(out["weeks"], (4 + first_dow + 6) // 7)
        active = out["days"][1]
        self.assertEqual(active["tokens"], 4600)
        self.assertEqual(active["runs"], 2)
        self.assertEqual(active["cost"], 1.25)
        self.assertEqual(active["hit_rate"], 75.0)
        self.assertEqual(active["date"], labels[1])
        self.assertEqual(out["active_days"], 1)
        self.assertEqual(out["max_tokens"], 4600)
        self.assertEqual(out["total_tokens"], 4600)
        self.assertEqual(out["total_runs"], 2)
        self.assertEqual(out["total_cost"], 1.25)
        self.assertEqual(out["files_failed"], 0)
        self.assertEqual(out["days"][0]["tokens"], 0)
        self.assertEqual(out["days"][2]["hit_rate"], None)

    def test_heatmap_payload_365_days_is_53_weeks(self):
        start = TODAY - timedelta(days=364)
        labels = [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(365)]
        with mock.patch.object(usage_hours, "agy_token_usage",
                               return_value=make_usage(labels, {})) as m:
            out = usage_heatmap.heatmap_payload()
        m.assert_called_once_with(365)
        self.assertEqual(len(out["days"]), 365)
        self.assertEqual(out["weeks"], 53)
        self.assertEqual(out["first_dow"], start.weekday())
        self.assertEqual(out["active_days"], 0)
        self.assertEqual(out["max_tokens"], 0)

    def test_usage_payload_forwards_date_range(self):
        d1, d2 = day_key(-2), day_key(-1)
        tokens = {"days": 2, "start": d1, "end": d2, "totals": {"in": 1, "out": 0,
                  "cached": 0, "thoughts": 0, "runs": 1, "cost": 0.0, "saved": 0.0},
                  "day_labels": [d1, d2], "days_data": {}, "models": []}
        events = {"rows": [], "performance": [], "total": 1}
        stats = {"accounts": {}, "days": [d1, d2], "totals": {}, "days_global": {}}
        with mock.patch.object(usage_hours, "agy_token_usage", return_value=tokens) as tok, \
             mock.patch.object(usage_events, "agy_token_events", return_value=events) as ev, \
             mock.patch.object(calls, "_all_calls", return_value=[]), \
             mock.patch.object(calls, "_calls_stats", return_value=stats), \
             mock.patch.object(quota_stats, "quota_history_trend", return_value={}):
            out = usage_hours.usage_payload(agy.empty_store(), {}, start=d1, end=d2)
        tok.assert_called_once_with(0, start=d1, end=d2)
        ev.assert_called_once_with(0, limit=600, start=d1, end=d2)
        self.assertTrue(out["range"])
        self.assertEqual((out["start"], out["end"], out["days"]), (d1, d2, 2))
        self.assertEqual(out["tokens"]["start"], d1)

    def test_heatmap_payload_empty(self):
        with mock.patch.object(usage_hours, "agy_token_usage",
                               return_value={"day_labels": [], "days_data": {}}):
            out = usage_heatmap.heatmap_payload()
        self.assertEqual(out["days"], [])
        self.assertEqual(out["weeks"], 53)
        self.assertEqual(out["start"], "")
        self.assertEqual(out["today"], TODAY.strftime("%Y-%m-%d"))

    def test_day_payload_with_request_log_and_hourly(self):
        key = day_key(-1)
        hours = [0] * 24
        hours[9] = 1000
        hours[21] = 500
        day = day_data(1000, 3000, 500, 100, cost=1.25, saved=0.5, runs=2, hours=hours)
        use = make_usage([key], {key: day})
        req_rows = [{"cost": 0.1}, {"cost": 0.2}]
        with mock.patch.object(usage_hours, "agy_token_usage", return_value=use) as tok, \
             mock.patch.object(request_log, "agy_request_log_rows", return_value=(req_rows, {})) as rl, \
             mock.patch.object(request_log, "_req_aggregate",
                               return_value={"cost": 0.12, "hit_rate": 80.0, "speed": 42.0}):
            out = usage_heatmap.day_payload(key)
        tok.assert_called_once_with(0, start=key, end=key)
        rl.assert_called_once_with(days=0, start=key, end=key)
        self.assertEqual(out["date"], key)
        self.assertEqual(out["tokens"], 4600)
        self.assertEqual(out["runs"], 2)
        self.assertEqual(out["cost"], 1.25)
        self.assertEqual(out["saved"], 0.5)
        self.assertEqual(out["cache_hit_rate"], 75.0)
        self.assertEqual(out["hours"][9], 1000)
        self.assertEqual(len(out["hours"]), 24)
        self.assertTrue(out["has_hourly"])
        self.assertEqual(out["requests"], 2)
        self.assertEqual(out["requests_source"], "log")
        self.assertTrue(out["request_log"]["available"])
        self.assertEqual(out["request_log"]["cost"], 0.12)
        self.assertEqual(out["request_log"]["hit_rate"], 80.0)
        self.assertEqual(out["models"][0]["model"], "gemini-4-neon")
        self.assertEqual(out["models"][0]["label"], "Gemini 4 Neon")
        self.assertEqual(out["models"][0]["tokens"], 4600)
        self.assertFalse(out["empty"])
        self.assertFalse(out["detail_only_daily"])
        self.assertTrue(out["has_detail"])

    def test_day_payload_fallback_without_request_log_or_hourly(self):
        key = day_key(-2)
        day = day_data(1000, 1000, 100, 0, cost=0.3, runs=3, model="claude-x")
        use = make_usage([key], {key: day})
        with mock.patch.object(usage_hours, "agy_token_usage", return_value=use), \
             mock.patch.object(request_log, "agy_request_log_rows", return_value=([], {})), \
             mock.patch.object(request_log, "_req_aggregate", return_value={}):
            out = usage_heatmap.day_payload(key)
        self.assertEqual(out["requests"], 3)
        self.assertEqual(out["requests_source"], "runs")
        self.assertFalse(out["request_log"]["available"])
        self.assertFalse(out["has_hourly"])
        self.assertTrue(out["detail_only_daily"])
        self.assertTrue(out["has_detail"] is False)
        self.assertFalse(out["empty"])
        self.assertIn("保留期", out["note"])
        self.assertEqual(out["models"][0]["label"], "Claude X")
        self.assertEqual(out["cache_hit_rate"], 50.0)

    def test_day_payload_empty_and_invalid(self):
        key = day_key(-3)
        with mock.patch.object(usage_hours, "agy_token_usage",
                               return_value=make_usage([key], {})), \
             mock.patch.object(request_log, "agy_request_log_rows", return_value=([], {})):
            out = usage_heatmap.day_payload(key)
        self.assertTrue(out["empty"])
        self.assertFalse(out["detail_only_daily"])
        self.assertFalse(out["has_detail"])
        self.assertEqual(out["tokens"], 0)
        self.assertIsNone(out["cache_hit_rate"])
        for bad in ("2026/01/01", "bad", "", (TODAY + timedelta(days=1)).strftime("%Y-%m-%d")):
            with self.assertRaises(ValueError):
                usage_heatmap.day_payload(bad)


PATH_NAMES = ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "LIVE_TOKEN", "BACKUP_DIR",
              "PROFILE_DIR", "LOGIN_FLOWS_PATH", "QUOTA_HISTORY_PATH")
TOKEN = "test-token-usage-heatmap"


class UsageHeatmapApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agykeep-heat-api-"))
        self._paths = {n: getattr(agy, n) for n in PATH_NAMES}
        agy.CONFIG_DIR = self.tmp
        agy.STORE_PATH = self.tmp / "accounts.json"
        agy.LOCK_PATH = self.tmp / "lock"
        agy.LIVE_TOKEN = self.tmp / "antigravity-oauth-token"
        agy.BACKUP_DIR = self.tmp / "backups"
        agy.PROFILE_DIR = self.tmp / "profiles"
        agy.LOGIN_FLOWS_PATH = self.tmp / "login_flows.json"
        agy.QUOTA_HISTORY_PATH = self.tmp / "quota_history.jsonl"
        agy._STORE_CACHE = None
        agy._STORE_MTIME_NS = -1
        agy.save_store(agy.empty_store())
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), agy.UIHandler)
        self.srv.agy_token = TOKEN
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self._paths.items():
            setattr(agy, k, v)
        agy._STORE_CACHE = None
        agy._STORE_MTIME_NS = -1

    def request(self, path: str, token: bool = True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {agy.TOKEN_HEADER: TOKEN} if token else {}
            conn.request("GET", path, headers=headers)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def test_heatmap_and_day_endpoints(self):
        status, body = self.request("/api/usage/heatmap", token=False)
        self.assertEqual(status, 401)
        canned = {"ok": True, "days": [], "weeks": 53, "first_dow": 0, "today": day_key(0)}
        with mock.patch.object(usage_heatmap, "heatmap_payload", return_value=canned) as hp:
            status, body = self.request("/api/usage/heatmap")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["weeks"], 53)
        hp.assert_called_once_with()
        canned_day = {"ok": True, "date": day_key(-1), "tokens": 10}
        with mock.patch.object(usage_heatmap, "day_payload", return_value=canned_day) as dp:
            status, body = self.request("/api/usage/day?date=" + day_key(-1))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["tokens"], 10)
        dp.assert_called_once_with(day_key(-1))
        with mock.patch.object(usage_heatmap, "day_payload", side_effect=ValueError("bad date")):
            status, body = self.request("/api/usage/day?date=bad")
        self.assertEqual(status, 400)
        self.assertIn("bad date", json.loads(body)["error"])

    def test_usage_range_validation_and_forwarding(self):
        seen = {}
        canned = {"ok": True, "range": True, "days": 2, "hours": 0,
                  "start": day_key(-2), "end": day_key(-1), "tokens": {}}

        def fake_payload(store, quotas, days=7, hours=0, start="", end=""):
            seen.update(days=days, hours=hours, start=start, end=end)
            return canned

        with mock.patch.object(usage_hours, "usage_payload", side_effect=fake_payload):
            status, body = self.request("/api/usage?start=%s&end=%s" % (day_key(-2), day_key(-1)))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["range"], True)
        self.assertEqual(seen, {"days": 2, "hours": 0, "start": day_key(-2), "end": day_key(-1)})
        for query in ("?start=" + day_key(-1), "?start=bad&end=" + day_key(-1),
                      "?start=%s&end=%s" % (day_key(-1), day_key(-2))):
            status, body = self.request("/api/usage" + query)
            self.assertEqual(status, 400)
            self.assertIn("start/end", json.loads(body)["error"])

    def test_export_range_forwarding(self):
        canned = {"ok": True, "days": 2, "hours": 0, "start": day_key(-2), "end": day_key(-1),
                  "rows": [], "data": b"csv", "content_type": "text/csv; charset=utf-8",
                  "filename": "x.csv", "format": "csv"}
        with mock.patch.object(usage_export, "build_export", return_value=canned) as be:
            status, body = self.request(
                "/api/usage/export?format=csv&start=%s&end=%s&model=m1" % (day_key(-2), day_key(-1)))
        self.assertEqual(status, 200)
        self.assertEqual(body, b"csv")
        kwargs = be.call_args.kwargs
        self.assertEqual((kwargs["start"], kwargs["end"]), (day_key(-2), day_key(-1)))
        self.assertEqual(kwargs["model"], "m1")
        status, _body = self.request("/api/usage/export?format=csv&start=bad&end=" + day_key(-1))
        self.assertEqual(status, 400)
        with mock.patch.object(usage_export, "build_export", return_value=canned) as be:
            status, _body = self.request(
                "/api/usage/export?format=csv&start=%s&end=%s&scope=all" % (day_key(-2), day_key(-1)))
        self.assertEqual(status, 200)
        kwargs = be.call_args.kwargs
        self.assertIsNone(kwargs["start"])
        self.assertIsNone(kwargs["end"])
        self.assertEqual(kwargs["days"], 0)


if __name__ == "__main__":
    unittest.main()
