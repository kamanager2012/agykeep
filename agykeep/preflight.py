"""切号前预检：只读检查账号、凭据可写性、运行会话、钥匙串与同步目标。

不联网、不改账号库、不写凭据；给 `agykeep preflight` 与 `use` 前的温馨提示共用。
"""
from __future__ import annotations

import os
from pathlib import Path

from . import accounts as mod_accounts
from . import credentials as mod_credentials
from . import state as mod_state
from . import targets as mod_targets
from . import util as mod_util
from . import vault as mod_vault


def _check(checks: list, name: str, ok: bool, detail: str = "", level: str = "error",
           ident: str = "") -> None:
    checks.append({"id": ident or name, "name": name, "ok": bool(ok),
                   "level": level, "detail": detail})


def _dir_writable(path: Path) -> bool:
    """目录可写（不存在时看最近的已存在父目录能否创建）。未创建任何目录。"""
    cur = Path(path)
    while not cur.exists():
        parent = cur.parent
        if parent == cur:
            return False
        cur = parent
    return cur.is_dir() and os.access(str(cur), os.W_OK)


def run_preflight(store: dict, target: dict | None = None, *, restart: bool = False,
                  sync: bool = True, keyring: bool = True, targets=None,
                  full_sync: bool = False, include_runtime: bool = True) -> dict:
    """返回 ``{"ok", "problems", "warnings", "checks", "target", "targets"}``。"""
    checks: list[dict] = []
    try:
        target_names = mod_targets.normalize_sync_targets(targets, full_sync=full_sync)
    except ValueError as exc:
        target_names = ["cli"]
        _check(checks, "同步目标", False, str(exc), "error", "targets")

    accounts = list((store or {}).get("accounts", {}).values())
    _check(checks, "账号库", True, "%d 个账号 · %s" % (len(accounts), mod_state.STORE_PATH), "info", "store")

    if target is not None:
        label = mod_accounts.account_label(target)
        disabled = bool(target.get("disabled"))
        reason = str(target.get("disabled_reason") or "").strip()
        _check(checks, "账号状态", not disabled,
               ("%s 已禁用%s（加 --force 可强制切换）" % (
                   label, ("：" + reason[:80]) if reason else "")) if disabled else label + " 可用",
               "error", "disabled")
        reauth = bool(target.get("requires_reauth"))
        _check(checks, "需要重新登录", not reauth,
               ("%s 需要重新登录：%s" % (label, str(target.get("reauth_reason") or "refresh_token 失效")))
               if reauth else "凭据可正常使用", "error", "reauth")
        cred = target.get("credential") or {}
        tok = cred.get("token") if isinstance(cred.get("token"), dict) else {}
        has_tok = bool(tok.get("access_token") or tok.get("refresh_token"))
        _check(checks, "凭据完整", has_tok, "access/refresh token 均在" if has_tok else "凭据缺少 token",
               "error", "credential")
        scope_state = mod_accounts.credential_scope_state(cred)
        if scope_state is False:
            _check(checks, "aicode scope", False,
                   "凭据记录的 scope 缺少 %s（agy 会要求重新登录；请用官方 agy 重新授权，或 --force）"
                   % mod_accounts.AICODE_SCOPE, "error", "aicode")
        elif scope_state is True:
            _check(checks, "aicode scope", True, "凭据记录包含 aicode scope", "info", "aicode")
        else:
            _check(checks, "aicode scope", True, "凭据未记录 scope（由官方 agy 登录时校验）", "info", "aicode")
        exp = mod_accounts.account_expiry(target)
        if exp:
            left = exp - mod_util.now()
            _check(checks, "令牌有效期", left > 0,
                   ("剩 " + mod_util.human_left(exp)) if left > 0 else "已过期，官方 agy 下次请求会自动续期",
                   "warn", "token_expiry")
        else:
            _check(checks, "令牌有效期", True, "凭据未带 expiry（由官方 agy 判断）", "info", "token_expiry")
        project = mod_accounts.account_project(target)
        if project:
            _check(checks, "GCP 项目", True, "切换到 GCP 模式：%s（region %s）" % (
                project, mod_accounts.credential_region(cred) or "global"), "info", "gcp")
        else:
            existing_gcp = False
            try:
                settings = Path(mod_accounts.active_live_token_path()).parent / "settings.json"
                if settings.is_file():
                    import json
                    doc = json.loads(settings.read_text(encoding="utf-8"))
                    existing_gcp = isinstance(doc, dict) and "gcp" in doc
            except Exception:
                existing_gcp = False
            if existing_gcp:
                _check(checks, "GCP 设置", True, "目标为 consumer 账号，将清理 settings.json 的 gcp 块", "info", "gcp")

    live_path = Path(mod_accounts.active_live_token_path())
    _check(checks, "凭据目录可写", _dir_writable(live_path.parent),
           str(live_path.parent), "error", "live_writable")
    _check(checks, "账号库目录可写", _dir_writable(Path(mod_state.STORE_PATH).parent),
           str(Path(mod_state.STORE_PATH).parent), "error", "store_writable")

    if keyring:
        tool = mod_credentials.keyring_tool()
        if tool:
            _check(checks, "系统钥匙串", True, tool, "info", "keyring")
        else:
            _check(checks, "系统钥匙串", False,
                   "未找到可用钥匙串工具（agycred / security / secret-tool），只写文件凭据", "warn", "keyring")
    else:
        _check(checks, "系统钥匙串", True, "已用 --no-keyring 跳过", "info", "keyring")

    if include_runtime:
        pids = mod_credentials.agy_pids()
        if pids and restart:
            _check(checks, "运行中的 agy", True,
                   "%d 个会话将结束并在原窗口重启续接（会中断当前回合）" % len(pids), "warn", "running")
        elif pids:
            _check(checks, "运行中的 agy", False,
                   "%d 个 agy 进程仍在用旧账号；新会话才生效，立即生效请加 --restart" % len(pids),
                   "warn", "running")
        else:
            _check(checks, "运行中的 agy", True, "没有运行中的 agy 会话", "info", "running")
        if not sync:
            live = mod_accounts.read_live_credential()
            if live:
                live_email = (mod_accounts.account_claims(live).get("email") or "")
                _check(checks, "切前回收令牌", False,
                       "--no-sync 不会先收回当前登录（%s）刷新出的新令牌，可能丢失最新 refresh_token" % (
                           live_email or "未知账号"), "warn", "sync")
            else:
                _check(checks, "切前回收令牌", True, "当前没有 live 凭据可回收", "info", "sync")

        _check(checks, "加密快照", _dir_writable(mod_vault.snapshot_dir()),
               "切号前自动快照到 " + str(mod_vault.snapshot_dir()), "warn", "snapshot")

        if "desktop" in target_names:
            ds = mod_targets.desktop_status()
            _check(checks, "桌面端同步", ds["available"],
                   ("将同步 " + ", ".join(ds["dirs"])) if ds["available"] else
                   "未找到 Antigravity Desktop 配置目录（同步会跳过；可用 AGY_DESKTOP_HOME 指定）",
                   "warn", "desktop")
        if "ide" in target_names:
            gem = Path(mod_state.GEMINI_DIR)
            _check(checks, "IDE 兼容文件目录", _dir_writable(gem),
                   str(gem) + "（jetski / oauth_creds / google_accounts）", "warn", "ide")

    problems = sum(1 for c in checks if not c["ok"] and c["level"] == "error")
    warnings = sum(1 for c in checks if not c["ok"] and c["level"] == "warn")
    return {
        "ok": problems == 0,
        "problems": problems,
        "warnings": warnings,
        "checks": checks,
        "targets": target_names,
        "target": ({"id": target.get("id"), "email": mod_accounts.account_email(target),
                    "label": mod_accounts.account_label(target)} if target is not None else None),
    }
