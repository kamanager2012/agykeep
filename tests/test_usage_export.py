#!/usr/bin/env python3
"""用量导出（CSV / XLSX）与 /api/usage/export 回归。"""
from __future__ import annotations

import copy
import csv
import http.client
import http.server
import io
import json
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402
from agykeep import request_log, usage_export, usage_hours  # noqa: E402

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
BASE = datetime(2026, 12, 29, 12, 0, 0).timestamp()
NOW = BASE + 3600
R1 = {
    "ts": int(BASE),
    "request_id": "agy:secret-conv-id:0",
    "status": 200,
    "model": "gemini-4-neon",
    "model_label": "Gemini 4 Neon",
    "input": 1000,
    "output": 100,
    "cached": 8000,
    "cache_write": 0,
    "cost": 0.012345,
    "input_cost": 0.002,
    "read_cost": 0.001,
    "write_cost": 0.0,
    "output_cost": 0.009345,
    "hit_rate": 88.9,
    "speed": 23.3,
    "first": 2500,
    "total": 4300,
    "conv": "secret-conv-id",
    "step": 0,
    "project": "",
    "account": "a@example.com",
}
R2 = {
    "ts": int(BASE - 86400),
    "request_id": "agy:secret-conv-2:1",
    "status": 200,
    "model": "claude-opus-5-5-high",
    "model_label": "Claude Opus 5.5",
    "input": 2000,
    "output": 400,
    "cached": 2000,
    "cache_write": 0,
    "cost": 0.02,
    "input_cost": 0.004,
    "read_cost": 0.001,
    "write_cost": 0.0,
    "output_cost": 0.015,
    "hit_rate": 50.0,
    "speed": 30.0,
    "first": 4000,
    "total": 7000,
    "conv": "secret-conv-2",
    "step": 1,
    "project": "",
    "account": "",
}
TOKENS = {
    "ok": True,
    "days": 7,
    "all": False,
    "totals": {"in": 5000, "out": 600, "cached": 12000, "thoughts": 50,
               "runs": 3, "cost": 1.2345, "saved": 0.4567},
    "total_tokens": 17650,
    "cache_hit_rate": 70.6,
    "model_labels": {"gemini-4-neon": "Gemini 4 Neon",
                     "claude-opus-5-5-high": "Claude Opus 5.5"},
    "models": [
        {"model": "gemini-4-neon", "runs": 2, "in": 4000, "out": 500,
         "cached": 10000, "thoughts": 40, "cost": 0.9, "saved": 0.4},
        {"model": "claude-opus-5-5-high", "runs": 1, "in": 1000, "out": 100,
         "cached": 2000, "thoughts": 10, "cost": 0.3345, "saved": 0.0567},
    ],
    "day_labels": ["2026-12-28", "2026-12-29"],
    "days_data": {
        "2026-12-28": {"in": 1000, "out": 100, "cached": 2000, "thoughts": 10,
                       "cost": 0.3, "saved": 0.05,
                       "models": {"claude-opus-5-5-high": {"runs": 1}}},
        "2026-12-29": {"in": 4000, "out": 500, "cached": 10000, "thoughts": 40,
                       "cost": 0.9345, "saved": 0.4067,
                       "models": {"gemini-4-neon": {"runs": 2}}},
    },
}
HOUR_TOKENS = {
    "ok": True,
    "days": 1,
    "hours": 24,
    "all": False,
    "totals": TOKENS["totals"],
    "total_tokens": TOKENS["total_tokens"],
    "cache_hit_rate": TOKENS["cache_hit_rate"],
    "model_labels": TOKENS["model_labels"],
    "models": TOKENS["models"],
    "day_labels": ["12:00", "13:00"],
    "days_data": {
        "12:00": {"in": 4000, "out": 500, "cached": 10000, "thoughts": 40,
                  "cost": 0.9345, "saved": 0.4067,
                  "models": {"gemini-4-neon": {"runs": 2}}},
        "13:00": {"in": 1000, "out": 100, "cached": 2000, "thoughts": 10,
                  "cost": 0.3, "saved": 0.05,
                  "models": {"claude-opus-5-5-high": {"runs": 1}}},
    },
}
REQ_HEADERS_ZH = [
    "时间", "时间戳", "账号（估算）", "模型", "模型显示名", "状态码",
    "新增输入", "缓存命中", "缓存写入", "输出", "命中率(%)",
    "首字(ms)", "总耗时(ms)", "速度(tok/s)", "成本(USD)",
    "输入成本(USD)", "缓存读成本(USD)", "缓存写入成本(USD)", "输出成本(USD)",
]


class ExportMocks:
    def setup_export_mocks(self):
        self.calls = {"rows": [], "days": [], "hours": []}
        self.rows = [copy.deepcopy(R1), copy.deepcopy(R2)]

        def fake_rows(days=7, model="", status=0, account="", switch_log=None):
            self.calls["rows"].append({"days": days, "model": model, "status": status,
                                       "account": account, "switch_log": switch_log})
            rows = [dict(r) for r in self.rows]
            if model:
                rows = [r for r in rows if r["model"] == model]
            if status:
                rows = [r for r in rows if r.get("status") == status]
            if account:
                rows = [r for r in rows if r.get("account") == account]
            return rows, {"days": days, "models": [], "account_options": [],
                          "skipped_files": 1}

        def fake_days(days=7, force=False):
            self.calls["days"].append(days)
            return copy.deepcopy(TOKENS)

        def fake_hours(hours=24):
            self.calls["hours"].append(hours)
            return copy.deepcopy(HOUR_TOKENS)

        for target, name, fn in (
            (request_log, "agy_request_log_rows", fake_rows),
            (usage_hours, "agy_token_usage", fake_days),
            (usage_hours, "agy_token_usage_hours", fake_hours),
        ):
            p = mock.patch.object(target, name, side_effect=fn)
            p.start()
            self.addCleanup(p.stop)


def sheet_refs(xml: bytes) -> dict:
    """解析工作表 -> {A1: (值, 样式编号)}。"""
    root = ET.fromstring(xml)
    out = {}
    for cell in root.findall(".//m:sheetData/m:row/m:c", NS):
        ref = cell.attrib["r"]
        style = int(cell.attrib.get("s", "0"))
        kind = cell.attrib.get("t")
        if kind == "inlineStr":
            node = cell.find("m:is/m:t", NS)
            val = node.text if node is not None and node.text is not None else ""
        else:
            node = cell.find("m:v", NS)
            raw = node.text if node is not None and node.text is not None else ""
            if kind == "b":
                val = raw == "1"
            else:
                try:
                    val = int(raw)
                except ValueError:
                    try:
                        val = float(raw)
                    except ValueError:
                        val = raw
        out[ref] = (val, style)
    return out


def sheet_row_count(xml: bytes) -> int:
    root = ET.fromstring(xml)
    return len(root.findall(".//m:sheetData/m:row", NS))


def overview_map(refs: dict) -> dict:
    out = {}
    for ref, (val, _style) in refs.items():
        if ref.startswith("A") and ref != "A1":
            b = refs.get("B" + ref[1:])
            out[val] = b[0] if b else None
    return out


class UsageExportUnitTest(ExportMocks, unittest.TestCase):
    def setUp(self):
        self.setup_export_mocks()

    def test_csv_only_request_log_with_bom_and_no_leaks(self):
        res = usage_export.build_export(days=7, fmt="csv", lang="zh", now=NOW)
        self.assertEqual(res["format"], "csv")
        self.assertEqual(res["content_type"], "text/csv; charset=utf-8")
        self.assertRegex(res["filename"], r"^agykeep-usage-7d-\d{8}-\d{4}\.csv$")
        self.assertEqual(self.calls["days"], [])
        self.assertEqual(self.calls["hours"], [])
        self.assertTrue(res["data"].startswith(b"\xef\xbb\xbf"))
        text = res["data"].decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], REQ_HEADERS_ZH)
        row = rows[1]
        self.assertEqual(row[0], datetime.fromtimestamp(R1["ts"]).strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual(row[1], str(R1["ts"]))
        self.assertEqual(row[2], "a@example.com")
        self.assertEqual(row[3], "gemini-4-neon")
        self.assertEqual(row[4], "Gemini 4 Neon")
        self.assertEqual(row[5], "200")
        self.assertEqual(row[6:10], ["1000", "8000", "0", "100"])
        self.assertEqual(row[10:15], ["88.9", "2500", "4300", "23.3", "0.012345"])
        self.assertEqual(row[15:19], ["0.002", "0.001", "0", "0.009345"])
        self.assertEqual(rows[2][3], "claude-opus-5-5-high")
        self.assertEqual(rows[2][2], "")
        blob = res["data"].decode("utf-8")
        for secret in ("secret-conv-id", "secret-conv-2", "request_id", "prompt", "对话正文"):
            self.assertNotIn(secret, blob)

    def test_xlsx_workbook_sheets_and_values(self):
        res = usage_export.build_export(days=7, fmt="xlsx", lang="zh", now=NOW)
        self.assertEqual(res["format"], "xlsx")
        self.assertEqual(res["content_type"],
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(self.calls["days"], [7])
        zf = zipfile.ZipFile(io.BytesIO(res["data"]))
        self.addCleanup(zf.close)
        self.assertIsNone(zf.testzip())
        names = set(zf.namelist())
        expected = {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
                    "xl/_rels/workbook.xml.rels", "xl/styles.xml"}
        expected |= {"xl/worksheets/sheet%d.xml" % i for i in range(1, 6)}
        self.assertEqual(names, expected)
        for name in names:
            ET.fromstring(zf.read(name))     # 所有 XML 都合法
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_names = [el.attrib["name"] for el in wb.findall(".//m:sheet", NS)]
        self.assertEqual(sheet_names, ["总览", "请求日志", "供应商", "模型", "每日统计"])
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        targets = [el.attrib["Target"] for el in rels]
        self.assertEqual(targets[:5], ["worksheets/sheet%d.xml" % i for i in range(1, 6)])
        self.assertEqual(targets[5], "styles.xml")
        styles = ET.fromstring(zf.read("xl/styles.xml"))
        self.assertEqual(styles.find("m:cellXfs", NS).attrib["count"], "5")

        ov_xml = zf.read("xl/worksheets/sheet1.xml")
        ov = overview_map(sheet_refs(ov_xml))
        self.assertEqual(ov["时间范围"], "近 7 天")
        self.assertEqual(ov["请求筛选"], "无")
        self.assertEqual(ov["请求数"], 2)
        self.assertEqual(ov["会话库总 Token"], 17650)
        self.assertEqual(ov["会话库生成次数"], 3)
        self.assertEqual(ov["无法解析的会话文件"], 1)
        self.assertIn("不含凭据", ov["说明"])
        ov_refs = sheet_refs(ov_xml)
        self.assertEqual(ov_refs["A1"], ("项目", 1))
        money_ref = next(r for r in ov_refs if ov_refs[r][0] == "请求成本(USD)" and r.startswith("A"))
        self.assertEqual(ov_refs["B" + money_ref[1:]][1], 3)
        self.assertEqual(float(ov_refs["B" + money_ref[1:]][0]), 0.03)

        req_xml = zf.read("xl/worksheets/sheet2.xml")
        self.assertEqual(sheet_row_count(req_xml), 3)
        req = sheet_refs(req_xml)
        self.assertEqual(req["A1"], ("时间", 1))
        self.assertEqual(req["C2"][0], "a@example.com")
        self.assertEqual(req["D2"][0], "gemini-4-neon")
        self.assertEqual(req["F2"][0], 200)
        self.assertEqual(req["G2"][0], 1000)
        self.assertEqual(req["H2"][0], 8000)
        self.assertEqual(req["K2"][0], 88.9)
        self.assertEqual(req["N2"][0], 23.3)
        self.assertEqual(req["O2"][0], 0.012345)
        self.assertEqual(req["O2"][1], 3)
        self.assertEqual(req["O1"][1], 1)

        prov = sheet_refs(zf.read("xl/worksheets/sheet3.xml"))
        self.assertEqual(prov["A2"][0], "Antigravity · 会话日志")
        self.assertEqual(prov["B2"][0], 2)
        self.assertIn("无法统计失败率", prov["M2"][0])

        models = sheet_refs(zf.read("xl/worksheets/sheet4.xml"))
        self.assertEqual(sheet_row_count(zf.read("xl/worksheets/sheet4.xml")), 3)
        self.assertEqual(models["A2"][0], "gemini-4-neon")
        self.assertEqual(models["B2"][0], "Gemini 4 Neon")
        self.assertEqual(models["C2"][0], 1)
        self.assertEqual(models["G2"][0], 2)
        self.assertEqual(models["H2"][0], 4000)
        self.assertEqual(models["I2"][0], 10000)
        self.assertEqual(models["N2"][0], 71.4)
        self.assertEqual(models["A3"][0], "claude-opus-5-5-high")
        self.assertEqual(models["N3"][0], 66.7)

        daily_xml = zf.read("xl/worksheets/sheet5.xml")
        self.assertEqual(sheet_row_count(daily_xml), 3)
        daily = sheet_refs(daily_xml)
        self.assertEqual(daily["A1"], ("日期", 1))
        self.assertEqual(daily["A2"][0], "2026-12-28")
        self.assertEqual(daily["B2"][0], 1000)
        self.assertEqual(daily["F2"][0], 3110)
        self.assertEqual(daily["G2"][0], 1)
        self.assertEqual(daily["H2"][0], 0.3)
        self.assertEqual(daily["J2"][0], 1)
        self.assertEqual(daily["K2"][0], 0.02)
        self.assertEqual(daily["A3"][0], "2026-12-29")
        self.assertEqual(daily["F3"][0], 14540)
        self.assertEqual(daily["G3"][0], 2)
        self.assertEqual(daily["J3"][0], 1)
        self.assertEqual(daily["K3"][0], 0.012345)
        all_xml = b"".join(zf.read(n) for n in names if n.startswith("xl/worksheets/"))
        self.assertNotIn(b"secret-conv-id", all_xml)
        self.assertNotIn(b"secret-conv-2", all_xml)
        self.assertNotIn(b"request_id", all_xml)

    def test_xlsx_english_all_history(self):
        res = usage_export.build_export(days=0, fmt="xlsx", lang="en", now=NOW)
        self.assertEqual(self.calls["days"], [0])
        self.assertIn("-all-", res["filename"])
        zf = zipfile.ZipFile(io.BytesIO(res["data"]))
        self.addCleanup(zf.close)
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        names = [el.attrib["name"] for el in wb.findall(".//m:sheet", NS)]
        self.assertEqual(names, ["Overview", "Request Log", "Providers", "Models", "Daily Stats"])
        ov = overview_map(sheet_refs(zf.read("xl/worksheets/sheet1.xml")))
        self.assertEqual(ov["Range"], "All history")
        self.assertEqual(ov["Request filters"], "none")
        req = sheet_refs(zf.read("xl/worksheets/sheet2.xml"))
        self.assertEqual(req["A1"], ("Time", 1))
        self.assertEqual(req["C1"], ("Account (est.)", 1))
        self.assertEqual(req["O1"], ("Cost (USD)", 1))
        daily = sheet_refs(zf.read("xl/worksheets/sheet5.xml"))
        self.assertEqual(daily["A1"], ("Date", 1))
        self.assertNotIn(b"secret-conv-id", res["data"])

    def test_filters_and_hours_mode(self):
        timeline = [{"ts": 1, "email": "a@example.com"}]
        data = usage_export.collect_export(
            days=7, model="gemini-4-neon", status=200, account="a@example.com",
            switch_log=timeline, now=NOW)
        self.assertEqual(len(data["rows"]), 1)
        call = self.calls["rows"][-1]
        self.assertEqual((call["days"], call["model"], call["status"], call["account"]),
                         (7, "gemini-4-neon", 200, "a@example.com"))
        self.assertIs(call["switch_log"], timeline)
        filters = usage_export._filters_label(data, usage_export._T["zh"])
        self.assertIn("模型: gemini-4-neon", filters)
        self.assertIn("状态码: 200", filters)
        self.assertIn("账号: a@example.com", filters)
        filtered = usage_export.build_export(
            days=7, model="gemini-4-neon", status=200, account="a@example.com",
            fmt="csv", switch_log=timeline, now=NOW)
        self.assertIn("-filtered-", filtered["filename"])
        self.assertEqual(len(list(csv.reader(io.StringIO(filtered["data"].decode("utf-8-sig"))))), 2)

        self.calls["rows"].clear()
        self.calls["hours"].clear()
        hours = usage_export.build_export(hours=24, days=7, fmt="xlsx", lang="zh", now=NOW)
        self.assertEqual(self.calls["rows"][-1]["days"], 1)
        self.assertEqual(self.calls["hours"], [24])
        self.assertEqual((hours["days"], hours["hours"]), (1, 24))
        self.assertIn("-24h-", hours["filename"])
        zf = zipfile.ZipFile(io.BytesIO(hours["data"]))
        self.addCleanup(zf.close)
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        names = [el.attrib["name"] for el in wb.findall(".//m:sheet", NS)]
        self.assertEqual(names[-1], "时段统计")
        ov = overview_map(sheet_refs(zf.read("xl/worksheets/sheet1.xml")))
        self.assertEqual(ov["时间范围"], "近 24 小时")
        self.assertEqual(ov["请求数"], 1)       # 24 小时前的 r2 被裁掉
        daily = sheet_refs(zf.read("xl/worksheets/sheet5.xml"))
        self.assertEqual(daily["A1"], ("时段", 1))
        self.assertEqual(daily["A2"][0], "12:00")
        self.assertEqual(daily["F2"][0], 14540)

    def test_export_custom_date_range(self):
        seen = {}

        def fake_rows(days=7, model="", status=0, account="", switch_log=None,
                      start=None, end=None):
            seen["rows"] = {"days": days, "start": start, "end": end}
            return [copy.deepcopy(R1)], {"skipped_files": 0}

        tokens = {
            "days": 2, "start": "2026-12-28", "end": "2026-12-29",
            "totals": {}, "models": [], "day_labels": ["2026-12-28", "2026-12-29"],
            "days_data": {}, "total_tokens": 0, "cache_hit_rate": None,
        }
        with mock.patch.object(request_log, "agy_request_log_rows", side_effect=fake_rows), \
             mock.patch.object(usage_hours, "agy_token_usage", return_value=tokens) as tk:
            res = usage_export.build_export(fmt="xlsx", lang="zh", now=NOW,
                                            start="2026-12-28", end="2026-12-29")
        self.assertEqual(seen["rows"], {"days": 0, "start": "2026-12-28",
                                        "end": "2026-12-29"})
        tk.assert_called_once_with(0, start="2026-12-28", end="2026-12-29")
        self.assertIn("range-2026-12-28_2026-12-29", res["filename"])
        self.assertEqual((res["start"], res["end"]), ("2026-12-28", "2026-12-29"))
        zf = zipfile.ZipFile(io.BytesIO(res["data"]))
        self.addCleanup(zf.close)
        ov = overview_map(sheet_refs(zf.read("xl/worksheets/sheet1.xml")))
        self.assertEqual(ov["时间范围"], "2026-12-28 至 2026-12-29")
        self.assertEqual(ov["请求筛选"], "无")

    def test_csv_injection_guard_and_empty_export(self):
        self.assertEqual(usage_export._csv_cell("=1+1"), "'=1+1")
        self.assertEqual(usage_export._csv_cell("+cmd"), "'+cmd")
        self.assertEqual(usage_export._csv_cell("-2"), "'-2")
        self.assertEqual(usage_export._csv_cell("@SUM"), "'@SUM")
        self.assertEqual(usage_export._csv_cell(None), "")
        self.assertEqual(usage_export._csv_cell(12.5), "12.5")
        self.assertEqual(usage_export._csv_cell(0.0), "0")
        self.assertEqual(usage_export._clean_xml_text("a\x00b\x1fc"), "abc")
        self.rows = []
        empty_tokens = {"totals": {}, "models": [], "day_labels": [], "days_data": {}}
        with mock.patch.object(usage_hours, "agy_token_usage", return_value=empty_tokens):
            res = usage_export.build_export(days=7, fmt="xlsx", now=NOW)
        zf = zipfile.ZipFile(io.BytesIO(res["data"]))
        self.addCleanup(zf.close)
        self.assertEqual(sheet_row_count(zf.read("xl/worksheets/sheet2.xml")), 1)
        self.assertEqual(sheet_row_count(zf.read("xl/worksheets/sheet5.xml")), 1)
        ov = overview_map(sheet_refs(zf.read("xl/worksheets/sheet1.xml")))
        self.assertEqual(ov["请求数"], 0)
        self.assertEqual(ov["会话库总 Token"], 0)
        empty_csv = usage_export.build_export(days=7, fmt="csv", now=NOW)
        self.assertEqual(empty_csv["data"].decode("utf-8-sig"),
                         ",".join(REQ_HEADERS_ZH) + "\r\n")
        with self.assertRaises(ValueError):
            usage_export.build_export(fmt="pdf")


PATH_NAMES = ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "LIVE_TOKEN", "BACKUP_DIR",
              "PROFILE_DIR", "LOGIN_FLOWS_PATH", "QUOTA_HISTORY_PATH")
TOKEN = "test-token-usage-export"


class UsageExportApiTest(ExportMocks, unittest.TestCase):
    def setUp(self):
        self.setup_export_mocks()
        self.tmp = Path(tempfile.mkdtemp(prefix="agykeep-uexport-"))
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
            return r.status, dict(r.getheaders()), r.read()
        finally:
            conn.close()

    def test_csv_download_requires_token_and_passes_filters(self):
        status, _headers, body = self.request("/api/usage/export?format=csv", token=False)
        self.assertEqual(status, 401)
        self.assertIn("未授权", json.loads(body)["error"])
        status, headers, body = self.request(
            "/api/usage/export?format=csv&days=7&model=gemini-4-neon&status=200"
            "&account=a%40example.com&lang=zh")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/csv"))
        self.assertRegex(headers["Content-Disposition"],
                         r'^attachment; filename="agykeep-usage-7d-filtered-\d{8}-\d{4}\.csv"$')
        self.assertTrue(body.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][2], "a@example.com")
        call = self.calls["rows"][-1]
        self.assertEqual((call["days"], call["model"], call["status"], call["account"]),
                         (7, "gemini-4-neon", 200, "a@example.com"))
        self.assertEqual(self.calls["days"], [])     # CSV 不读 token 库

    def test_xlsx_scope_all_hours_and_errors(self):
        status, headers, body = self.request(
            "/api/usage/export?format=xlsx&days=30&hours=24&model=x&status=200"
            "&account=b&scope=all&lang=en")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"],
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn('-all-', headers["Content-Disposition"])
        self.assertTrue(headers["Content-Disposition"].endswith('.xlsx"'))
        zf = zipfile.ZipFile(io.BytesIO(body))
        self.addCleanup(zf.close)
        self.assertIsNone(zf.testzip())
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        self.assertEqual([el.attrib["name"] for el in wb.findall(".//m:sheet", NS)],
                         ["Overview", "Request Log", "Providers", "Models", "Daily Stats"])
        call = self.calls["rows"][-1]
        self.assertEqual((call["days"], call["model"], call["status"], call["account"]),
                         (0, "", 0, ""))
        self.assertEqual(self.calls["days"], [0])

        self.calls["rows"].clear()
        self.calls["hours"].clear()
        self.calls["days"].clear()
        status, headers, body = self.request("/api/usage/export?format=xlsx&days=7&hours=24&lang=zh")
        self.assertEqual(status, 200)
        self.assertEqual(self.calls["rows"][-1]["days"], 1)
        self.assertEqual(self.calls["hours"], [24])
        self.assertIn("-24h-", headers["Content-Disposition"])

        self.calls["rows"].clear()
        self.calls["days"].clear()
        self.calls["hours"].clear()
        status, _headers, body = self.request("/api/usage/export?format=xlsx&days=abc&hours=xx")
        self.assertEqual(status, 200)
        self.assertEqual(self.calls["rows"][-1]["days"], 7)
        self.assertEqual(self.calls["days"], [7])

        status, _headers, body = self.request("/api/usage/export?format=pdf")
        self.assertEqual(status, 400)
        self.assertIn("csv 或 xlsx", json.loads(body)["error"])


if __name__ == "__main__":
    unittest.main()
