"""用量数据导出（CSV / XLSX）：只在本机生成，不含凭据、提示词或对话正文。

- CSV 只有请求日志（UTF-8 带 BOM，方便 Excel 直接打开中文）；
- Excel（.xlsx）用标准库 ``zipfile`` + 最小 OOXML 生成，含总览 / 请求日志 /
  供应商 / 模型 / 每日统计五个工作表，不引入第三方依赖。
"""
from __future__ import annotations

import csv
import io
import re
import time
import zipfile
from datetime import datetime

from . import pricing as mod_pricing
from . import request_log as mod_request_log
from . import usage_hours as mod_usage_hours

_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_STYLE_IDS = {"text": 0, "general": 0, "int": 2, "money": 3, "dec": 4}
_MONEY = 3
_DEC = 4

_T = {
    "zh": {
        "sheet_overview": "总览",
        "sheet_requests": "请求日志",
        "sheet_providers": "供应商",
        "sheet_models": "模型",
        "sheet_daily": "每日统计",
        "sheet_hourly": "时段统计",
        "ov_headers": ["项目", "值"],
        "ov_exported_at": "导出时间",
        "ov_tz": "时区",
        "ov_range": "时间范围",
        "ov_filters": "请求筛选",
        "ov_price_version": "价目表版本",
        "ov_requests": "请求数",
        "ov_request_cost": "请求成本(USD)",
        "ov_avg_cost": "平均成本/请求(USD)",
        "ov_request_input": "请求新增输入",
        "ov_request_cached": "请求缓存命中",
        "ov_request_cache_write": "请求缓存写入",
        "ov_request_output": "请求输出",
        "ov_request_hit": "请求命中率(%)",
        "ov_request_speed": "请求平均速度(tok/s)",
        "ov_usage_runs": "会话库生成次数",
        "ov_usage_input": "会话库新增输入",
        "ov_usage_cached": "会话库缓存命中",
        "ov_usage_output": "会话库输出",
        "ov_usage_thoughts": "会话库思考",
        "ov_usage_tokens": "会话库总 Token",
        "ov_usage_cost": "会话库估算成本(USD)",
        "ov_usage_saved": "会话库缓存节省(USD)",
        "ov_usage_hit": "会话库缓存命中率(%)",
        "ov_skipped": "无法解析的会话文件",
        "ov_notes": "说明",
        "note_text": "成本按公开 API 单价估算，不是官方账单；账号列按本工具切号历史估算；"
                     "导出只在本机生成，不含凭据、提示词或对话正文。",
        "req_headers": [
            "时间", "时间戳", "账号（估算）", "模型", "模型显示名", "状态码",
            "新增输入", "缓存命中", "缓存写入", "输出", "命中率(%)",
            "首字(ms)", "总耗时(ms)", "速度(tok/s)", "成本(USD)",
            "输入成本(USD)", "缓存读成本(USD)", "缓存写入成本(USD)", "输出成本(USD)",
        ],
        "provider_headers": [
            "供应商", "请求数", "请求成本(USD)", "平均成本(USD)", "新增输入",
            "缓存命中", "缓存写入", "输出", "缓存命中率(%)", "平均速度(tok/s)",
            "首字中位(ms)", "总耗时中位(ms)", "备注",
        ],
        "provider_label": "Antigravity · 会话日志",
        "provider_note": "会话日志只含已完成请求，无法统计失败率",
        "model_headers": [
            "模型", "模型显示名", "请求数", "请求成本(USD)", "请求平均速度(tok/s)",
            "请求缓存命中率(%)", "生成次数", "新增输入", "缓存命中", "输出", "思考",
            "估算成本(USD)", "缓存节省(USD)", "Token 缓存命中率(%)",
        ],
        "daily_headers": [
            "日期", "新增输入", "缓存命中", "输出", "思考", "总 Token", "生成次数",
            "估算成本(USD)", "缓存节省(USD)", "请求数", "请求成本(USD)",
        ],
        "hourly_col": "时段",
        "range_all": "全部历史",
        "range_today": "今日 / 近 1 天",
        "range_custom": "{start} 至 {end}",
        "last_days": "近 {n} 天",
        "last_hours": "近 {n} 小时",
        "filters_none": "无",
        "filter_model": "模型",
        "filter_status": "状态码",
        "filter_account": "账号",
        "filter_sep": "；",
    },
    "en": {
        "sheet_overview": "Overview",
        "sheet_requests": "Request Log",
        "sheet_providers": "Providers",
        "sheet_models": "Models",
        "sheet_daily": "Daily Stats",
        "sheet_hourly": "Hourly Stats",
        "ov_headers": ["Item", "Value"],
        "ov_exported_at": "Exported at",
        "ov_tz": "Time zone",
        "ov_range": "Range",
        "ov_filters": "Request filters",
        "ov_price_version": "Price table version",
        "ov_requests": "Requests",
        "ov_request_cost": "Request cost (USD)",
        "ov_avg_cost": "Avg cost/request (USD)",
        "ov_request_input": "Request new input",
        "ov_request_cached": "Request cache hit",
        "ov_request_cache_write": "Request cache write",
        "ov_request_output": "Request output",
        "ov_request_hit": "Request hit rate (%)",
        "ov_request_speed": "Request avg speed (tok/s)",
        "ov_usage_runs": "Generations (usage DB)",
        "ov_usage_input": "Usage new input",
        "ov_usage_cached": "Usage cache hit",
        "ov_usage_output": "Usage output",
        "ov_usage_thoughts": "Usage thoughts",
        "ov_usage_tokens": "Usage total tokens",
        "ov_usage_cost": "Usage est. cost (USD)",
        "ov_usage_saved": "Usage cache savings (USD)",
        "ov_usage_hit": "Usage cache hit rate (%)",
        "ov_skipped": "Unreadable conversation files",
        "ov_notes": "Notes",
        "note_text": "Costs are estimated from public API prices, not an official bill; account attribution "
                     "is estimated from this tool's switch history; this export is generated locally and "
                     "contains no credentials, prompts, or conversation content.",
        "req_headers": [
            "Time", "Timestamp", "Account (est.)", "Model", "Model label", "Status",
            "New input", "Cache hit", "Cache write", "Output", "Hit rate (%)",
            "TTFT (ms)", "Duration (ms)", "Speed (tok/s)", "Cost (USD)",
            "Input cost (USD)", "Cache read cost (USD)", "Cache write cost (USD)",
            "Output cost (USD)",
        ],
        "provider_headers": [
            "Provider", "Requests", "Request cost (USD)", "Avg cost (USD)", "New input",
            "Cache hit", "Cache write", "Output", "Hit rate (%)", "Avg speed (tok/s)",
            "TTFT median (ms)", "Duration median (ms)", "Note",
        ],
        "provider_label": "Antigravity · session log",
        "provider_note": "Session-log data contains completed requests only; failure rate is unavailable",
        "model_headers": [
            "Model", "Model label", "Requests", "Request cost (USD)", "Request avg speed (tok/s)",
            "Request hit rate (%)", "Generations", "New input", "Cache hit", "Output", "Thoughts",
            "Est. cost (USD)", "Cache savings (USD)", "Token hit rate (%)",
        ],
        "daily_headers": [
            "Date", "New input", "Cache hit", "Output", "Thoughts", "Total tokens",
            "Generations", "Est. cost (USD)", "Cache savings (USD)", "Requests",
            "Request cost (USD)",
        ],
        "hourly_col": "Hour",
        "range_all": "All history",
        "range_today": "Today / last 1 day",
        "range_custom": "{start} to {end}",
        "last_days": "Last {n} days",
        "last_hours": "Last {n} hours",
        "filters_none": "none",
        "filter_model": "model",
        "filter_status": "status",
        "filter_account": "account",
        "filter_sep": "; ",
    },
}


def _lang(lang) -> str:
    return "en" if str(lang or "").lower().startswith("en") else "zh"


def _local_dt(ts) -> datetime:
    return datetime.fromtimestamp(float(ts))


def _fmt_time(ts) -> str:
    return _local_dt(ts).strftime("%Y-%m-%d %H:%M:%S")


def _tz_label(dt: datetime) -> str:
    off = dt.strftime("%z") or ""
    if len(off) == 5:
        off = off[:3] + ":" + off[3:]
    name = dt.strftime("%Z") or ""
    if off and name and name != off:
        return "%s (UTC%s)" % (name, off)
    if off:
        return "UTC" + off
    return name or "local"


def _range_label(data: dict, t: dict) -> str:
    if data.get("hours"):
        return t["last_hours"].format(n=data["hours"])
    if data.get("start") and data.get("end"):
        return t["range_custom"].format(start=data["start"], end=data["end"])
    days = int(data.get("days") or 0)
    if days == 0:
        return t["range_all"]
    if days == 1:
        return t["range_today"]
    return t["last_days"].format(n=days)


def _filters_label(data: dict, t: dict) -> str:
    parts = []
    if data.get("model"):
        parts.append("%s: %s" % (t["filter_model"], data["model"]))
    if data.get("status"):
        parts.append("%s: %s" % (t["filter_status"], data["status"]))
    if data.get("account"):
        parts.append("%s: %s" % (t["filter_account"], data["account"]))
    return t["filter_sep"].join(parts) if parts else t["filters_none"]


def _request_stats(rows: list[dict]) -> tuple[dict, list[dict]]:
    overall = mod_request_log._req_aggregate(rows)
    overall["cache_write"] = sum(int(r.get("cache_write") or 0) for r in rows)
    by_model: dict[str, dict] = {}
    for row in rows:
        key = str(row.get("model") or "").strip() or "unknown"
        item = by_model.setdefault(key, {
            "model": row.get("model") or "unknown",
            "model_label": row.get("model_label") or "",
            "rows": [],
        })
        item["rows"].append(row)
        if not item["model_label"] and row.get("model_label"):
            item["model_label"] = row["model_label"]
    model_stats = []
    for key, item in by_model.items():
        agg = mod_request_log._req_aggregate(item["rows"])
        agg["model"] = item["model"]
        agg["model_label"] = item["model_label"] or key
        agg["cache_write"] = sum(int(r.get("cache_write") or 0) for r in item["rows"])
        model_stats.append(agg)
    model_stats.sort(key=lambda m: (m["requests"], m["cost"]), reverse=True)
    return overall, model_stats


def collect_export(days: int = 7, hours: int = 0, model: str = "", status: int = 0,
                   account: str = "", switch_log: list | None = None,
                   now: float | None = None, with_usage: bool = True,
                   start: str | None = None, end: str | None = None) -> dict:
    """收集当前筛选下的请求日志与 token 用量；只读、不写任何文件。"""
    now = float(time.time() if now is None else now)
    hours = max(1, min(24, int(hours or 0))) if hours else 0
    days = max(0, min(3650, int(days)))
    range_mode = bool(start or end) and not hours
    range_start = range_end = ""
    if range_mode:
        d1 = mod_usage_hours.parse_date(start or end)
        d2 = mod_usage_hours.parse_date(end or start)
        if d1 is None or d2 is None:
            raise ValueError("日期格式应为 YYYY-MM-DD")
        if d1 > d2:
            d1, d2 = d2, d1
        span = (d2 - d1).days + 1
        if span > 3660:
            raise ValueError("日期区间不能超过 10 年")
        days = span
        range_start, range_end = d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")
    if hours:
        days = 1
    if range_mode:
        rows, meta = mod_request_log.agy_request_log_rows(
            days=0, model=model, status=status, account=account, switch_log=switch_log,
            start=start, end=end)
    else:
        query_days = 1 if hours else days
        rows, meta = mod_request_log.agy_request_log_rows(
            days=query_days, model=model, status=status, account=account, switch_log=switch_log)
    if hours:
        cutoff = now - hours * 3600
        rows = [r for r in rows if float(r.get("ts") or 0) >= cutoff]
    tokens: dict = {}
    if with_usage:
        if hours:
            tokens = mod_usage_hours.agy_token_usage_hours(hours) or {}
        elif range_mode:
            tokens = mod_usage_hours.agy_token_usage(0, start=start, end=end) or {}
            days = tokens.get("days", days) or days
            range_start = tokens.get("start") or range_start
            range_end = tokens.get("end") or range_end
        else:
            tokens = mod_usage_hours.agy_token_usage(days) or {}
    overall, model_stats = _request_stats(rows)
    return {
        "days": days,
        "hours": hours,
        "start": range_start,
        "end": range_end,
        "model": str(model or ""),
        "status": int(status or 0),
        "account": str(account or ""),
        "rows": rows,
        "tokens": tokens,
        "overall": overall,
        "model_stats": model_stats,
        "skipped_files": int(meta.get("skipped_files") or 0),
        "exported_at": now,
        "price_version": mod_pricing.price_version(),
    }


def _request_values(row: dict) -> list:
    return [
        _fmt_time(row.get("ts") or 0),
        int(row.get("ts") or 0),
        row.get("account") or "",
        row.get("model") or "unknown",
        row.get("model_label") or "",
        int(row.get("status") or 200),
        int(row.get("input") or 0),
        int(row.get("cached") or 0),
        int(row.get("cache_write") or 0),
        int(row.get("output") or 0),
        row.get("hit_rate"),
        row.get("first"),
        row.get("total"),
        row.get("speed"),
        row.get("cost"),
        row.get("input_cost"),
        row.get("read_cost"),
        row.get("write_cost"),
        row.get("output_cost"),
    ]


def _overview_values(data: dict, t: dict) -> list[list]:
    overall = data["overall"]
    tokens = data["tokens"] or {}
    totals = tokens.get("totals") or {}
    exported = _local_dt(data["exported_at"]).astimezone()
    total_tokens = tokens.get("total_tokens")
    if total_tokens is None:
        total_tokens = sum(int(totals.get(k) or 0) for k in ("in", "cached", "out", "thoughts"))

    def dec(v):
        return None if v is None else (float(v), _DEC)

    return [
        list(t["ov_headers"]),
        [t["ov_exported_at"], exported.strftime("%Y-%m-%d %H:%M:%S")],
        [t["ov_tz"], _tz_label(exported)],
        [t["ov_range"], _range_label(data, t)],
        [t["ov_filters"], _filters_label(data, t)],
        [t["ov_price_version"], str(data.get("price_version") or "")],
        [t["ov_requests"], int(overall.get("requests") or 0)],
        [t["ov_request_cost"], (float(overall.get("cost") or 0.0), _MONEY)],
        [t["ov_avg_cost"], (float(overall.get("avg_cost") or 0.0), _MONEY)],
        [t["ov_request_input"], int(overall.get("fresh_input") or 0)],
        [t["ov_request_cached"], int(overall.get("cached") or 0)],
        [t["ov_request_cache_write"], int(overall.get("cache_write") or 0)],
        [t["ov_request_output"], int(overall.get("output") or 0)],
        [t["ov_request_hit"], dec(overall.get("hit_rate"))],
        [t["ov_request_speed"], dec(overall.get("speed"))],
        [t["ov_usage_runs"], int(totals.get("runs") or 0)],
        [t["ov_usage_input"], int(totals.get("in") or 0)],
        [t["ov_usage_cached"], int(totals.get("cached") or 0)],
        [t["ov_usage_output"], int(totals.get("out") or 0)],
        [t["ov_usage_thoughts"], int(totals.get("thoughts") or 0)],
        [t["ov_usage_tokens"], int(total_tokens or 0)],
        [t["ov_usage_cost"], (float(totals.get("cost") or 0.0), _MONEY)],
        [t["ov_usage_saved"], (float(totals.get("saved") or 0.0), _MONEY)],
        [t["ov_usage_hit"], dec(tokens.get("cache_hit_rate"))],
        [t["ov_skipped"], int(data.get("skipped_files") or 0)],
        [t["ov_notes"], t["note_text"]],
    ]


def _provider_values(data: dict, t: dict) -> list[list]:
    o = data["overall"]

    def dec(v):
        return None if v is None else (float(v), _DEC)

    return [
        list(t["provider_headers"]),
        [
            t["provider_label"],
            int(o.get("requests") or 0),
            (float(o.get("cost") or 0.0), _MONEY),
            (float(o.get("avg_cost") or 0.0), _MONEY),
            int(o.get("fresh_input") or 0),
            int(o.get("cached") or 0),
            int(o.get("cache_write") or 0),
            int(o.get("output") or 0),
            dec(o.get("hit_rate")),
            dec(o.get("speed")),
            o.get("first_median_ms"),
            o.get("duration_median_ms"),
            t["provider_note"],
        ],
    ]


def _merged_models(data: dict) -> list[dict]:
    tokens = data["tokens"] or {}
    labels = dict(tokens.get("model_labels") or {})
    token_models: dict[str, dict] = {}
    for m in tokens.get("models") or []:
        key = str(m.get("model") or "").strip() or "unknown"
        token_models[key] = m
        if m.get("model_label") and not labels.get(key):
            labels[key] = m["model_label"]
    req_models: dict[str, dict] = {}
    for m in data["model_stats"]:
        key = str(m.get("model") or "").strip() or "unknown"
        req_models[key] = m
    keys = list(req_models) + [k for k in token_models if k not in req_models]
    keys.sort(key=lambda k: (
        int((req_models.get(k) or {}).get("requests") or 0) +
        int((token_models.get(k) or {}).get("runs") or 0),
        float((token_models.get(k) or {}).get("cost") or 0.0),
    ), reverse=True)
    merged = []
    for key in keys:
        rm = req_models.get(key) or {}
        tm = token_models.get(key) or {}
        label = rm.get("model_label") or labels.get(key) or key
        tin = int(tm.get("in") or 0)
        tcached = int(tm.get("cached") or 0)
        tout = int(tm.get("out") or 0)
        tthoughts = int(tm.get("thoughts") or 0)
        cacheable = tin + tcached
        token_hit = round(tcached / cacheable * 100.0, 1) if cacheable else None
        merged.append({
            "values": [
                key, label,
                int(rm.get("requests") or 0),
                (float(rm.get("cost") or 0.0), _MONEY),
                None if rm.get("speed") is None else (float(rm["speed"]), _DEC),
                None if rm.get("hit_rate") is None else (float(rm["hit_rate"]), _DEC),
                int(tm.get("runs") or 0),
                tin, tcached, tout, tthoughts,
                (float(tm.get("cost") or 0.0), _MONEY),
                (float(tm.get("saved") or 0.0), _MONEY),
                None if token_hit is None else (float(token_hit), _DEC),
            ],
        })
    return merged


def _model_values(data: dict, t: dict) -> list[list]:
    return [list(t["model_headers"])] + [m["values"] for m in _merged_models(data)]


def _daily_keys(data: dict, req_by_key: dict) -> list[str]:
    tokens = data["tokens"] or {}
    labels = [str(k) for k in (tokens.get("day_labels") or [])]
    if data.get("hours"):
        keys = list(labels)
        for k in sorted(req_by_key):
            if k not in keys:
                keys.append(k)
        return keys
    return sorted(set(labels) | set(req_by_key))


def _daily_values(data: dict, t: dict) -> list[list]:
    tokens = data["tokens"] or {}
    days_data = tokens.get("days_data") or {}
    hours = bool(data.get("hours"))
    req_by_key: dict[str, dict] = {}
    for row in data["rows"]:
        dt = _local_dt(row.get("ts") or 0)
        key = dt.strftime("%H:00") if hours else dt.strftime("%Y-%m-%d")
        item = req_by_key.setdefault(key, {"count": 0, "cost": 0.0})
        item["count"] += 1
        item["cost"] += float(row.get("cost") or 0.0)
    headers = list(t["daily_headers"])
    if hours:
        headers[0] = t["hourly_col"]
    out = [headers]
    for key in _daily_keys(data, req_by_key):
        dv = days_data.get(key)
        if not isinstance(dv, dict):
            dv = {}
        tin = int(dv.get("in") or 0)
        tcached = int(dv.get("cached") or 0)
        tout = int(dv.get("out") or 0)
        tthoughts = int(dv.get("thoughts") or 0)
        runs = sum(int((m or {}).get("runs") or 0)
                   for m in (dv.get("models") or {}).values())
        req = req_by_key.get(key) or {}
        out.append([
            key, tin, tcached, tout, tthoughts,
            tin + tcached + tout + tthoughts,
            runs,
            (float(dv.get("cost") or 0.0), _MONEY),
            (float(dv.get("saved") or 0.0), _MONEY),
            int(req.get("count") or 0),
            (round(float(req.get("cost") or 0.0), 6), _MONEY),
        ])
    return out


def _request_table(data: dict, t: dict) -> list[list]:
    return [list(t["req_headers"])] + [_request_values(r) for r in data["rows"]]


def _csv_cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return ""
        if value == int(value):
            return str(int(value))
        return ("%.6f" % value).rstrip("0").rstrip(".")
    text = str(value)
    # 防止 Excel 把以 = + - @ 开头的文本当公式执行（CSV 注入）
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        text = "'" + text
    return text


def _unstyle(rows: list[list]) -> list[list]:
    out = []
    for row in rows:
        clean = []
        for cell in row:
            if isinstance(cell, tuple) and len(cell) == 2 and isinstance(cell[1], int):
                clean.append(cell[0])
            else:
                clean.append(cell)
        out.append(clean)
    return out


def render_csv(data: dict, lang: str = "zh") -> bytes:
    t = _T[_lang(lang)]
    rows = _unstyle(_request_table(data, t))
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    for row in rows:
        writer.writerow([_csv_cell(v) for v in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _col_letter(n: int) -> str:
    letters = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _xml_escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;").replace("'", "&apos;"))


def _clean_xml_text(value) -> str:
    text = _INVALID_XML.sub("", str(value))
    if len(text) > 32767:
        text = text[:32760] + "…"
    return text


def _display_width(text: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def _is_bad_float(value) -> bool:
    return isinstance(value, float) and (value != value or value in (float("inf"), float("-inf")))


def _sheet_xml(rows: list[list], col_styles: list[str], autofilter: bool) -> str:
    ncols = max([len(r) for r in rows] + [1])
    nrows = max(len(rows), 1)
    widths = [8] * ncols

    def style_for(ri: int, ci: int, val, explicit) -> int:
        if explicit is not None:
            return explicit
        if ri == 1:
            return 1
        if ci - 1 < len(col_styles):
            style = _STYLE_IDS.get(col_styles[ci - 1], 0)
        else:
            style = 0
        if style == 0 and isinstance(val, int) and not isinstance(val, bool):
            return 2
        return style

    body = []
    for ri, row in enumerate(rows, 1):
        cells = []
        for ci, cell in enumerate(row, 1):
            val = cell
            explicit = None
            if isinstance(cell, tuple) and len(cell) == 2 and isinstance(cell[1], int):
                val, explicit = cell
            style = style_for(ri, ci, val, explicit)
            ref = "%s%d" % (_col_letter(ci), ri)
            if val is None or _is_bad_float(val):
                continue
            if isinstance(val, bool):
                cells.append('<c r="%s" s="%d" t="b"><v>%s</v></c>' % (
                    ref, style, "1" if val else "0"))
                widths[ci - 1] = max(widths[ci - 1], 6)
                continue
            if isinstance(val, (int, float)):
                if isinstance(val, int):
                    num = str(val)
                elif val.is_integer() and abs(val) < 1e15:
                    num = str(int(val))
                else:
                    num = "%.10g" % val
                cells.append('<c r="%s" s="%d"><v>%s</v></c>' % (ref, style, num))
                widths[ci - 1] = max(widths[ci - 1], min(48, len(num) + 2))
                continue
            text = _clean_xml_text(val)
            cells.append('<c r="%s" s="%d" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>'
                         % (ref, style, _xml_escape(text)))
            widths[ci - 1] = max(widths[ci - 1], min(60, _display_width(text) + 2))
        if cells:
            body.append('<row r="%d">%s</row>' % (ri, "".join(cells)))
    cols_xml = "".join(
        '<col min="%d" max="%d" width="%d" customWidth="1"/>' % (i, i, max(8, min(60, w)))
        for i, w in enumerate(widths, 1))
    last_col = _col_letter(ncols)
    pane = ('<sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            '</sheetView></sheetViews>')
    auto = ('<autoFilter ref="A1:%s%d"/>' % (last_col, nrows)) if (autofilter and nrows > 1) else ""
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<dimension ref="A1:%s%d"/>%s'
        '<sheetFormatPr defaultRowHeight="15"/>'
        '<cols>%s</cols>'
        '<sheetData>%s</sheetData>%s'
        '</worksheet>' % (last_col, nrows, pane, cols_xml, "".join(body), auto)
    )


def _sheets(data: dict, lang: str) -> list[dict]:
    t = _T[lang]
    req_styles = ["text", "int", "text", "text", "text", "int", "int", "int", "int", "int",
                  "dec", "int", "int", "dec", "money", "money", "money", "money", "money"]
    provider_styles = ["text", "int", "money", "money", "int", "int", "int", "int",
                       "dec", "dec", "int", "int", "text"]
    model_styles = ["text", "text", "int", "money", "dec", "dec", "int", "int", "int",
                    "int", "int", "money", "money", "dec"]
    daily_styles = ["text", "int", "int", "int", "int", "int", "int", "money", "money",
                    "int", "money"]
    return [
        {"name": t["sheet_overview"], "rows": _overview_values(data, t),
         "col_styles": ["text", "general"], "autofilter": False},
        {"name": t["sheet_requests"], "rows": _request_table(data, t),
         "col_styles": req_styles, "autofilter": True},
        {"name": t["sheet_providers"], "rows": _provider_values(data, t),
         "col_styles": provider_styles, "autofilter": True},
        {"name": t["sheet_models"], "rows": _model_values(data, t),
         "col_styles": model_styles, "autofilter": True},
        {"name": t["sheet_hourly"] if data.get("hours") else t["sheet_daily"],
         "rows": _daily_values(data, t), "col_styles": daily_styles, "autofilter": True},
    ]


_STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<numFmts count="3">'
    '<numFmt numFmtId="164" formatCode="#,##0"/>'
    '<numFmt numFmtId="165" formatCode="&quot;$&quot;#,##0.000000"/>'
    '<numFmt numFmtId="166" formatCode="0.0"/>'
    '</numFmts>'
    '<fonts count="2">'
    '<font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font>'
    '</fonts>'
    '<fills count="3">'
    '<fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF7"/>'
    '<bgColor indexed="64"/></patternFill></fill>'
    '</fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="5">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" '
    'applyFill="1" applyAlignment="1"><alignment vertical="center"/></xf>'
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="166" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '</cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    '</styleSheet>'
)


def _zip_member(zf: zipfile.ZipFile, name: str, content: str) -> None:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    zf.writestr(info, content.encode("utf-8"))


def render_xlsx(data: dict, lang: str = "zh") -> bytes:
    sheets = _sheets(data, _lang(lang))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        overrides = "".join(
            '<Override PartName="/xl/worksheets/sheet%d.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            % i for i in range(1, len(sheets) + 1))
        _zip_member(zf, "[Content_Types].xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="rels" '
                    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Override PartName="/xl/workbook.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                    '<Override PartName="/xl/styles.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                    + overrides + '</Types>')
        _zip_member(zf, "_rels/.rels",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                    'Target="xl/workbook.xml"/></Relationships>')
        _zip_member(zf, "xl/workbook.xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    '<sheets>' + "".join(
                        '<sheet name="%s" sheetId="%d" r:id="rId%d"/>'
                        % (_xml_escape(s["name"][:31]), i, i)
                        for i, s in enumerate(sheets, 1)) + '</sheets></workbook>')
        rels = "".join(
            '<Relationship Id="rId%d" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet%d.xml"/>' % (i, i)
            for i in range(1, len(sheets) + 1))
        rels += ('<Relationship Id="rId%d" '
                 'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
                 'Target="styles.xml"/>' % (len(sheets) + 1))
        _zip_member(zf, "xl/_rels/workbook.xml.rels",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    + rels + '</Relationships>')
        _zip_member(zf, "xl/styles.xml", _STYLES_XML)
        for i, sheet in enumerate(sheets, 1):
            _zip_member(zf, "xl/worksheets/sheet%d.xml" % i,
                        _sheet_xml(sheet["rows"], sheet["col_styles"], sheet["autofilter"]))
    return buf.getvalue()


def _filename(fmt: str, days: int, hours: int, filtered: bool, now: float,
              start: str = "", end: str = "") -> str:
    stamp = _local_dt(now).strftime("%Y%m%d-%H%M")
    if hours:
        scope = "%dh" % hours
    elif start and end:
        scope = "range-%s_%s" % (start, end)
    elif days == 0:
        scope = "all"
    else:
        scope = "%dd" % days
    if filtered:
        scope += "-filtered"
    return "agykeep-usage-%s-%s.%s" % (scope, stamp, fmt)


def build_export(days: int = 7, hours: int = 0, model: str = "", status: int = 0,
                 account: str = "", switch_log: list | None = None,
                 lang: str = "zh", fmt: str = "xlsx",
                 now: float | None = None,
                 start: str | None = None, end: str | None = None) -> dict:
    """生成导出文件，返回含 ``data``（bytes）、文件名与统计信息的字典。"""
    fmt = str(fmt or "xlsx").strip().lower()
    if fmt not in ("csv", "xlsx"):
        raise ValueError("format 只支持 csv 或 xlsx")
    lang = _lang(lang)
    data = collect_export(days=days, hours=hours, model=model, status=status,
                          account=account, switch_log=switch_log, now=now,
                          with_usage=(fmt == "xlsx"), start=start, end=end)
    if fmt == "csv":
        payload = render_csv(data, lang)
        ctype = "text/csv; charset=utf-8"
    else:
        payload = render_xlsx(data, lang)
        ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    filtered = bool(data["model"] or data["status"] or data["account"])
    data.update({
        "lang": lang,
        "format": fmt,
        "content_type": ctype,
        "filename": _filename(fmt, data["days"], data["hours"], filtered, data["exported_at"],
                              data.get("start") or "", data.get("end") or ""),
        "data": payload,
        "size": len(payload),
    })
    return data
