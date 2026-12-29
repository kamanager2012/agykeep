"""环境变量冲突检测（只读）：找出会压过 agy 配置的 AGY_LLM_GATEWAY_* / 旧版 GEMINI_* 变量。

背景：agy 会先读 ``~/.gemini/config/config.json``，再让 ``AGY_LLM_GATEWAY_*`` 环境变量
逐字段压过文件（请求头还会合并），旧版网关字段是 ``GEMINI_API_KEY`` / ``GOOGLE_GEMINI_BASE_URL``。
agykeep 只面向官方 Google 登录、不配置网关，这些变量常来自以前装的第三方网关或别的工具，
会让人疑惑「切了号/改了配置怎么还走别的地址」。

本模块只做本地只读检查：不联网、不改任何 shell 启动文件；值一律脱敏后才返回/打印。
"""
from __future__ import annotations

import os
import re
import time
import urllib.parse
from pathlib import Path

from . import state as mod_state

GATEWAY_PREFIX = "AGY_LLM_GATEWAY_"

# 已知变量：按逻辑顺序列出，未知的 AGY_LLM_GATEWAY_* 也会被列出。
KNOWN_VARS: dict[str, tuple[str, str]] = {
    "AGY_LLM_GATEWAY_URL": ("gateway", "把 agy 的模型请求指向环境变量里的网关（逐字段压过 config.json 的 gateway）"),
    "AGY_LLM_GATEWAY_API_KEY": ("gateway", "提供网关鉴权 Key（配合 AGY_LLM_GATEWAY_URL 或旧版变量生效）"),
    "AGY_LLM_GATEWAY_WIRE_PROTOCOL": ("gateway", "覆盖网关协议（genai / openai），只在使用网关时生效"),
    "AGY_LLM_GATEWAY_MODELS": ("gateway", "覆盖网关模型列表"),
    "AGY_LLM_GATEWAY_EXTRA_MODELS": ("gateway", "向模型列表追加/改写网关模型"),
    "AGY_LLM_GATEWAY_HEADERS": ("gateway", "覆盖/合并网关请求头"),
    "AGY_LLM_GATEWAY_CA_CERT": ("gateway", "覆盖网关 TLS CA 证书路径"),
    "AGY_LLM_GATEWAY_PROXY_URL": ("gateway", "让网关请求走单独代理"),
    "AGY_LLM_GATEWAY_API_KEY_HELPER": ("gateway", "从外部命令动态获取网关 Key"),
    "AGY_LLM_GATEWAY_API_KEY_HELPER_TTL_SECONDS": ("gateway", "动态 Key 缓存秒数"),
    "AGY_LLM_GATEWAY_CLIENT_CERT": ("gateway", "覆盖网关客户端证书路径"),
    "AGY_LLM_GATEWAY_CLIENT_KEY": ("gateway", "覆盖网关客户端私钥路径"),
    "AGY_LLM_GATEWAY_TIER_PRO": ("gateway", "覆盖网关模型的 Pro 档位映射"),
    "AGY_LLM_GATEWAY_TIER_FLASH": ("gateway", "覆盖网关模型的 Flash 档位映射"),
    "AGY_LLM_GATEWAY_TIER_FLASH_LITE": ("gateway", "覆盖网关模型的 Flash-Lite 档位映射"),
    "GEMINI_API_KEY": ("legacy", "旧版网关 Key（旧版 agy 网关配置的 env.GEMINI_API_KEY）"),
    "GOOGLE_GEMINI_BASE_URL": ("legacy", "旧版网关地址（旧版 agy 网关配置的 env.GOOGLE_GEMINI_BASE_URL）"),
}

# 值含密钥/凭据特征的变量：整个值不显示
SECRET_HINTS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "HEADERS",
                "CLIENT_KEY", "API_KEY_HELPER")

_SHELL_ASSIGN_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
_FISH_SET_RE = re.compile(r"^\s*set\s+(?:-[A-Za-z]+\s+)*([A-Za-z_][A-Za-z0-9_]*)\s+(.*)$")
_MAX_SCAN_BYTES = 256 * 1024
_MAX_VALUE_SHOW = 96


def monitored_var(name: str) -> bool:
    return name in KNOWN_VARS or name.startswith(GATEWAY_PREFIX)


def _strip_quotes(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1]
    return text


def _redact_url(raw: str) -> tuple[str, bool]:
    """去掉 URL 里的账号密码、查询串与片段；返回 (显示值, 是否做了脱敏)。"""
    text = raw.strip()
    changed = False
    try:
        parsed = urllib.parse.urlsplit(text if "://" in text else "http://" + text)
        host = parsed.hostname or ""
        if not host:
            return "[已脱敏]", True
        if ":" in host:
            host = "[%s]" % host
        netloc = host + (":%d" % parsed.port if parsed.port else "")
        path = parsed.path or ""
        if parsed.username or parsed.password:
            changed = True
        if parsed.query or parsed.fragment:
            changed = True
        out = "%s://%s%s" % (parsed.scheme or "http", netloc, path)
    except Exception:
        out, changed = "[已脱敏]", True
    if changed:
        out += "?…" if "?" in raw else ""
    if len(out) > _MAX_VALUE_SHOW:
        out = out[:_MAX_VALUE_SHOW] + "…"
    return out, changed


def redact_value(var: str, raw) -> tuple[str, bool]:
    """把变量值转成可展示的脱敏文本；返回 (显示值, redacted)。"""
    text = "" if raw is None else str(raw)
    text = text.replace("\r", " ").replace("\n", " ")
    if not text:
        return "", False
    upper = var.upper()
    if any(hint in upper for hint in SECRET_HINTS):
        return "[已脱敏 · %d 字符]" % len(text), True
    if upper.endswith("_URL") or "URL" == upper:
        return _redact_url(text)
    if len(text) > _MAX_VALUE_SHOW:
        return text[:_MAX_VALUE_SHOW] + "…", False
    return text, False


def _impact_for(var: str) -> str:
    item = KNOWN_VARS.get(var)
    if item:
        return item[1]
    return "自定义 AGY_LLM_GATEWAY_* 变量，可能影响网关行为"


def _display_path(path: Path, home: Path) -> str:
    try:
        rel = path.resolve().relative_to(home.resolve())
        return "~/" + str(rel)
    except (OSError, ValueError):
        return str(path)


def default_shell_files(home: Path | None = None) -> list[Path]:
    home = Path(home) if home else mod_state.HOME
    candidates = [
        home / ".bashrc", home / ".bash_profile", home / ".profile",
        home / ".zshrc", home / ".zshenv", home / ".zprofile",
        home / ".config" / "fish" / "config.fish",
    ]
    envd = home / ".config" / "environment.d"
    try:
        if envd.is_dir():
            candidates.extend(sorted(envd.glob("*.conf")))
    except OSError:
        pass
    candidates.append(Path("/etc/environment"))
    out: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        try:
            resolved = str(path.resolve())
            if resolved in seen or not path.is_file():
                continue
            seen.add(resolved)
        except OSError:
            continue
        out.append(path)
    return out


def scan_shell_files(files: list | None = None, home: Path | None = None) -> tuple[list[dict], int]:
    """扫描 shell 启动文件里的受监控变量赋值，返回 (出现记录, 实际扫描文件数)。"""
    home = Path(home) if home else mod_state.HOME
    paths = default_shell_files(home) if files is None else [Path(p) for p in files]
    hits: list[dict] = []
    scanned = 0
    for path in paths:
        try:
            if not path.is_file():
                continue
            raw = path.read_bytes()[-_MAX_SCAN_BYTES:]
        except OSError:
            continue
        scanned += 1
        try:
            text = raw.decode("utf-8", errors="replace")
        except Exception:
            continue
        is_fish = path.name == "config.fish" or "fish" in path.parts
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if is_fish:
                m = _FISH_SET_RE.match(line)
                if not m:
                    continue
                name, value = m.group(1), _strip_quotes(m.group(2))
                prefix = "set -gx "
            else:
                m = _SHELL_ASSIGN_RE.match(line)
                if not m:
                    continue
                name, value = m.group(1), _strip_quotes(m.group(2))
                prefix = "export " if line.lstrip().startswith("export ") else ""
                # 去掉行尾注释（引号内的 # 极少见，这里只处理「空格+#」形式）
                if " #" in value and not value.startswith(("'", '"')):
                    value = value.split(" #", 1)[0].strip()
            if not monitored_var(name) or not value:
                continue
            shown, redacted = redact_value(name, value)
            hits.append({
                "var": name,
                "path": _display_path(path, home),
                "line": lineno,
                "value": shown,
                "redacted": bool(redacted),
                "excerpt": prefix + name + "=" + shown,
            })
    return hits, scanned


def check_env(env: dict | None = None, files: list | None = None,
              home: Path | None = None) -> dict:
    """检查会压过 agy 配置的环境变量。

    ``env=None`` 检查当前进程环境并扫描 shell 启动文件；传入 ``env`` 字典表示
    只检查这份隔离环境（默认不扫文件，除非显式传 ``files``）。只读、不改任何文件。
    """
    process_env = dict(os.environ) if env is None else dict(env)
    if files is None:
        files = None if env is None else []
    hits, files_scanned = scan_shell_files(files, home=home)
    home_path = Path(home) if home else mod_state.HOME

    present_in_process = [k for k, v in process_env.items()
                          if isinstance(k, str) and monitored_var(k) and str(v or "").strip()]
    file_vars = []
    for hit in hits:
        if hit["var"] not in file_vars:
            file_vars.append(hit["var"])
    # 顺序：已知变量按定义顺序，未知 AGY_LLM_GATEWAY_* 按字母序
    ordered = [k for k in KNOWN_VARS if k in present_in_process or k in file_vars]
    ordered += sorted(k for k in set(present_in_process + file_vars)
                      if k not in KNOWN_VARS)

    conflicts: list[dict] = []
    for var in ordered:
        in_process = var in present_in_process
        refs = [h for h in hits if h["var"] == var]
        raw_value = process_env.get(var) if in_process else (refs[0]["value"] if refs else "")
        if in_process:
            shown, redacted = redact_value(var, raw_value)
        else:
            shown, redacted = (refs[0]["value"], refs[0]["redacted"]) if refs else ("", False)
        scope = KNOWN_VARS.get(var, ("gateway", ""))[0]
        advice = []
        if in_process:
            advice.append("unset %s" % var)
        for ref in refs:
            advice.append("从 %s 第 %d 行删除（或整行注释）" % (ref["path"], ref["line"]))
        conflicts.append({
            "var": var,
            "scope": scope,
            "value": shown,
            "redacted": bool(redacted),
            "in_process": in_process,
            "files": [{"path": r["path"], "line": r["line"], "excerpt": r["excerpt"]} for r in refs],
            "impact": _impact_for(var),
            "advice": advice,
        })

    hints: list[str] = []
    if conflicts:
        names = ", ".join(c["var"] for c in conflicts[:4])
        if len(conflicts) > 4:
            names += " …"
        hints.append("发现 %d 个会压过 agy 配置的环境变量（%s）：agy 会优先使用它们，"
                     "可能把请求导向第三方网关；不需要时在运行 agy 的 shell 里 unset，"
                     "或从 shell 启动文件里移除后重开终端 / 重启 agykeep 服务" % (len(conflicts), names))
        if any(c["files"] for c in conflicts):
            hints.append("有变量写在 shell 启动文件里：新开的终端会继续继承；本工具不会自动修改这些文件，请手动编辑")
    return {
        "ok": not conflicts,
        "conflicts": conflicts,
        "hints": hints,
        "files_scanned": files_scanned,
        "scanned_files": [_display_path(Path(p), home_path) for p in (files if files is not None else default_shell_files(home_path))],
        "monitored": len(KNOWN_VARS),
        "ts": int(time.time()),
    }
