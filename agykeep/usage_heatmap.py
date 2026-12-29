"""全年用量热力图与单日详情（只读）。

热力图固定展示最近 365 天（按自然周对齐成 53 周 × 7 天，周一为每周第一天），
数据直接复用 ``usage_hours.agy_token_usage`` 的按天聚合；点击某天时再按需读取
当天的小时趋势、模型分布与请求日志计数，超过明细保留期的日期只展示按天汇总。
"""
from __future__ import annotations

from datetime import datetime

from . import quota as mod_quota
from . import request_log as mod_request_log
from . import usage_hours as mod_usage_hours

HEATMAP_DAYS = 365


def _day_summary(key: str, dv: dict) -> dict:
    tin = int(dv.get("in") or 0)
    tcached = int(dv.get("cached") or 0)
    tout = int(dv.get("out") or 0)
    tthoughts = int(dv.get("thoughts") or 0)
    runs = sum(int((m or {}).get("runs") or 0)
               for m in (dv.get("models") or {}).values())
    cacheable = tin + tcached
    hit = round(tcached / cacheable * 100.0, 1) if cacheable else None
    return {
        "date": key,
        "tokens": tin + tcached + tout + tthoughts,
        "in": tin,
        "cached": tcached,
        "out": tout,
        "thoughts": tthoughts,
        "runs": runs,
        "cost": round(float(dv.get("cost") or 0.0), 4),
        "hit_rate": hit,
    }


def heatmap_payload(days: int = HEATMAP_DAYS) -> dict:
    """最近 N 天（默认 365）的逐日汇总，供 53 周 × 7 天热力图渲染。"""
    days = max(1, min(HEATMAP_DAYS, int(days or HEATMAP_DAYS)))
    usage = mod_usage_hours.agy_token_usage(days) or {}
    labels = [str(k) for k in (usage.get("day_labels") or [])]
    data = usage.get("days_data") or {}
    rows = []
    max_tokens = 0
    active_days = 0
    total_tokens = 0
    total_runs = 0
    total_cost = 0.0
    for key in labels:
        dv = data.get(key)
        row = _day_summary(key, dv if isinstance(dv, dict) else {})
        rows.append(row)
        if row["tokens"] > max_tokens:
            max_tokens = row["tokens"]
        if row["tokens"] > 0 or row["runs"] > 0:
            active_days += 1
        total_tokens += row["tokens"]
        total_runs += row["runs"]
        total_cost += row["cost"]
    first_dow = 0
    if labels:
        first_date = mod_usage_hours.parse_date(labels[0])
        if first_date is not None:
            first_dow = first_date.weekday()          # 周一 = 0
    weeks = max(1, (len(labels) + first_dow + 6) // 7) if labels else 53
    today = labels[-1] if labels else datetime.now().strftime("%Y-%m-%d")
    return {
        "ok": True,
        "start": labels[0] if labels else "",
        "end": labels[-1] if labels else "",
        "today": today,
        "days": rows,
        "weeks": weeks,
        "first_dow": first_dow,
        "count": len(rows),
        "max_tokens": max_tokens,
        "active_days": active_days,
        "total_tokens": total_tokens,
        "total_runs": total_runs,
        "total_cost": round(total_cost, 2),
        "price_version": usage.get("price_version") or "",
        "files_failed": usage.get("files_failed", 0),
    }


def day_payload(date_text: str) -> dict:
    """单日详情：token / 请求 / 成本 / 缓存命中 / 小时趋势 / 模型分布。"""
    day = mod_usage_hours.parse_date(date_text)
    if day is None:
        raise ValueError("日期格式应为 YYYY-MM-DD")
    if day > datetime.now().date():
        raise ValueError("日期不能晚于今天")
    key = day.strftime("%Y-%m-%d")
    usage = mod_usage_hours.agy_token_usage(0, start=key, end=key) or {}
    dv = (usage.get("days_data") or {}).get(key)
    if not isinstance(dv, dict):
        dv = {}
    summary = _day_summary(key, dv)
    hours = [int(v or 0) for v in (dv.get("hours") or [])][:24]
    hours += [0] * (24 - len(hours))
    saved = float(dv.get("saved") or 0.0)

    model_labels = usage.get("model_labels") or {}
    models = []
    for name, mu in (dv.get("models") or {}).items():
        if not isinstance(mu, dict):
            continue
        tin = int(mu.get("in") or 0)
        tcached = int(mu.get("cached") or 0)
        tout = int(mu.get("out") or 0)
        tthoughts = int(mu.get("thoughts") or 0)
        models.append({
            "model": name,
            "label": model_labels.get(name) or mod_quota.model_label(name),
            "tokens": tin + tcached + tout + tthoughts,
            "in": tin,
            "cached": tcached,
            "out": tout,
            "thoughts": tthoughts,
            "runs": int(mu.get("runs") or 0),
            "cost": round(float(mu.get("cost") or 0.0), 4),
            "saved": round(float(mu.get("saved") or 0.0), 4),
        })
    models.sort(key=lambda m: (m["tokens"], m["runs"]), reverse=True)

    req_rows: list = []
    req_agg: dict = {}
    try:
        req_rows, _meta = mod_request_log.agy_request_log_rows(days=0, start=key, end=key)
        req_agg = mod_request_log._req_aggregate(req_rows)
    except Exception:
        req_rows = []
        req_agg = {}
    req_available = bool(req_rows)
    req_count = len(req_rows)
    has_hourly = any(hours)
    has_detail = has_hourly or req_available
    empty = summary["tokens"] == 0 and summary["runs"] == 0 and not req_available
    detail_only_daily = (not empty) and (not has_detail)
    requests = req_count if req_available else summary["runs"]
    return {
        "ok": True,
        "date": key,
        "tokens": summary["tokens"],
        "in": summary["in"],
        "cached": summary["cached"],
        "out": summary["out"],
        "thoughts": summary["thoughts"],
        "runs": summary["runs"],
        "cost": summary["cost"],
        "saved": round(saved, 4),
        "cache_hit_rate": summary["hit_rate"],
        "hours": hours,
        "has_hourly": has_hourly,
        "requests": int(requests),
        "requests_source": "log" if req_available else "runs",
        "request_log": {
            "available": req_available,
            "count": req_count,
            "cost": round(float(req_agg.get("cost") or 0.0), 2) if req_available else 0.0,
            "hit_rate": req_agg.get("hit_rate") if req_available else None,
            "speed": req_agg.get("speed") if req_available else None,
        },
        "models": models,
        "has_detail": has_detail,
        "detail_only_daily": detail_only_daily,
        "empty": empty,
        "note": ("已超过明细保留期，仅显示按天汇总" if detail_only_daily else ""),
    }
