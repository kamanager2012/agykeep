"""自定义模型定价与 models.dev 公开价目导入（v1.7.4）。

- 覆盖项保存在 ``<CONFIG_DIR>/pricing.json``（0600），每百万 Token 的
  ``input`` / ``output`` / ``cache_read`` / ``cache_write``（USD）；
- 匹配顺序：自定义精确模型 ID → 自定义前缀（最长优先）→ 内置 ``MODEL_PRICES``
  关键字 → 默认 gemini 档；查表时忽略大小写，并回退去掉 ``-high`` / ``-xhigh`` /
  ``-medium`` / ``-low`` / ``-tiered`` / ``-orchestrator`` 等后缀的基础模型；
  ``.`` / ``_`` / ``-`` 视为等价分隔符（如 ``claude-opus-5.5`` = ``claude-opus-5-5``）；
- 从 models.dev 拉取目录只由用户显式触发，只访问固定的公开 URL，不发送任何本机
  数据或凭据；目录仅保留 Google / Anthropic / OpenAI 三个官方供应商；
- 任何改价都会清空内存里的用量 / 请求日志聚合缓存（缓存签名也带价目文件签名，
  外部直接改 pricing.json 同样会自动按新价重算）。
"""
from __future__ import annotations

import gzip
import json
import math
import re
import threading
import time
import urllib.request

from . import state as mod_state
from . import util as mod_util

MODELS_DEV_URL = "https://models.dev/api.json"
CANONICAL_PROVIDERS = (
    ("google", "Google"),
    ("anthropic", "Anthropic"),
    ("openai", "OpenAI"),
)
SUFFIX_TOKENS = frozenset({
    "xhigh", "high", "medium", "low", "tiered", "orchestrator", "thinking", "trial", "a",
})
FALLBACK_PRICE = {"input": 1.5, "output": 9.0, "cache_read": 0.15, "cache_write": 0.0}
MODEL_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$")
MAX_ENTRIES = 500
MAX_PRICE = 10000.0
MAX_FETCH_BYTES = 20_000_000
FETCH_TIMEOUT = 15


class PricingError(ValueError):
    """自定义定价的输入 / 文件错误（消息可直接给用户看）。"""


class PricingFetchError(PricingError):
    """从 models.dev 拉取目录失败（网络 / 格式 / 体积）。"""


_PRICING_CACHE_LOCK = threading.RLock()
_PRICING_CACHE = {"key": None, "config": None, "error": "", "exact": None, "prefix": None}


def pricing_path():
    return mod_state.CONFIG_DIR / "pricing.json"


def empty_config() -> dict:
    return {"version": 1, "source": "", "updated_at": 0, "prices": {}}


def _canonical(text: str) -> str:
    return str(text or "").strip().lower().replace(".", "-").replace("_", "-")


def normalize_model_key(text) -> str:
    raw = str(text or "").strip()
    if not raw:
        raise PricingError("模型 ID 或前缀不能为空")
    if len(raw) > 120 or not MODEL_KEY_RE.match(raw):
        raise PricingError("模型名只能包含字母、数字及 . _ : / @ + -，不能有空格（最长 120 字符）")
    return raw.lower()


def normalize_model_candidates(model) -> list[str]:
    """模型 id 的候选写法：原样 → 逐级去掉能力/编排后缀 → 分隔符归一。"""
    low = str(model or "").strip().lower()
    if not low:
        return []
    stages = []
    seen = set()
    cur = low
    while cur and cur not in seen:
        seen.add(cur)
        stages.append(cur)
        if "-" in cur:
            base, tail = cur.rsplit("-", 1)
            if base and tail in SUFFIX_TOKENS:
                cur = base
                continue
        break
    out: list[str] = []
    for stage in stages:
        for cand in (stage, stage.replace(".", "-").replace("_", "-")):
            if cand and cand not in out:
                out.append(cand)
    return out


def _parse_price(label: str, value, *, required: bool, default: float = 0.0) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise PricingError("%s不能为空" % label)
        return default
    if isinstance(value, bool):
        raise PricingError("%s必须是数字" % label)
    if isinstance(value, str):
        text = value.strip()
        try:
            value = float(text)
        except ValueError:
            raise PricingError("%s必须是数字" % label)
    elif isinstance(value, (int, float)):
        value = float(value)
    else:
        raise PricingError("%s必须是数字" % label)
    if not math.isfinite(value) or value < 0:
        raise PricingError("%s不能小于 0" % label)
    if value > MAX_PRICE:
        raise PricingError("%s不能超过 %g" % (label, MAX_PRICE))
    return round(value, 6)


def _clean_text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    out = "".join(ch for ch in value.strip() if ch >= " " and ch != "\x7f")
    return out[:limit]


def _normalize_entry(model, entry: dict, now: int) -> tuple[str, dict]:
    key = normalize_model_key(model)
    if not isinstance(entry, dict):
        raise PricingError("「%s」的价格配置必须是对象" % key)
    pin = _parse_price("输入单价", entry.get("input"), required=True)
    pout = _parse_price("输出单价", entry.get("output"), required=True)
    pcache = _parse_price("缓存读单价", entry.get("cache_read"), required=False)
    pwrite = _parse_price("缓存写单价", entry.get("cache_write"), required=False)
    return key, {
        "input": pin,
        "output": pout,
        "cache_read": pcache,
        "cache_write": pwrite,
        "provider": _clean_text(entry.get("provider"), 40),
        "label": _clean_text(entry.get("label"), 120),
        "updated_at": now,
    }


def _normalize_config(data) -> dict:
    cfg = empty_config()
    if not isinstance(data, dict):
        return cfg
    source = data.get("source")
    if source in ("manual", "models.dev"):
        cfg["source"] = source
    try:
        cfg["updated_at"] = max(0, int(data.get("updated_at") or 0))
    except (TypeError, ValueError):
        cfg["updated_at"] = 0
    prices = data.get("prices")
    if not isinstance(prices, dict):
        return cfg
    for model in sorted(prices):
        if len(cfg["prices"]) >= MAX_ENTRIES:
            break
        try:
            key, entry = _normalize_entry(model, prices[model], int(entry_now(prices[model])))
        except (PricingError, TypeError, ValueError):
            continue
        if key in cfg["prices"]:
            continue
        cfg["prices"][key] = entry
    return cfg


def entry_now(entry) -> int:
    if not isinstance(entry, dict):
        return 0
    try:
        return max(0, int(entry.get("updated_at") or 0))
    except (TypeError, ValueError):
        return 0


def _file_signature() -> str:
    path = pricing_path()
    try:
        st = path.stat()
        return "%s:%d:%d" % (path, st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        return "%s:missing" % path
    except OSError:
        return "%s:unreadable" % path


def signature() -> str:
    """价目文件当前签名；聚合缓存用它判断是否需要按新价重算。"""
    return _file_signature()


def _read_cached() -> tuple[dict, str]:
    path = pricing_path()
    try:
        st = path.stat()
        sig = (str(path), st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        sig = (str(path), -1, -1)
        st = None
    except OSError as exc:
        return empty_config(), "读不了定价文件 pricing.json：%s" % str(exc)[:120]
    with _PRICING_CACHE_LOCK:
        if _PRICING_CACHE["key"] == sig and _PRICING_CACHE["config"] is not None:
            return _PRICING_CACHE["config"], _PRICING_CACHE["error"]
    if st is None:
        cfg = empty_config()
        err = ""
    else:
        err = ""
        try:
            raw = path.read_bytes()
            data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
            if not isinstance(data, dict):
                raise ValueError("顶层必须是 JSON 对象")
            cfg = _normalize_config(data)
            if cfg["prices"] and not cfg["updated_at"]:
                cfg["updated_at"] = max(0, int(st.st_mtime))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            cfg = empty_config()
            err = "定价文件 pricing.json 损坏：%s" % (str(exc)[:140],)
    with _PRICING_CACHE_LOCK:
        _PRICING_CACHE.update({"key": sig, "config": cfg, "error": err,
                               "exact": None, "prefix": None})
    return cfg, err


def load_config() -> tuple[dict, str]:
    """返回（归一化配置, 错误消息）；文件损坏时运行期回退到内置价目。"""
    return _read_cached()


def _build_index(cfg: dict) -> tuple[dict, list]:
    exact: dict[str, tuple[str, dict]] = {}
    prefix: list[tuple[str, str, dict]] = []
    for key in sorted(cfg["prices"]):
        entry = cfg["prices"][key]
        variants = {key, _canonical(key)}
        for variant in variants:
            exact.setdefault(variant, (key, entry))
            prefix.append((variant, key, entry))
    prefix.sort(key=lambda item: (-len(item[0]), item[1]))
    return exact, prefix


def _lookup(cfg: dict, model: str):
    if not cfg["prices"]:
        return None
    with _PRICING_CACHE_LOCK:
        exact = _PRICING_CACHE.get("exact")
        prefix = _PRICING_CACHE.get("prefix")
    if exact is None or prefix is None:
        exact, prefix = _build_index(cfg)
        with _PRICING_CACHE_LOCK:
            if _PRICING_CACHE.get("config") is cfg:
                _PRICING_CACHE["exact"] = exact
                _PRICING_CACHE["prefix"] = prefix
    cands = normalize_model_candidates(model)
    for cand in cands:
        hit = exact.get(cand)
        if hit:
            return hit
    for cand in cands:
        for variant, key, entry in prefix:
            if cand.startswith(variant + "-"):
                return key, entry
    return None


def _resolve(model: str):
    cfg, err = _read_cached()
    if not err and cfg["prices"]:
        hit = _lookup(cfg, model)
        if hit:
            key, entry = hit
            return ((entry["input"], entry["output"], entry["cache_read"],
                     entry["cache_write"]), "custom", key)
    low = str(model or "").lower()
    for key, pin, pout, pcache in mod_state.MODEL_PRICES:
        if key in low:
            return (pin, pout, pcache, 0.0), "builtin", key
    f = FALLBACK_PRICE
    return (f["input"], f["output"], f["cache_read"], f["cache_write"]), "fallback", ""


def model_price(model: str) -> tuple[float, float, float, float]:
    """返回 (输入, 输出, 缓存读, 缓存写) 每百万 Token 的 USD 单价。"""
    return _resolve(model)[0]


def price_details(model: str) -> dict:
    """带来源的定价解析，供测试 / 排查使用。"""
    (pin, pout, pcache, pwrite), source, matched = _resolve(model)
    return {
        "model": str(model or ""),
        "input": pin,
        "output": pout,
        "cache_read": pcache,
        "cache_write": pwrite,
        "source": source,
        "matched": matched,
    }


def custom_count() -> int:
    cfg, err = _read_cached()
    return 0 if err else len(cfg["prices"])


def price_version() -> str:
    cfg, err = _read_cached()
    if err or not cfg["prices"]:
        return mod_state.MODEL_PRICE_VERSION
    stamp = int(cfg.get("updated_at") or 0)
    if stamp <= 0:
        return "custom"
    return "custom-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(stamp))


def builtin_rules() -> list[dict]:
    return [{"key": key, "input": pin, "output": pout,
             "cache_read": pcache, "cache_write": 0.0}
            for key, pin, pout, pcache in mod_state.MODEL_PRICES]


def _invalidate_runtime_caches() -> None:
    with mod_state._AGY_USAGE_LOCK:
        mod_state._AGY_USAGE_AGG.clear()
    with mod_state._REQ_LOCK:
        mod_state._REQ_FILE_CACHE.clear()


def _reset_mem_cache() -> None:
    with _PRICING_CACHE_LOCK:
        _PRICING_CACHE.update({"key": None, "config": None, "error": "",
                               "exact": None, "prefix": None})


def save_prices(items, source: str = "manual") -> dict:
    """校验并原子写入全部自定义覆盖项（整表替换）；返回归一化配置。"""
    if source not in ("manual", "models.dev"):
        raise PricingError("source 只能是 manual 或 models.dev")
    if not isinstance(items, list):
        raise PricingError("prices 必须是数组")
    if len(items) > MAX_ENTRIES:
        raise PricingError("自定义价目最多 %d 条" % MAX_ENTRIES)
    now = int(time.time())
    old_cfg, old_err = _read_cached()
    old_prices = {} if old_err else old_cfg.get("prices", {})
    prices: dict[str, dict] = {}
    seen_canon: dict[str, str] = {}
    for idx, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise PricingError("第 %d 行必须是对象" % idx)
        try:
            key, entry = _normalize_entry(item.get("model"), item, now)
        except PricingError as exc:
            raise PricingError("第 %d 行：%s" % (idx, exc))
        if key in prices:
            raise PricingError("第 %d 行：模型「%s」重复" % (idx, key))
        canon = _canonical(key)
        if canon in seen_canon:
            raise PricingError("第 %d 行：模型「%s」与「%s」仅分隔符不同，请保留一条" % (
                idx, key, seen_canon[canon]))
        seen_canon[canon] = key
        old = old_prices.get(key) or {}
        if not entry["provider"]:
            entry["provider"] = _clean_text(old.get("provider"), 40)
        if not entry["label"]:
            entry["label"] = _clean_text(old.get("label"), 120)
        prices[key] = entry
    cfg = {
        "version": 1,
        "source": "models.dev" if source == "models.dev" else "manual",
        "updated_at": now,
        "prices": prices,
    }
    payload = mod_util.json_dumps(cfg)
    with _PRICING_CACHE_LOCK:
        mod_util.atomic_write(pricing_path(), payload, 0o600)
        _reset_mem_cache()
    _invalidate_runtime_caches()
    return cfg


def clear_prices() -> dict:
    """删除 pricing.json 并清空聚合缓存，恢复内置价目。"""
    with _PRICING_CACHE_LOCK:
        try:
            pricing_path().unlink()
        except FileNotFoundError:
            pass
        _reset_mem_cache()
    _invalidate_runtime_caches()
    return empty_config()


def pricing_payload() -> dict:
    cfg, err = _read_cached()
    prices = []
    if not err:
        for key in sorted(cfg["prices"]):
            entry = cfg["prices"][key]
            prices.append({
                "model": key,
                "input": entry["input"],
                "output": entry["output"],
                "cache_read": entry["cache_read"],
                "cache_write": entry["cache_write"],
                "provider": entry.get("provider") or "",
                "label": entry.get("label") or "",
                "updated_at": entry.get("updated_at") or 0,
            })
    return {
        "ok": True,
        "path": str(pricing_path()),
        "error": err,
        "source": cfg.get("source") or "",
        "updated_at": int(cfg.get("updated_at") or 0),
        "prices": prices,
        "count": len(prices),
        "effective": "custom" if prices else "builtin",
        "price_version": price_version(),
        "builtin_version": mod_state.MODEL_PRICE_VERSION,
        "builtin": builtin_rules(),
        "fallback": dict(FALLBACK_PRICE),
        "canonical_providers": [{"id": pid, "name": name} for pid, name in CANONICAL_PROVIDERS],
        "models_dev_url": MODELS_DEV_URL,
    }


# ---------------------------------------------------------------- models.dev 导入

def _catalog_price(label: str, value, *, required: bool) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None if required else 0.0
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    elif isinstance(value, (int, float)):
        value = float(value)
    else:
        return None
    if not math.isfinite(value) or value < 0 or value > MAX_PRICE:
        return None
    return round(value, 6)


def parse_catalog(data) -> dict:
    """把 models.dev api.json 压缩成官方三家的精简价目列表。"""
    if not isinstance(data, dict):
        raise PricingFetchError("models.dev 返回格式不是 JSON 对象")
    models_out: list[dict] = []
    providers_out: list[dict] = []
    skipped = 0
    for pid, pname in CANONICAL_PROVIDERS:
        provider = data.get(pid)
        if not isinstance(provider, dict):
            continue
        entries = provider.get("models")
        if not isinstance(entries, dict):
            continue
        providers_out.append({"id": pid, "name": str(provider.get("name") or pname)[:80]})
        for model_id in sorted(entries):
            if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 120:
                skipped += 1
                continue
            raw = entries[model_id]
            if not isinstance(raw, dict):
                skipped += 1
                continue
            cost = raw.get("cost")
            if not isinstance(cost, dict):
                skipped += 1
                continue
            pin = _catalog_price("input", cost.get("input"), required=True)
            pout = _catalog_price("output", cost.get("output"), required=True)
            pcache = _catalog_price("cache_read", cost.get("cache_read"), required=False)
            pwrite = _catalog_price("cache_write", cost.get("cache_write"), required=False)
            if pin is None or pout is None or pcache is None or pwrite is None:
                skipped += 1
                continue
            models_out.append({
                "model": model_id.strip(),
                "provider": pid,
                "provider_name": str(provider.get("name") or pname)[:80],
                "name": _clean_text(raw.get("name"), 120) or model_id.strip(),
                "input": pin,
                "output": pout,
                "cache_read": pcache,
                "cache_write": pwrite,
            })
    return {"providers": providers_out, "models": models_out, "skipped": skipped}


def _http_get(url: str) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={
        "User-Agent": "agykeep/%s (local pricing import)" % mod_state.VERSION,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    })
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
        raw = resp.read(MAX_FETCH_BYTES + 1)
        if len(raw) > MAX_FETCH_BYTES:
            raise PricingFetchError("models.dev 返回内容过大（超过 20 MB）")
        if "gzip" in encoding:
            try:
                raw = gzip.decompress(raw)
            except OSError:
                raise PricingFetchError("models.dev 返回的 gzip 内容无法解压")
        if len(raw) > MAX_FETCH_BYTES:
            raise PricingFetchError("models.dev 返回内容过大（超过 20 MB）")
        return raw, resp.headers.get("Content-Type") or ""


def fetch_catalog() -> dict:
    """用户显式触发：只访问固定的 models.dev 公开目录，不带任何本机数据。"""
    try:
        raw, _ctype = _http_get(MODELS_DEV_URL)
    except PricingFetchError:
        raise
    except Exception as exc:
        msg = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        raise PricingFetchError("无法连接 models.dev：%s" % msg[:160])
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise PricingFetchError("models.dev 返回的不是合法 JSON")
    parsed = parse_catalog(data)
    if not parsed["models"]:
        raise PricingFetchError("models.dev 目录里没有找到 Google / Anthropic / OpenAI 的可用价目")
    return {
        "ok": True,
        "source": "models.dev",
        "url": MODELS_DEV_URL,
        "fetched_at": int(time.time()),
        "count": len(parsed["models"]),
        "providers": parsed["providers"],
        "models": parsed["models"],
        "skipped": parsed["skipped"],
    }


def pricing_action(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise PricingError("请求体必须是 JSON 对象")
    action = str(payload.get("action") or "").strip().lower()
    if action == "save":
        cfg = save_prices(payload.get("prices"), str(payload.get("source") or "manual"))
        out = pricing_payload()
        out["saved"] = len(cfg["prices"])
        return out
    if action == "clear":
        clear_prices()
        out = pricing_payload()
        out["cleared"] = True
        return out
    if action == "catalog":
        return fetch_catalog()
    raise PricingError("未知操作：%s" % action[:32])
