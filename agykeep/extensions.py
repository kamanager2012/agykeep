"""Antigravity 扩展管理：MCP 服务器与全局提示词（v1.7.0）。

只读写本机文件，不联网、不代发模型请求：
- MCP：库保存在 ``<CONFIG_DIR>/extensions.json``（0600），按开关同步到
  ``~/.gemini/config/mcp_config.json`` 的 ``mcpServers``；保留未纳管条目与其他顶层键，
  关闭时写 ``disabled: true``（与 agy 自己的 ``agy mcp disable`` 一致），删除时移除条目。
- 提示词：预设库存在同一份 extensions.json；同时只启用一条，启用时写入
  ``~/.gemini/config/AGENTS.md``；启用前把原有内容存成预设并记下基线，停用时恢复基线
  （原先不存在则删除该文件），因此可逆、不丢手写内容。
- 每次覆盖 ``mcp_config.json`` / ``AGENTS.md`` 前把旧文件备份到
  ``<CONFIG_DIR>/backups/extensions/``（保留最近 20 份，不进 /api/backups 的 tar 列表）。
"""
from __future__ import annotations

import copy
import json
import os
import re
import secrets
import stat
import time
import urllib.parse
from pathlib import Path

from . import state as mod_state
from . import util as mod_util

LIBRARY_VERSION = 1

MCP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_SERVERS = 200
MAX_CMD_LEN = 512
MAX_ARGS = 200
MAX_ARG_LEN = 2000
MAX_ENV = 100
MAX_ENV_KEY = 128
MAX_ENV_VAL = 4000
MAX_HEADERS = 100
MAX_HEADER_VAL = 4000
MAX_URL_LEN = 2048

PROMPT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,32}$")
PROMPT_NAME_MAX = 80
PROMPT_DESC_MAX = 200
PROMPT_CONTENT_MAX = 100_000          # bytes per prompt (JSON body limit is 1 MiB)
PROMPT_WARN_BYTES = 24_000            # agy per-rule file cap from its built-in docs
MAX_PROMPTS = 100
BACKUP_KEEP = 20

DEFAULT_PROMPT_FILE = "AGENTS.md"


class ExtensionError(ValueError):
    """扩展管理的输入/文件错误（消息可直接给用户看）。"""


# ---------------------------------------------------------------- 路径与文件

def library_path() -> Path:
    return mod_state.CONFIG_DIR / "extensions.json"


def mcp_config_path() -> Path:
    return mod_state.SHARED_CONFIG / "mcp_config.json"


def prompt_target_path() -> Path:
    return mod_state.SHARED_CONFIG / DEFAULT_PROMPT_FILE


def extension_backup_dir() -> Path:
    return mod_state.BACKUP_DIR / "extensions"


def empty_library() -> dict:
    return {
        "version": LIBRARY_VERSION,
        "mcp": {"servers": {}},
        "prompts": {"items": [], "active_id": None, "baseline": None},
    }


def _normalize_library(data) -> dict:
    lib = empty_library()
    if not isinstance(data, dict):
        return lib
    mcp = data.get("mcp") if isinstance(data.get("mcp"), dict) else {}
    servers = mcp.get("servers") if isinstance(mcp.get("servers"), dict) else {}
    for name, entry in servers.items():
        if not isinstance(name, str) or not MCP_NAME_RE.match(name) or not isinstance(entry, dict):
            continue
        cfg = entry.get("config")
        if not isinstance(cfg, dict):
            continue
        try:
            created = int(entry.get("created_at") or 0)
            updated = int(entry.get("updated_at") or 0)
        except (TypeError, ValueError):
            created = updated = 0
        lib["mcp"]["servers"][name] = {
            "config": copy.deepcopy(cfg),
            "enabled": bool(entry.get("enabled", True)),
            "created_at": created,
            "updated_at": updated,
        }
        if len(lib["mcp"]["servers"]) >= MAX_SERVERS:
            break
    prompts = data.get("prompts") if isinstance(data.get("prompts"), dict) else {}
    items = prompts.get("items") if isinstance(prompts.get("items"), list) else []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = item.get("id")
        name = item.get("name")
        content = item.get("content")
        if not isinstance(pid, str) or not PROMPT_ID_RE.match(pid) or pid in seen:
            continue
        if not isinstance(name, str) or not name.strip() or not isinstance(content, str):
            continue
        seen.add(pid)
        try:
            created = int(item.get("created_at") or 0)
            updated = int(item.get("updated_at") or 0)
        except (TypeError, ValueError):
            created = updated = 0
        lib["prompts"]["items"].append({
            "id": pid,
            "name": name.strip()[:PROMPT_NAME_MAX],
            "description": str(item.get("description") or "")[:PROMPT_DESC_MAX],
            "content": content,
            "created_at": created,
            "updated_at": updated,
        })
        if len(lib["prompts"]["items"]) >= MAX_PROMPTS:
            break
    active = prompts.get("active_id")
    lib["prompts"]["active_id"] = active if isinstance(active, str) and active in seen else None
    baseline = prompts.get("baseline")
    if (isinstance(baseline, dict) and isinstance(baseline.get("existed"), bool)
            and isinstance(baseline.get("content"), str)):
        lib["prompts"]["baseline"] = {
            "existed": baseline["existed"],
            "content": baseline["content"],
        }
    return lib


def load_library() -> dict:
    path = library_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return empty_library()
    except OSError as exc:
        raise ExtensionError("读不了扩展库 %s: %s" % (path, exc))
    if not raw.strip():
        return empty_library()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ExtensionError("扩展库文件 extensions.json 损坏：%s" % (str(exc)[:140],))
    if not isinstance(data, dict):
        raise ExtensionError("扩展库文件 extensions.json 顶层必须是 JSON 对象")
    return _normalize_library(data)


def save_library(lib: dict) -> None:
    mod_util.atomic_write(library_path(), mod_util.json_dumps(lib), 0o600)


def _backup_extension_file(kind: str, path: Path, suffix: str = ".json") -> None:
    """把将被覆盖的原生文件备份到 backups/extensions/（空文件不备份，保留最近 20 份）。"""
    try:
        raw = path.read_bytes()
    except OSError:
        return
    if not raw:
        return
    backup_dir = extension_backup_dir()
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(backup_dir, 0o700)
    except OSError:
        return
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = backup_dir / ("%s-%s%s" % (kind, stamp, suffix))
    n = 1
    while target.exists():
        target = backup_dir / ("%s-%s-%d%s" % (kind, stamp, n, suffix))
        n += 1
    try:
        mod_util.atomic_write(target, raw, 0o600)
    except OSError:
        return
    try:
        old = sorted(backup_dir.glob(kind + "-*" + suffix))
        for stale in old[:-BACKUP_KEEP]:
            stale.unlink()
    except OSError:
        pass


def _existing_mode(path: Path, default: int) -> int:
    try:
        return stat.S_IMODE(path.stat().st_mode) & 0o777 or default
    except OSError:
        return default


# ---------------------------------------------------------------- MCP 校验

def clean_mcp_config(raw) -> dict:
    """校验并归一化单个 MCP 条目（只接受 agy 支持的 stdio / Streamable HTTP）。"""
    if not isinstance(raw, dict):
        raise ExtensionError("MCP 配置必须是 JSON 对象")
    cfg = copy.deepcopy(raw)
    cfg.pop("disabled", None)       # 启用状态由库里的 enabled 管理
    cfg.pop("type", None)           # 非 agy 字段，粘贴配置时可能带上
    command = cfg.get("command")
    url = cfg.get("url") if cfg.get("url") is not None else cfg.get("serverUrl")
    cfg.pop("serverUrl", None)
    if command is not None and url is not None:
        raise ExtensionError("command（本地命令）与 url（HTTP 地址）只能填写一种")
    if command is not None:
        if not isinstance(command, str) or not command.strip():
            raise ExtensionError("本地命令不能为空")
        command = command.strip()
        if len(command) > MAX_CMD_LEN or "\x00" in command:
            raise ExtensionError("本地命令过长或包含非法字符")
        args = cfg.get("args", [])
        if args is None:
            args = []
        if not isinstance(args, list) or any(not isinstance(a, str) for a in args):
            raise ExtensionError("args 必须是字符串数组")
        if len(args) > MAX_ARGS:
            raise ExtensionError("参数过多（最多 %d 项）" % MAX_ARGS)
        for arg in args:
            if len(arg) > MAX_ARG_LEN or "\x00" in arg:
                raise ExtensionError("单个参数过长或包含非法字符")
        env = cfg.get("env", {})
        if env is None:
            env = {}
        if not isinstance(env, dict):
            raise ExtensionError("环境变量必须是 KEY=VALUE 对象")
        clean_env: dict[str, str] = {}
        for key, val in env.items():
            if not isinstance(key, str) or not isinstance(val, str):
                raise ExtensionError("环境变量的键和值都必须是字符串")
            if not key.strip() or len(key) > MAX_ENV_KEY or "\x00" in key or "=" in key:
                raise ExtensionError("环境变量名不合法：%s" % str(key)[:40])
            if len(val) > MAX_ENV_VAL or "\x00" in val:
                raise ExtensionError("环境变量 %s 的值过长或包含非法字符" % key[:40])
            if len(clean_env) >= MAX_ENV:
                raise ExtensionError("环境变量过多（最多 %d 个）" % MAX_ENV)
            clean_env[key] = val
        cfg.pop("url", None)
        cfg.pop("headers", None)
        cfg["command"] = command
        if args:
            cfg["args"] = list(args)
        else:
            cfg.pop("args", None)
        if clean_env:
            cfg["env"] = clean_env
        else:
            cfg.pop("env", None)
        return cfg
    if url is not None:
        if not isinstance(url, str) or not url.strip():
            raise ExtensionError("HTTP 地址不能为空")
        url = url.strip()
        if len(url) > MAX_URL_LEN or "\x00" in url:
            raise ExtensionError("HTTP 地址过长或包含非法字符")
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ExtensionError("地址必须是 http:// 或 https:// 开头的完整 URL")
        if parsed.path.rstrip("/").endswith("/sse"):
            raise ExtensionError("agy 不支持旧版 SSE 端点；请改用 Streamable HTTP 地址（通常是 /mcp）")
        headers = cfg.get("headers", {})
        if headers is None:
            headers = {}
        if not isinstance(headers, dict):
            raise ExtensionError("请求头必须是 Key: Value 对象")
        clean_headers: dict[str, str] = {}
        for key, val in headers.items():
            if not isinstance(key, str) or not isinstance(val, str):
                raise ExtensionError("请求头的键和值都必须是字符串")
            if not key.strip() or len(key) > MAX_ENV_KEY or "\x00" in key:
                raise ExtensionError("请求头名称不合法：%s" % str(key)[:40])
            if len(val) > MAX_HEADER_VAL or "\r" in val or "\n" in val or "\x00" in val:
                raise ExtensionError("请求头 %s 的值过长或包含换行" % key[:40])
            if len(clean_headers) >= MAX_HEADERS:
                raise ExtensionError("请求头过多（最多 %d 个）" % MAX_HEADERS)
            clean_headers[key] = val
        cfg.pop("command", None)
        cfg.pop("args", None)
        cfg.pop("env", None)
        cfg["url"] = url
        if clean_headers:
            cfg["headers"] = clean_headers
        else:
            cfg.pop("headers", None)
        return cfg
    raise ExtensionError("需要填写 command（本地命令）或 url（HTTP 地址）")


def _clean_mcp_name(value) -> str:
    if not isinstance(value, str):
        raise ExtensionError("名称必须是字符串")
    name = value.strip()
    if not name:
        raise ExtensionError("名称不能为空")
    if not MCP_NAME_RE.match(name):
        raise ExtensionError("名称只能包含字母、数字、点、下划线、连字符，以字母或数字开头，最长 64 字符")
    return name


# ---------------------------------------------------------------- MCP 原生文件

def _read_live_mcp() -> tuple[dict, dict, str]:
    """返回 (doc, servers, error)。文件不存在/为空都视为没有服务器。"""
    path = mcp_config_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, {}, ""
    except OSError as exc:
        return {}, {}, "读不了 mcp_config.json：%s" % exc
    if not raw.strip():
        return {}, {}, ""
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        return {}, {}, "mcp_config.json 不是合法 JSON：%s" % str(exc)[:120]
    if not isinstance(doc, dict):
        return {}, {}, "mcp_config.json 顶层必须是 JSON 对象"
    servers = doc.get("mcpServers")
    if servers is None:
        servers = {}
    if not isinstance(servers, dict):
        return doc, {}, "mcp_config.json 的 mcpServers 必须是对象"
    return doc, servers, ""


def _live_entry_for(entry: dict) -> dict:
    item = copy.deepcopy(entry["config"])
    item["disabled"] = not bool(entry["enabled"])
    return item


def _write_live_and_library(live_servers: dict | None, lib: dict) -> None:
    """先写 mcp_config.json（带备份）再写库；库写失败时回滚原生文件。"""
    path = mcp_config_path()
    old_exists = path.exists()
    old_raw = None
    if live_servers is not None:
        doc, _cur, err = _read_live_mcp()
        if err:
            raise ExtensionError(err + "；请先修复该文件后再保存")
        old_raw = path.read_bytes() if old_exists else None
        doc = dict(doc)
        doc["mcpServers"] = live_servers
        _backup_extension_file("mcp_config", path)
        data = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        mod_util.atomic_write(path, data, _existing_mode(path, 0o600))
    try:
        save_library(lib)
    except Exception:
        if live_servers is not None:
            try:
                if old_exists and old_raw is not None:
                    mod_util.atomic_write(path, old_raw, _existing_mode(path, 0o600))
                elif not old_exists:
                    path.unlink()
            except OSError:
                pass
        raise


def _apply_managed_to_live(live_servers: dict, lib: dict, names: set[str] | None = None) -> dict:
    out = copy.deepcopy(live_servers)
    for name, entry in lib["mcp"]["servers"].items():
        if names is not None and name not in names:
            continue
        out[name] = _live_entry_for(entry)
    return out


def mcp_payload(lib: dict) -> dict:
    _doc, live_servers, err = _read_live_mcp()
    servers = []
    managed = lib["mcp"]["servers"]
    for name, entry in managed.items():
        live_raw = live_servers.get(name) if isinstance(live_servers.get(name), dict) else None
        if live_raw is not None:
            live_enabled = not bool(live_raw.get("disabled"))
            try:
                live_cfg = clean_mcp_config(live_raw)
            except ExtensionError:
                live_cfg = None
        else:
            live_enabled = None
            live_cfg = None
        servers.append({
            "name": name,
            "config": entry["config"],
            "enabled": bool(entry["enabled"]),
            "updated_at": entry.get("updated_at") or 0,
            "live_present": live_raw is not None,
            "live_enabled": live_enabled,
            "live_diff": (live_raw is None or live_enabled != bool(entry["enabled"])
                          or live_cfg != entry["config"]),
        })
    unmanaged = []
    for name, raw in live_servers.items():
        if not isinstance(name, str) or name in managed or not isinstance(raw, dict):
            continue
        cfg = {k: v for k, v in raw.items() if k != "disabled"}
        unmanaged.append({
            "name": name,
            "config": cfg,
            "enabled": not bool(raw.get("disabled")),
        })
    path = mcp_config_path()
    return {
        "path": str(path),
        "exists": path.exists(),
        "error": err,
        "servers": servers,
        "unmanaged": unmanaged,
    }


def _require_live_ok() -> tuple[dict, dict]:
    _doc, live_servers, err = _read_live_mcp()
    if err:
        raise ExtensionError(err + "；请先修复该文件后再保存")
    return _doc, live_servers


def mcp_save(name, config, enabled=None) -> dict:
    with mod_util.file_lock():
        name = _clean_mcp_name(name)
        cfg = clean_mcp_config(config)
        lib = load_library()
        servers = lib["mcp"]["servers"]
        if name not in servers and len(servers) >= MAX_SERVERS:
            raise ExtensionError("MCP 服务器数量已达上限（%d）" % MAX_SERVERS)
        if enabled is not None and not isinstance(enabled, bool):
            raise ExtensionError("enabled 必须是布尔值")
        _doc, live_servers = _require_live_ok()
        old = servers.get(name)
        now = int(mod_util.now())
        servers[name] = {
            "config": cfg,
            "enabled": bool(enabled) if enabled is not None else (bool(old["enabled"]) if old else True),
            "created_at": (old or {}).get("created_at") or now,
            "updated_at": now,
        }
        new_live = _apply_managed_to_live(live_servers, lib, {name})
        _write_live_and_library(new_live, lib)
        return {"name": name, "enabled": servers[name]["enabled"], "created": old is None}


def mcp_toggle(name, enabled) -> dict:
    with mod_util.file_lock():
        name = _clean_mcp_name(name)
        if not isinstance(enabled, bool):
            raise ExtensionError("enabled 必须是布尔值")
        lib = load_library()
        servers = lib["mcp"]["servers"]
        entry = servers.get(name)
        if entry is None:
            raise ExtensionError("没有这个 MCP 服务器：%s" % name)
        _doc, live_servers = _require_live_ok()
        entry["enabled"] = enabled
        entry["updated_at"] = int(mod_util.now())
        new_live = _apply_managed_to_live(live_servers, lib, {name})
        _write_live_and_library(new_live, lib)
        return {"name": name, "enabled": enabled}


def mcp_delete(name) -> dict:
    with mod_util.file_lock():
        name = _clean_mcp_name(name)
        lib = load_library()
        servers = lib["mcp"]["servers"]
        if name not in servers:
            raise ExtensionError("没有这个 MCP 服务器：%s" % name)
        _doc, live_servers = _require_live_ok()
        servers.pop(name, None)
        new_live = copy.deepcopy(live_servers)
        new_live.pop(name, None)
        _write_live_and_library(new_live, lib)
        return {"name": name, "deleted": True}


def mcp_sync() -> dict:
    with mod_util.file_lock():
        lib = load_library()
        _doc, live_servers = _require_live_ok()
        new_live = _apply_managed_to_live(live_servers, lib)
        changed = new_live != live_servers
        if changed:
            _write_live_and_library(new_live, lib)
        return {"synced": len(lib["mcp"]["servers"]), "changed": changed}


def mcp_import(names) -> dict:
    with mod_util.file_lock():
        if not isinstance(names, list) or any(not isinstance(n, str) for n in names):
            raise ExtensionError("names 必须是字符串数组")
        lib = load_library()
        _doc, live_servers, err = _read_live_mcp()
        if err:
            raise ExtensionError(err)
        servers = lib["mcp"]["servers"]
        imported: list[str] = []
        skipped: list[str] = []
        now = int(mod_util.now())
        for raw_name in names:
            name = _clean_mcp_name(raw_name)
            live_raw = live_servers.get(name)
            if not isinstance(live_raw, dict):
                skipped.append(name)
                continue
            enabled = not bool(live_raw.get("disabled"))
            if name in servers:
                # 同名只更新启用状态，配置仍以库里为准（与 cc-switch 一致）
                servers[name]["enabled"] = enabled
                servers[name]["updated_at"] = now
                imported.append(name)
                continue
            if len(servers) >= MAX_SERVERS:
                raise ExtensionError("MCP 服务器数量已达上限（%d）" % MAX_SERVERS)
            try:
                cfg = clean_mcp_config(live_raw)
            except ExtensionError as exc:
                raise ExtensionError("%s: %s" % (name, exc))
            servers[name] = {"config": cfg, "enabled": enabled, "created_at": now, "updated_at": now}
            imported.append(name)
        if imported:
            save_library(lib)
        return {"imported": imported, "skipped": skipped}


# ---------------------------------------------------------------- 提示词

def _clean_prompt_name(value) -> str:
    if not isinstance(value, str):
        raise ExtensionError("名称必须是字符串")
    name = value.strip()
    if not name:
        raise ExtensionError("名称不能为空")
    if "\n" in name or "\r" in name or "\x00" in name:
        raise ExtensionError("名称不能包含换行")
    if len(name) > PROMPT_NAME_MAX:
        raise ExtensionError("名称过长（最多 %d 字符）" % PROMPT_NAME_MAX)
    return name


def _clean_prompt_desc(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ExtensionError("说明必须是字符串")
    desc = value.strip()
    if "\x00" in desc:
        raise ExtensionError("说明包含非法字符")
    if len(desc) > PROMPT_DESC_MAX:
        raise ExtensionError("说明过长（最多 %d 字符）" % PROMPT_DESC_MAX)
    return desc


def _clean_prompt_content(value) -> str:
    if not isinstance(value, str):
        raise ExtensionError("正文必须是字符串")
    if "\x00" in value:
        raise ExtensionError("正文不能包含空字符")
    if not value.strip():
        raise ExtensionError("正文不能为空")
    if len(value.encode("utf-8")) > PROMPT_CONTENT_MAX:
        raise ExtensionError("正文过大（最多 %d KB）" % (PROMPT_CONTENT_MAX // 1000))
    return value


def _new_prompt_id(existing: set[str]) -> str:
    while True:
        pid = "p" + secrets.token_hex(6)
        if pid not in existing:
            return pid


def _unique_prompt_name(items: list[dict], base: str) -> str:
    names = {it["name"] for it in items}
    base = base[:PROMPT_NAME_MAX]
    if base not in names:
        return base
    n = 2
    while True:
        suffix = " (%d)" % n
        candidate = base[:PROMPT_NAME_MAX - len(suffix)] + suffix
        if candidate not in names:
            return candidate
        n += 1


def _read_text_file(path: Path) -> tuple[bool, str]:
    """返回 (exists, text)；非 UTF-8 或读不了抛 ExtensionError。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return False, ""
    except OSError as exc:
        raise ExtensionError("读不了目标文件 %s: %s" % (path, exc))
    try:
        return True, raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ExtensionError("目标文件 %s 不是 UTF-8 文本" % path)


def _write_prompt_target(content: str | None, lib: dict) -> None:
    """写目标文件（None = 删除）再写库；库写失败时回滚目标文件。"""
    path = prompt_target_path()
    try:
        old_raw = path.read_bytes()
        old_exists = True
    except FileNotFoundError:
        old_raw = None
        old_exists = False
    except OSError as exc:
        raise ExtensionError("读不了目标文件 %s: %s" % (path, exc))
    old_mode = _existing_mode(path, 0o644)
    if content is not None:
        _backup_extension_file("prompt_target", path, ".md")
        mod_util.atomic_write(path, content.encode("utf-8"), old_mode)
    else:
        if old_exists:
            _backup_extension_file("prompt_target", path, ".md")
            try:
                path.unlink()
            except FileNotFoundError:
                pass
    try:
        save_library(lib)
    except Exception:
        try:
            if old_exists and old_raw is not None:
                mod_util.atomic_write(path, old_raw, old_mode)
            elif not old_exists:
                try:
                    path.unlink()
                except OSError:
                    pass
        except OSError:
            pass
        raise


def _other_rule_files() -> list[dict]:
    target = prompt_target_path()
    candidates = (
        mod_state.SHARED_CONFIG / "GEMINI.md",
        mod_state.SHARED_CONFIG / "AGENTS.md",
        mod_state.GEMINI_DIR / "GEMINI.md",
        mod_state.GEMINI_DIR / "AGENTS.md",
    )
    out = []
    seen = set()
    for path in candidates:
        if path == target or path in seen:
            continue
        seen.add(path)
        try:
            if not path.is_file():
                continue
            size = path.stat().st_size
        except OSError:
            continue
        if size <= 0:
            continue
        out.append({"path": str(path), "name": path.name, "bytes": size,
                    "dir": "config" if path.parent == mod_state.SHARED_CONFIG else "gemini"})
    return out


def prompts_payload(lib: dict) -> dict:
    path = prompt_target_path()
    items = lib["prompts"]["items"]
    active_id = lib["prompts"]["active_id"]
    active = next((it for it in items if it["id"] == active_id), None)
    file_exists = False
    file_bytes = 0
    file_text: str | None = None
    read_error = ""
    try:
        raw = path.read_bytes()
        file_exists = True
        file_bytes = len(raw)
        try:
            file_text = raw.decode("utf-8")
        except UnicodeDecodeError:
            read_error = "目标文件不是 UTF-8 文本"
    except FileNotFoundError:
        pass
    except OSError as exc:
        read_error = "读不了目标文件：%s" % exc
    # 外部编辑器直接改了启用中的文件 → 把改动收回启用中的那一条，避免丢失
    if (active is not None and read_error == "" and file_text is not None
            and file_text.strip() and file_text != active["content"]):
        active["content"] = file_text
        active["updated_at"] = int(mod_util.now())
        try:
            save_library(lib)
        except OSError:
            pass
    file_matches = bool(active is not None and read_error == "" and file_text is not None
                        and file_text == active["content"])
    items_out = []
    for it in items:
        size = len(it["content"].encode("utf-8"))
        items_out.append({
            "id": it["id"],
            "name": it["name"],
            "description": it["description"],
            "content": it["content"],
            "bytes": size,
            "over_limit": size > PROMPT_WARN_BYTES,
            "active": it["id"] == active_id,
            "created_at": it.get("created_at") or 0,
            "updated_at": it.get("updated_at") or 0,
        })
    return {
        "target_path": str(path),
        "target_exists": file_exists,
        "target_bytes": file_bytes,
        "read_error": read_error,
        "active_id": active_id,
        "file_matches_active": file_matches,
        "baseline_saved": bool(lib["prompts"].get("baseline")),
        "warn_bytes": PROMPT_WARN_BYTES,
        "other_rules": _other_rule_files(),
        "items": items_out,
    }


def prompt_save(pid, name, description, content) -> dict:
    with mod_util.file_lock():
        name = _clean_prompt_name(name)
        desc = _clean_prompt_desc(description)
        text = _clean_prompt_content(content)
        lib = load_library()
        items = lib["prompts"]["items"]
        now = int(mod_util.now())
        if pid not in (None, ""):
            if not isinstance(pid, str):
                raise ExtensionError("id 必须是字符串")
            item = next((it for it in items if it["id"] == pid), None)
            if item is None:
                raise ExtensionError("提示词不存在")
            item["name"] = name
            item["description"] = desc
            item["content"] = text
            item["updated_at"] = now
            if lib["prompts"]["active_id"] == pid:
                _write_prompt_target(text, lib)
            else:
                save_library(lib)
            return {"id": pid, "created": False, "active": lib["prompts"]["active_id"] == pid}
        if len(items) >= MAX_PROMPTS:
            raise ExtensionError("提示词数量已达上限（%d）" % MAX_PROMPTS)
        new_id = _new_prompt_id({it["id"] for it in items})
        items.append({
            "id": new_id, "name": name, "description": desc, "content": text,
            "created_at": now, "updated_at": now,
        })
        save_library(lib)
        return {"id": new_id, "created": True, "active": False}


def prompt_delete(pid) -> dict:
    with mod_util.file_lock():
        if not isinstance(pid, str) or not pid:
            raise ExtensionError("缺少 id")
        lib = load_library()
        if lib["prompts"]["active_id"] == pid:
            raise ExtensionError("启用中的提示词不能删除，请先停用")
        items = lib["prompts"]["items"]
        keep = [it for it in items if it["id"] != pid]
        if len(keep) == len(items):
            raise ExtensionError("提示词不存在")
        lib["prompts"]["items"] = keep
        save_library(lib)
        return {"id": pid, "deleted": True}


def prompt_enable(pid) -> dict:
    with mod_util.file_lock():
        if not isinstance(pid, str) or not pid:
            raise ExtensionError("缺少 id")
        lib = load_library()
        items = lib["prompts"]["items"]
        item = next((it for it in items if it["id"] == pid), None)
        if item is None:
            raise ExtensionError("提示词不存在")
        path = prompt_target_path()
        file_exists, file_text = _read_text_file(path)
        active_id = lib["prompts"]["active_id"]
        active = next((it for it in items if it["id"] == active_id), None)
        now = int(mod_util.now())
        if active is None:
            # 从「未启用」进入启用：记下基线，并把原本的手写内容存成一条预设
            lib["prompts"]["baseline"] = {
                "existed": file_exists,
                "content": file_text,
            }
            if file_text.strip() and file_text != item["content"] and not any(
                    it["content"] == file_text for it in items):
                if len(items) >= MAX_PROMPTS:
                    raise ExtensionError("提示词数量已达上限（%d），无法自动保存原文件内容" % MAX_PROMPTS)
                items.append({
                    "id": _new_prompt_id({it["id"] for it in items}),
                    "name": _unique_prompt_name(items, "原始提示词"),
                    "description": "启用预设前自动保存的 AGENTS.md 原内容",
                    "content": file_text,
                    "created_at": now, "updated_at": now,
                })
        elif active["id"] != pid and file_exists and file_text.strip() and file_text != active["content"]:
            # 外部改过启用中的文件：先把改动收回正要停用的那一条
            active["content"] = file_text
            active["updated_at"] = now
        lib["prompts"]["active_id"] = pid
        _write_prompt_target(item["content"], lib)
        return {"id": pid, "active": True}


def prompt_disable() -> dict:
    with mod_util.file_lock():
        lib = load_library()
        active_id = lib["prompts"]["active_id"]
        if not active_id:
            return {"disabled": None, "active_id": None}
        path = prompt_target_path()
        file_exists, file_text = _read_text_file(path)
        active = next((it for it in lib["prompts"]["items"] if it["id"] == active_id), None)
        if active is not None and file_exists and file_text.strip() and file_text != active["content"]:
            active["content"] = file_text
            active["updated_at"] = int(mod_util.now())
        baseline = lib["prompts"].get("baseline")
        if isinstance(baseline, dict):
            new_content = baseline.get("content", "") if baseline.get("existed") else None
        else:
            new_content = "" if file_exists else None
        lib["prompts"]["active_id"] = None
        lib["prompts"]["baseline"] = None
        _write_prompt_target(new_content, lib)
        return {"disabled": active_id, "active_id": None}


def prompt_import(name=None) -> dict:
    with mod_util.file_lock():
        path = prompt_target_path()
        _exists, text = _read_text_file(path)
        if not text.strip():
            raise ExtensionError("目标文件不存在或为空，没有可导入的内容")
        lib = load_library()
        items = lib["prompts"]["items"]
        if len(items) >= MAX_PROMPTS:
            raise ExtensionError("提示词数量已达上限（%d）" % MAX_PROMPTS)
        base = name.strip() if isinstance(name, str) else ""
        base = base[:PROMPT_NAME_MAX] if base else (path.name + " 当前内容")
        now = int(mod_util.now())
        item = {
            "id": _new_prompt_id({it["id"] for it in items}),
            "name": _unique_prompt_name(items, base),
            "description": "导入自 " + str(path),
            "content": text,
            "created_at": now, "updated_at": now,
        }
        items.append(item)
        save_library(lib)
        return {"id": item["id"], "name": item["name"], "created": True}


# ---------------------------------------------------------------- 汇总与分发

def extensions_payload() -> dict:
    with mod_util.file_lock():
        try:
            lib = load_library()
            lib_error = ""
        except ExtensionError as exc:
            lib = empty_library()
            lib_error = str(exc)
        return {
            "ok": True,
            "library_path": str(library_path()),
            "library_error": lib_error,
            "mcp": mcp_payload(lib),
            "prompts": prompts_payload(lib),
        }


def mcp_action(payload: dict) -> dict:
    action = str(payload.get("action") or "").strip()
    if action == "save":
        return mcp_save(payload.get("name"), payload.get("config"), payload.get("enabled"))
    if action == "toggle":
        return mcp_toggle(payload.get("name"), payload.get("enabled"))
    if action == "delete":
        return mcp_delete(payload.get("name"))
    if action == "import":
        return mcp_import(payload.get("names"))
    if action == "sync":
        return mcp_sync()
    raise ExtensionError("未知操作：%s" % (action or "（空）"))


def prompts_action(payload: dict) -> dict:
    action = str(payload.get("action") or "").strip()
    if action == "save":
        return prompt_save(payload.get("id"), payload.get("name"),
                           payload.get("description"), payload.get("content"))
    if action == "delete":
        return prompt_delete(payload.get("id"))
    if action == "enable":
        return prompt_enable(payload.get("id"))
    if action == "disable":
        return prompt_disable()
    if action == "import":
        return prompt_import(payload.get("name"))
    raise ExtensionError("未知操作：%s" % (action or "（空）"))
