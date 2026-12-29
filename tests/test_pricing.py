#!/usr/bin/env python3
"""自定义定价（pricing.json）、models.dev 导入与改价后历史补算回归。"""
from __future__ import annotations

import gzip
import http.client
import http.server
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402
from agykeep import pricing, request_log, usage_export, usage_hours  # noqa: E402

NOW = time.time()


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pb(field: int, wire: int, val) -> bytes:
    head = _varint(field << 3 | wire)
    if wire == 0:
        return head + _varint(int(val))
    if isinstance(val, str):
        val = val.encode()
    return head + _varint(len(val)) + val


def _duration(ms: int) -> bytes:
    return _pb(1, 0, ms // 1000) + _pb(2, 0, (ms % 1000) * 1_000_000)


def _gen_data(model: str) -> bytes:
    payload = (_pb(11, 2, _duration(1200)) + _pb(12, 2, _duration(1800)) +
               _pb(19, 2, model) + _pb(21, 2, model.replace("-", " ").title()))
    return _pb(1, 2, payload)


def _step_meta(step: int, gen: int) -> bytes:
    return _pb(20, 2, _pb(2, 0, step) + _pb(3, 0, gen))


def build_request_fixture(root: Path, conv: str, ts: int, inp: int, out: int,
                          cached: int, model: str) -> None:
    conv_dir = root / "conversations"
    conv_dir.mkdir(parents=True, exist_ok=True)
    logs = root / "brain" / conv / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))
    (logs / "transcript_full.jsonl").write_text(json.dumps({
        "step_index": 0, "source": "MODEL", "type": "PLANNER_RESPONSE",
        "status": "DONE", "created_at": created,
        "input_tokens": inp, "output_tokens": out, "cache_read_tokens": cached,
    }) + "\n", encoding="utf-8")
    con = sqlite3.connect(str(conv_dir / (conv + ".db")))
    try:
        con.execute("CREATE TABLE gen_metadata(idx INTEGER, data BLOB, size INTEGER)")
        con.execute("CREATE TABLE steps(idx INTEGER, step_type INTEGER, metadata BLOB)")
        data = _gen_data(model)
        con.execute("INSERT INTO gen_metadata VALUES (?,?,?)", (0, data, len(data)))
        con.execute("INSERT INTO steps VALUES (?,?,?)", (0, 15, _step_meta(0, 0)))
        con.commit()
    finally:
        con.close()


class PricingTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agykeep-pricing-"))
        self._orig_config = agy.CONFIG_DIR
        agy.CONFIG_DIR = self.tmp / "cfg"
        agy.CONFIG_DIR.mkdir()
        pricing.clear_prices()
        self._usage_agg_before = None
        if hasattr(agy, "_AGY_USAGE_AGG"):
            self._usage_agg_before = agy._AGY_USAGE_AGG
        agy._AGY_USAGE_AGG = {}
        agy._REQ_FILE_CACHE = {}

    def tearDown(self):
        pricing.clear_prices()
        agy.CONFIG_DIR = self._orig_config
        if self._usage_agg_before is not None:
            agy._AGY_USAGE_AGG = self._usage_agg_before
        agy._REQ_FILE_CACHE = {}


class PricingResolveTest(PricingTestBase):
    def test_builtin_and_fallback(self):
        gem = pricing.price_details("gemini-4-neon-high")
        self.assertEqual(gem["source"], "builtin")
        self.assertEqual(gem["matched"], "gemini")
        self.assertEqual((gem["input"], gem["output"], gem["cache_read"], gem["cache_write"]),
                         (1.5, 9.0, 0.15, 0.0))
        opus = pricing.price_details("claude-opus-5-5-high")
        self.assertEqual((opus["source"], opus["matched"]), ("builtin", "claude-opus"))
        self.assertEqual(opus["input"], 15.0)
        unk = pricing.price_details("totally-unknown-model")
        self.assertEqual(unk["source"], "fallback")
        self.assertEqual((unk["input"], unk["output"], unk["cache_read"], unk["cache_write"]),
                         (1.5, 9.0, 0.15, 0.0))
        self.assertEqual(agy._model_price("gemini-4-neon"), (1.5, 9.0, 0.15))

    def test_custom_exact_suffix_prefix_and_separator_normalization(self):
        pricing.save_prices([
            {"model": "claude-opus", "input": 5, "output": 25, "cache_read": 0.5, "cache_write": 6.25},
            {"model": "claude-opus-5-5", "input": 4, "output": 20, "cache_read": 0.2,
             "cache_write": 5, "provider": "anthropic", "label": "Claude Opus 5.5"},
            {"model": "gemini-4-hydrogen", "input": 2, "output": 10, "cache_read": 0.2},
        ], "models.dev")
        # 精确 + 去掉能力后缀
        d = pricing.price_details("claude-opus-5-5-high")
        self.assertEqual((d["source"], d["matched"]), ("custom", "claude-opus-5-5"))
        self.assertEqual((d["input"], d["output"], d["cache_read"], d["cache_write"]),
                         (4.0, 20.0, 0.2, 5.0))
        # agy 里可能用点号分隔版本号
        d = pricing.price_details("claude-opus-5.5")
        self.assertEqual((d["source"], d["matched"]), ("custom", "claude-opus-5-5"))
        # 最长前缀优先，未命中精确时回退前缀
        d = pricing.price_details("claude-opus-4-6")
        self.assertEqual((d["source"], d["matched"]), ("custom", "claude-opus"))
        self.assertEqual((d["input"], d["output"], d["cache_write"]), (5.0, 25.0, 6.25))
        # -tiered / -high / -orchestrator 后缀回退到基础模型
        for name in ("gemini-4-hydrogen-tiered-high", "gemini-4-hydrogen-orchestrator",
                     "gemini-4-hydrogen-orchestrator-high"):
            d = pricing.price_details(name)
            self.assertEqual((d["source"], d["matched"], d["input"], d["output"]),
                             ("custom", "gemini-4-hydrogen", 2.0, 10.0), name)
        # 未覆盖的模型继续走内置表
        self.assertEqual(pricing.price_details("claude-sonnet-5-5")["source"], "builtin")
        self.assertEqual(pricing.custom_count(), 3)
        self.assertTrue(pricing.price_version().startswith("custom-"))
        self.assertEqual(agy._model_price("claude-opus-5-5-high"), (4.0, 20.0, 0.2))

    def test_custom_prefix_does_not_match_partial_word(self):
        pricing.save_prices([{"model": "gpt-5", "input": 1, "output": 2}])
        self.assertEqual(pricing.price_details("gpt-5-high")["source"], "custom")
        self.assertNotEqual(pricing.price_details("gpt-50")["source"], "custom")

    def test_save_validation(self):
        bad_cases = [
            ("not-list", "prices 必须是数组"),
            ([{"model": "", "input": 1, "output": 2}], "模型 ID"),
            ([{"model": "has space", "input": 1, "output": 2}], "不能有空格"),
            ([{"model": "-leading", "input": 1, "output": 2}], "模型名只能包含"),
            ([{"model": "m1", "output": 2}], "输入单价"),
            ([{"model": "m1", "input": 1}], "输出单价"),
            ([{"model": "m1", "input": -1, "output": 2}], "不能小于 0"),
            ([{"model": "m1", "input": 1, "output": 2, "cache_read": -0.1}], "缓存读单价"),
            ([{"model": "m1", "input": 1, "output": 2, "cache_read": "abc"}], "缓存读单价"),
            ([{"model": "m1", "input": True, "output": 2}], "必须是数字"),
            ([{"model": "m1", "input": 1e9, "output": 2}], "不能超过"),
            ([{"model": "m1", "input": 1, "output": 2},
              {"model": "M1", "input": 3, "output": 4}], "重复"),
            ([{"model": "claude-opus-5.5", "input": 1, "output": 2},
              {"model": "claude-opus-5-5", "input": 3, "output": 4}], "分隔符不同"),
        ]
        for items, needle in bad_cases:
            with self.assertRaises(pricing.PricingError) as cm:
                pricing.save_prices(items)
            self.assertIn(needle, str(cm.exception), repr(items))
        with self.assertRaises(pricing.PricingError):
            pricing.save_prices([], "bad-source")
        with self.assertRaises(pricing.PricingError):
            pricing.save_prices([{"model": "m%d" % i, "input": 1, "output": 2}
                                 for i in range(pricing.MAX_ENTRIES + 1)])
        # 校验失败不能留下半截文件
        self.assertFalse(pricing.pricing_path().exists())

    def test_cache_fields_default_zero_and_payload_metadata(self):
        cfg = pricing.save_prices([{"model": "My-Model", "input": "1.5", "output": 3.5}])
        self.assertIn("my-model", cfg["prices"])
        entry = cfg["prices"]["my-model"]
        self.assertEqual((entry["cache_read"], entry["cache_write"]), (0.0, 0.0))
        p = pricing.pricing_path()
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        raw = json.loads(p.read_text("utf-8"))
        self.assertEqual(raw["source"], "manual")
        self.assertEqual(raw["version"], 1)
        payload = pricing.pricing_payload()
        self.assertEqual(payload["effective"], "custom")
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["source"], "manual")
        self.assertEqual(payload["prices"][0]["model"], "my-model")
        self.assertEqual(payload["builtin_version"], agy.MODEL_PRICE_VERSION)
        self.assertTrue(any(r["key"] == "claude-opus" for r in payload["builtin"]))
        self.assertEqual(payload["fallback"]["cache_write"], 0.0)
        out = pricing.clear_prices()
        self.assertEqual(out["prices"], {})
        self.assertFalse(p.exists())
        self.assertEqual(pricing.price_version(), agy.MODEL_PRICE_VERSION)
        self.assertEqual(pricing.pricing_payload()["effective"], "builtin")

    def test_corrupt_file_falls_back_and_can_be_replaced(self):
        pricing.pricing_path().write_text("{bad json", "utf-8")
        pricing._reset_mem_cache()
        at = pricing.price_details("gemini-4-neon")
        self.assertEqual(at["source"], "builtin")
        self.assertEqual(pricing.custom_count(), 0)
        self.assertEqual(pricing.price_version(), agy.MODEL_PRICE_VERSION)
        payload = pricing.pricing_payload()
        self.assertIn("损坏", payload["error"])
        self.assertEqual(payload["count"], 0)
        pricing.save_prices([{"model": "gemini-4-neon", "input": 3, "output": 15}])
        self.assertEqual(pricing.price_details("gemini-4-neon")["input"], 3.0)
        self.assertEqual(pricing.pricing_payload()["error"], "")

    def test_external_file_edit_and_legacy_price_version(self):
        p = pricing.pricing_path()
        p.write_text(json.dumps({"prices": {"gemini-4-neon": {
            "input": 7, "output": 8, "cache_read": 0.5, "cache_write": 0}}}), "utf-8")
        d = pricing.price_details("gemini-4-neon")
        self.assertEqual((d["source"], d["input"], d["output"], d["cache_read"]),
                         ("custom", 7.0, 8.0, 0.5))
        self.assertTrue(pricing.price_version().startswith("custom-"))
        self.assertNotEqual(pricing.price_version(), agy.MODEL_PRICE_VERSION)


class PricingRecalcTest(PricingTestBase):
    def setUp(self):
        super().setUp()
        self.conv_root = self.tmp / "antigravity-cli"
        self.conv_dir = self.conv_root / "conversations"
        self.conv_dir.mkdir(parents=True)
        self._orig_dirs = usage_hours._agy_conv_dirs
        self._orig_load = agy._load_agy_conv_usage
        self._orig_cache = agy.USAGE_CACHE_FILE
        self._orig_file_cache = agy._AGY_USAGE_FILE_CACHE
        agy.USAGE_CACHE_FILE = self.tmp / "usage-cache.json"
        agy._USAGE_DISK.update({"loaded": False, "dirty": False})
        agy._AGY_USAGE_FILE_CACHE = {}

    def tearDown(self):
        usage_hours._agy_conv_dirs = self._orig_dirs
        agy._load_agy_conv_usage = self._orig_load
        agy.USAGE_CACHE_FILE = self._orig_cache
        agy._USAGE_DISK.update({"loaded": False, "dirty": False})
        agy._AGY_USAGE_FILE_CACHE = self._orig_file_cache
        super().tearDown()

    def test_usage_cost_recalculates_after_price_change(self):
        day = datetime.now().strftime("%Y-%m-%d")
        mu = {"in": 1_000_000, "cached": 0, "out": 0, "thoughts": 0, "runs": 1}
        payload = {"project": "", "days": {day: {
            "in": 1_000_000, "cached": 0, "out": 0, "thoughts": 0,
            "models": {"gemini-4-neon": mu}, "hours": [0] * 24}}}
        (self.conv_dir / "conv.db").write_bytes(b"")
        usage_hours._agy_conv_dirs = lambda: [str(self.conv_dir)]
        agy._load_agy_conv_usage = lambda path: payload
        agy._AGY_USAGE_AGG.clear()
        p1 = agy.agy_token_usage(1, force=True)
        self.assertAlmostEqual(p1["totals"]["cost"], 1.5, places=2)
        self.assertEqual(p1["price_version"], agy.MODEL_PRICE_VERSION)
        self.assertEqual(p1["custom_price_count"], 0)
        # 改价：无需手动清缓存，下次读取发现价目签名变化就重算
        pricing.save_prices([{"model": "gemini-4-neon", "input": 3, "output": 15,
                              "cache_read": 0.15, "cache_write": 0}])
        p2 = agy.agy_token_usage(1)
        self.assertIsNot(p2, p1)
        self.assertAlmostEqual(p2["totals"]["cost"], 3.0, places=2)
        self.assertTrue(p2["price_version"].startswith("custom-"))
        self.assertEqual(p2["custom_price_count"], 1)
        # 外部直接改 pricing.json 也会触发重算
        pricing.pricing_path().write_text(json.dumps({"updated_at": 123, "prices": {
            "gemini-4-neon": {"input": 5, "output": 15, "cache_read": 0.15,
                              "cache_write": 0}}}), "utf-8")
        p3 = agy.agy_token_usage(1)
        self.assertAlmostEqual(p3["totals"]["cost"], 5.0, places=2)
        self.assertEqual(p3["price_version"], "custom-" + time.strftime(
            "%Y%m%d-%H%M%S", time.localtime(123)))

    def test_token_events_and_hours_use_custom_prices(self):
        now = time.time()
        events = [(now - 600, "gemini-4-neon", 1_000_000, 0, 0, 0, 2.0, 0.5)]
        usage_hours._agy_conv_dirs = lambda: [str(self.conv_dir)]
        (self.conv_dir / "conv.db").write_bytes(b"")
        agy._load_agy_conv_usage = lambda path: {"days": {}, "events": events}
        agy._AGY_USAGE_FILE_CACHE = {}
        agy._AGY_USAGE_AGG.clear()
        pricing.save_prices([{"model": "gemini-4-neon", "input": 3, "output": 15,
                              "cache_read": 0.15}])
        ev = agy.agy_token_events(1, limit=10)
        self.assertAlmostEqual(ev["rows"][0]["cost"], 3.0, places=4)
        hrs = agy.agy_token_usage_hours(24)
        self.assertAlmostEqual(hrs["totals"]["cost"], 3.0, places=2)
        self.assertTrue(hrs["price_version"].startswith("custom-"))
        self.assertEqual(hrs["custom_price_count"], 1)

    def test_request_log_cost_recalculates_after_price_change(self):
        conv = "aaaaaaaa-1111-4111-8111-111111111111"
        build_request_fixture(self.conv_root, conv, int(NOW) - 60,
                              1_000_000, 0, 0, "gemini-4-neon")
        agy._agy_conv_dirs = lambda: [str(self.conv_dir)]
        out1 = agy.agy_request_log(days=1, page=1, size=10)
        self.assertEqual(out1["total"], 1)
        self.assertAlmostEqual(out1["rows"][0]["cost"], 1.5, places=5)
        pricing.save_prices([{"model": "gemini-4-neon", "input": 3, "output": 15,
                              "cache_read": 0.15}])
        # 请求日志文件缓存带价目签名，改价后自动重新解析并补价
        out2 = agy.agy_request_log(days=1, page=1, size=10)
        self.assertAlmostEqual(out2["rows"][0]["cost"], 3.0, places=5)
        self.assertAlmostEqual(out2["rows"][0]["input_cost"], 3.0, places=5)
        self.assertAlmostEqual(out2["rows"][0]["total_cost"] if "total_cost" in out2["rows"][0]
                               else out2["rows"][0]["output_cost"], 0.0, places=5)

    def test_export_price_version_tracks_custom_pricing(self):
        pricing.save_prices([{"model": "gemini-4-neon", "input": 3, "output": 15}])
        with mock.patch.object(request_log, "agy_request_log_rows", return_value=([], {})):
            data = usage_export.collect_export(days=1, switch_log=[], with_usage=False)
        self.assertTrue(data["price_version"].startswith("custom-"))
        self.assertEqual(data["price_version"], pricing.price_version())


class PricingCatalogTest(unittest.TestCase):
    SAMPLE = {
        "google": {"id": "google", "name": "Google", "models": {
            "gemini-4-neon": {"name": "Gemini 4 Neon",
                              "cost": {"input": 3, "output": 15, "cache_read": 0.15}},
            "gemini-bad": {"name": "Bad", "cost": {"input": -1, "output": 2}},
            "gemini-no-cost": {"name": "No cost"},
        }},
        "anthropic": {"id": "anthropic", "name": "Anthropic", "models": {
            "claude-opus-5-5": {"name": "Claude Opus 5.5",
                                "cost": {"input": 4, "output": 20, "cache_read": 0.2,
                                         "cache_write": 5}},
        }},
        "openai": {"id": "openai", "name": "OpenAI", "models": {
            "gpt-test": {"name": "GPT Test", "cost": {"input": 1, "output": 2}},
        }},
        "reseller": {"id": "reseller", "name": "Reseller", "models": {
            "claude-opus-5-5": {"cost": {"input": 99, "output": 99}},
        }},
    }

    def test_parse_catalog_keeps_canonical_providers_and_validates(self):
        out = pricing.parse_catalog(self.SAMPLE)
        self.assertEqual([p["id"] for p in out["providers"]], ["google", "anthropic", "openai"])
        self.assertEqual([m["model"] for m in out["models"]],
                         ["gemini-4-neon", "claude-opus-5-5", "gpt-test"])
        self.assertEqual(out["skipped"], 2)
        self.assertEqual(out["models"][0]["provider_name"], "Google")
        neon = out["models"][0]
        self.assertEqual((neon["name"], neon["input"], neon["output"], neon["cache_read"],
                          neon["cache_write"]), ("Gemini 4 Neon", 3.0, 15.0, 0.15, 0.0))
        opus = out["models"][1]
        self.assertEqual((opus["input"], opus["output"], opus["cache_read"], opus["cache_write"]),
                         (4.0, 20.0, 0.2, 5.0))
        with self.assertRaises(pricing.PricingFetchError):
            pricing.parse_catalog([])

    def test_fetch_catalog_success_and_errors(self):
        raw = json.dumps(self.SAMPLE).encode("utf-8")
        with mock.patch.object(pricing, "_http_get", return_value=(raw, "application/json")):
            res = pricing.fetch_catalog()
        self.assertTrue(res["ok"])
        self.assertEqual(res["source"], "models.dev")
        self.assertEqual(res["url"], pricing.MODELS_DEV_URL)
        self.assertEqual(res["count"], 3)
        self.assertIsInstance(res["fetched_at"], int)
        with mock.patch.object(pricing, "_http_get", side_effect=OSError("network down")):
            with self.assertRaises(pricing.PricingFetchError) as cm:
                pricing.fetch_catalog()
        self.assertIn("models.dev", str(cm.exception))
        with mock.patch.object(pricing, "_http_get", return_value=(b"<html>", "text/html")):
            with self.assertRaises(pricing.PricingFetchError):
                pricing.fetch_catalog()
        with mock.patch.object(pricing, "_http_get", return_value=(b"{}", "application/json")):
            with self.assertRaises(pricing.PricingFetchError):
                pricing.fetch_catalog()

    def test_http_get_decompresses_gzip_and_rejects_oversize(self):
        body = json.dumps(self.SAMPLE).encode("utf-8")

        class Resp:
            def __init__(self, payload, headers):
                self.payload = payload
                self.headers = headers

            def read(self, n=-1):
                return self.payload if n < 0 else self.payload[:n]

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        gz = gzip.compress(body)
        with mock.patch("urllib.request.urlopen",
                        return_value=Resp(gz, {"Content-Encoding": "gzip"})):
            raw, _ct = pricing._http_get(pricing.MODELS_DEV_URL)
        self.assertEqual(raw, body)
        with mock.patch("urllib.request.urlopen",
                        return_value=Resp(b"x" * (pricing.MAX_FETCH_BYTES + 1), {})):
            with self.assertRaises(pricing.PricingFetchError):
                pricing._http_get(pricing.MODELS_DEV_URL)
        with mock.patch("urllib.request.urlopen",
                        return_value=Resp(b"not gzip", {"Content-Encoding": "gzip"})):
            with self.assertRaises(pricing.PricingFetchError):
                pricing._http_get(pricing.MODELS_DEV_URL)


PATH_NAMES = ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "LIVE_TOKEN", "BACKUP_DIR",
              "PROFILE_DIR", "LOGIN_FLOWS_PATH", "QUOTA_HISTORY_PATH")
TOKEN = "test-token-pricing"


class PricingApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agykeep-pricing-api-"))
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
        pricing.clear_prices()
        agy.save_store(agy.empty_store())
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), agy.UIHandler)
        self.srv.agy_token = TOKEN
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        pricing.clear_prices()
        for k, v in self._paths.items():
            setattr(agy, k, v)
        agy._STORE_CACHE = None
        agy._STORE_MTIME_NS = -1

    def request(self, method: str, path: str, body=None, token: bool = True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {agy.TOKEN_HEADER: TOKEN} if token else {}
            data = None
            if body is not None:
                headers["Content-Type"] = "application/json"
                data = json.dumps(body).encode("utf-8")
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            raw = r.read()
            return r.status, raw
        finally:
            conn.close()

    def test_get_pricing_auth_and_shape(self):
        status, _ = self.request("GET", "/api/pricing", token=False)
        self.assertEqual(status, 401)
        status, raw = self.request("GET", "/api/pricing")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertEqual(data["effective"], "builtin")
        self.assertEqual(data["builtin_version"], agy.MODEL_PRICE_VERSION)
        self.assertTrue(data["builtin"])

    def test_post_save_validation_and_clear(self):
        body = {"action": "save", "prices": [
            {"model": "gemini-4-neon", "input": 3, "output": 15, "cache_read": 0.15},
        ]}
        status, raw = self.request("POST", "/api/pricing", body=body, token=False)
        self.assertEqual(status, 401)
        status, raw = self.request("POST", "/api/pricing", body=body)
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual((data["effective"], data["count"]), ("custom", 1))
        self.assertEqual(data["saved"], 1)
        self.assertTrue(data["price_version"].startswith("custom-"))
        self.assertEqual(pricing.price_details("gemini-4-neon")["input"], 3.0)
        self.assertEqual(pricing.pricing_path().stat().st_mode & 0o777, 0o600)

        status, raw = self.request("POST", "/api/pricing",
                                   body={"action": "save", "prices": [{"model": "m", "input": 1}]})
        self.assertEqual(status, 400)
        self.assertIn("输出单价", json.loads(raw)["error"])
        status, raw = self.request("POST", "/api/pricing", body={"action": "nope"})
        self.assertEqual(status, 400)
        self.assertIn("未知操作", json.loads(raw)["error"])
        status, raw = self.request("POST", "/api/pricing", body={"action": "clear"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["cleared"])
        self.assertEqual(json.loads(raw)["effective"], "builtin")
        self.assertFalse(pricing.pricing_path().exists())

    def test_post_catalog_success_and_upstream_failure(self):
        canned = {"ok": True, "source": "models.dev", "url": pricing.MODELS_DEV_URL,
                  "fetched_at": 123, "count": 1, "providers": [{"id": "google", "name": "Google"}],
                  "models": [{"model": "gemini-4-neon", "provider": "google",
                              "provider_name": "Google", "name": "Gemini 4 Neon",
                              "input": 3, "output": 15, "cache_read": 0.15, "cache_write": 0}]}
        with mock.patch.object(pricing, "fetch_catalog", return_value=canned) as fc:
            status, raw = self.request("POST", "/api/pricing", body={"action": "catalog"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["count"], 1)
        fc.assert_called_once_with()
        with mock.patch.object(pricing, "fetch_catalog",
                               side_effect=pricing.PricingFetchError("network down")):
            status, raw = self.request("POST", "/api/pricing", body={"action": "catalog"})
        self.assertEqual(status, 502)
        self.assertIn("network down", json.loads(raw)["error"])


if __name__ == "__main__":
    unittest.main()
