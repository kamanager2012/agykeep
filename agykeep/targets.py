"""额外同步目标：Antigravity 桌面端状态与 GCP 项目 settings 同步。

只写本机配置文件，不接触网络、不注入进程：
- 桌面端：移除 credential-user-scope，更新 app_storage.json 的上次登录邮箱与
  GCP 标记（与 Antigravity Desktop 2.x 的本地状态契约一致）。
- GCP：按凭据里的 auth_method / project_id / region 设置或清理
  ``~/.gemini/antigravity-cli/settings.json`` 的 ``gcp`` 块，并清理与当前
  模式冲突的 modelProvider=gemini，其他设置原样保留。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import accounts as mod_accounts
from . import state as mod_state
from . import util as mod_util

DESKTOP_HOME_ENV = "AGY_DESKTOP_HOME"
_LAST_LOGIN_EMAIL_KEY = "agy.onboarding.lastLoginUsername"
_LAST_LOGIN_GCP_KEY = "agy.onboarding.lastLoginIsGcpTos"
_SCOPE_FILE = "credential-user-scope"
_APP_STORAGE = "app_storage.json"

SYNC_TARGETS = ("cli", "desktop", "ide")


def normalize_sync_targets(targets=None, *, full_sync: bool = False) -> list[str]:
    """把 --target / --full-sync 归一成有序去重目标列表；CLI 凭据始终是基础目标。"""
    raw: list[str] = []
    if targets is None:
        raw = []
    elif isinstance(targets, str):
        raw = [part for part in targets.replace(",", " ").split() if part]
    else:
        for item in targets:
            raw.extend(str(item).replace(",", " ").split())
    picked: set[str] = set()
    for item in raw:
        name = str(item).strip().lower()
        if not name:
            continue
        if name == "all":
            picked.update(SYNC_TARGETS)
        elif name in SYNC_TARGETS:
            picked.add(name)
        else:
            raise ValueError("未知同步目标: %s（可选 cli / desktop / ide / all）" % item)
    if full_sync:
        picked.add("ide")
    picked.add("cli")
    return [name for name in SYNC_TARGETS if name in picked]


def desktop_config_dirs() -> list[Path]:
    """桌面端配置目录候选（按平台；可用 AGY_DESKTOP_HOME 覆盖）。"""
    override = os.environ.get(DESKTOP_HOME_ENV)
    if override:
        return [Path(override).expanduser()]
    home = mod_state.HOME
    if sys.platform == "darwin":
        return [home / "Library" / "Application Support" / "Antigravity"]
    if os.name == "nt" or sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA")
        return [Path(appdata) / "Antigravity" if appdata else home / "AppData" / "Roaming" / "Antigravity"]
    # Linux / WSL：Antigravity/ 与 language_server 写的小写 antigravity/ 都检查
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    return [base / "Antigravity", base / "antigravity"]


def _scope_paths() -> list[Path]:
    paths: list[Path] = []
    for directory in desktop_config_dirs():
        paths.append(directory / _SCOPE_FILE)
    # Linux 大小写回退：两个候选目录都清理一遍，去重保持顺序
    out: list[Path] = []
    seen = set()
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def desktop_status() -> dict:
    dirs = [d for d in desktop_config_dirs() if d.is_dir()]
    return {
        "available": bool(dirs),
        "dirs": [str(d) for d in dirs],
        "app_storage": [str(d / _APP_STORAGE) for d in dirs if (d / _APP_STORAGE).is_file()],
    }


def sync_desktop_state(cred: dict) -> dict:
    """让 Antigravity 桌面端本地状态跟随新账号；不改动不存在的目录。"""
    claims = mod_accounts.account_claims(cred)
    email = str(claims.get("email") or "").strip()
    is_gcp = mod_accounts.credential_is_gcp(cred)
    result: dict = {"available": False, "dirs": [], "removed_scope": [],
                    "storage_updated": [], "errors": []}
    dirs = [d for d in desktop_config_dirs() if d.is_dir()]
    result["dirs"] = [str(d) for d in dirs]
    if not dirs:
        return result
    result["available"] = True
    for scope_path in _scope_paths():
        try:
            if scope_path.exists():
                scope_path.unlink()
                result["removed_scope"].append(str(scope_path))
        except OSError as exc:
            result["errors"].append(f"移除 {scope_path} 失败: {exc}")
    for directory in dirs:
        storage_path = directory / _APP_STORAGE
        if not storage_path.is_file():
            continue
        try:
            raw = storage_path.read_text(encoding="utf-8")
            doc = json.loads(raw) if raw.strip() else {}
            if not isinstance(doc, dict):
                raise ValueError("顶层不是对象")
        except Exception as exc:
            result["errors"].append(f"{storage_path} 不是有效 JSON 对象，已跳过: {exc}")
            continue
        if email:
            doc[_LAST_LOGIN_EMAIL_KEY] = email
        doc[_LAST_LOGIN_GCP_KEY] = "true" if is_gcp else "false"
        try:
            mod_util.atomic_write(storage_path,
                                  (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                                  0o600)
            result["storage_updated"].append(str(storage_path))
        except OSError as exc:
            result["errors"].append(f"写入 {storage_path} 失败: {exc}")
    return result


def settings_path() -> Path:
    """agy CLI 的 settings.json：优先跟随当前 live 凭据所在目录。"""
    try:
        live_parent = Path(mod_accounts.active_live_token_path()).parent
    except Exception:
        live_parent = mod_state.CLI_DIR
    return live_parent / "settings.json"


def sync_gcp_settings(cred: dict) -> dict:
    """按凭据同步 settings.json（对齐 agysw 的 SyncCLISettings 语义）。

    - 总是清理 modelProvider=="gemini"（与当前认证模式冲突的残留），其余键保留；
    - auth_method=="gcp" 且带 project_id：把 gcp 块替换为 {project, location}，
      location 缺省 global；settings.json 不存在时创建；
    - consumer：只在已有 gcp 块时删除；settings.json 不存在时不动。
    """
    path = settings_path()
    is_gcp = mod_accounts.credential_is_gcp(cred)
    project = mod_accounts.credential_project(cred) if is_gcp else ""
    region = (mod_accounts.credential_region(cred) or "global") if is_gcp else ""
    result = {"ok": True, "changed": False, "action": "none", "path": str(path),
              "project": project, "location": region}
    if is_gcp and not project:
        return {"ok": False, "changed": False, "action": "error", "path": str(path),
                "error": "GCP 凭据缺少 project_id，未改动 settings.json"}
    doc: dict = {}
    if path.is_file():
        try:
            raw = path.read_text(encoding="utf-8")
            doc = json.loads(raw) if raw.strip() else {}
            if not isinstance(doc, dict):
                raise ValueError("顶层不是对象")
        except Exception as exc:
            return {"ok": False, "changed": False, "action": "error", "path": str(path),
                    "error": f"settings.json 无法解析，未改动: {exc}"}
    elif not is_gcp:
        return result
    changed = False
    mp = doc.get("modelProvider")
    if isinstance(mp, str) and mp.strip().lower() == "gemini":
        doc.pop("modelProvider", None)
        changed = True
    gcp_removed = False
    gcp_set = False
    if is_gcp:
        desired = {"project": project, "location": region or "global"}
        existing = doc.get("gcp")
        if (not isinstance(existing, dict) or existing.get("project") != desired["project"]
                or existing.get("location") != desired["location"]):
            doc["gcp"] = desired
            gcp_set = True
            changed = True
    elif "gcp" in doc:
        doc.pop("gcp", None)
        gcp_removed = True
        changed = True
    if not changed:
        return result
    try:
        created_dir = not path.parent.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        if created_dir:
            try:
                os.chmod(path.parent, 0o700)
            except OSError:
                pass
        mod_util.atomic_write(
            path, (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o600)
    except OSError as exc:
        return {"ok": False, "changed": False, "action": "error", "path": str(path),
                "error": f"写入 settings.json 失败: {exc}"}
    result["changed"] = True
    if is_gcp:
        result["action"] = "set" if gcp_set else "cleaned"
    else:
        result["action"] = "removed" if gcp_removed else "cleaned"
    return result
