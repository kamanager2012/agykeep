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


def desktop_plan() -> dict:
    """切号前展示用：桌面端目录、app_storage.json 与待清理的 scope 文件。"""
    ds = desktop_status()
    return {
        "available": ds["available"],
        "dirs": ds["dirs"],
        "app_storage": ds["app_storage"],
        "scope_files": [str(p) for p in _scope_paths() if p.exists()],
    }


def settings_path() -> Path:
    """agy CLI 的 settings.json：优先跟随当前 live 凭据所在目录。"""
    try:
        live_parent = Path(mod_accounts.active_live_token_path()).parent
    except Exception:
        live_parent = mod_state.CLI_DIR
    return live_parent / "settings.json"


def _load_settings_doc(path: Path) -> tuple[dict | None, str, bool]:
    """读取 settings.json：返回 (doc, error, exists)；只读、不创建。"""
    if not path.is_file():
        return {}, "", False
    try:
        raw = path.read_text(encoding="utf-8")
        doc = json.loads(raw) if raw.strip() else {}
        if not isinstance(doc, dict):
            raise ValueError("顶层不是对象")
    except Exception as exc:
        return None, str(exc), True
    return doc, "", True


def _doc_summary(doc: dict | None) -> dict:
    """settings.json 的无敏感摘要：只展示 gcp 块、modelProvider 与其余键数量。"""
    if not isinstance(doc, dict):
        return {"gcp": None, "model_provider": "", "other_keys": 0}
    gcp = doc.get("gcp")
    gcp_summary = None
    if isinstance(gcp, dict):
        gcp_summary = {"project": str(gcp.get("project") or ""),
                       "location": str(gcp.get("location") or "")}
    mp = doc.get("modelProvider")
    return {
        "gcp": gcp_summary,
        "model_provider": mp if isinstance(mp, str) else "",
        "other_keys": len([k for k in doc if k not in ("gcp", "modelProvider")]),
    }


def read_settings_summary(path: Path | None = None) -> dict:
    """当前 settings.json 的只读摘要，供设置页 / 账号详情展示（不包含其他键的值）。"""
    p = Path(path) if path is not None else settings_path()
    doc, error, exists = _load_settings_doc(p)
    out = {"path": str(p), "exists": exists, "gcp": None, "model_provider": "",
           "model_provider_conflict": False, "other_keys": 0, "error": ""}
    if error:
        out["error"] = "settings.json 无法解析: " + error
        return out
    summary = _doc_summary(doc)
    out.update(summary)
    out["model_provider_conflict"] = (
        str(out.get("model_provider") or "").strip().lower() == "gemini")
    return out


def _build_gcp_plan(cred: dict, path: Path | None = None) -> tuple[dict, dict | None, bool]:
    """计算 settings.json 将要发生的变化（与 sync_gcp_settings 共用同一套判断）。"""
    p = Path(path) if path is not None else settings_path()
    is_gcp = mod_accounts.credential_is_gcp(cred)
    project = mod_accounts.credential_project(cred) if is_gcp else ""
    region = (mod_accounts.credential_region(cred) or "global") if is_gcp else ""
    doc, load_error, exists = _load_settings_doc(p)
    before = _doc_summary(doc)
    plan = {
        "ok": True, "changed": False, "action": "none", "path": str(p),
        "project": project, "location": region, "is_gcp": is_gcp, "exists": exists,
        "before": before,
        "after": {"gcp": before["gcp"], "model_provider": before["model_provider"]},
        "model_provider_removed": False, "gcp_removed": False, "gcp_set": False,
        "error": "",
    }
    if is_gcp and not project:
        plan.update({"ok": False, "action": "error",
                     "error": "GCP 凭据缺少 project_id，未改动 settings.json"})
        return plan, None, False
    if load_error:
        plan.update({"ok": False, "action": "error",
                     "error": f"settings.json 无法解析，未改动: {load_error}"})
        return plan, None, False
    if not exists and not is_gcp:
        return plan, doc, False
    out_doc = dict(doc or {})
    changed = False
    mp = out_doc.get("modelProvider")
    if isinstance(mp, str) and mp.strip().lower() == "gemini":
        out_doc.pop("modelProvider", None)
        plan["model_provider_removed"] = True
        changed = True
    gcp_removed = False
    gcp_set = False
    if is_gcp:
        desired = {"project": project, "location": region or "global"}
        existing = out_doc.get("gcp")
        if (not isinstance(existing, dict) or existing.get("project") != desired["project"]
                or existing.get("location") != desired["location"]):
            out_doc["gcp"] = desired
            gcp_set = True
            changed = True
    elif "gcp" in out_doc:
        out_doc.pop("gcp", None)
        gcp_removed = True
        changed = True
    after = _doc_summary(out_doc)
    plan.update({
        "changed": changed,
        "model_provider_removed": plan["model_provider_removed"],
        "gcp_removed": gcp_removed,
        "gcp_set": gcp_set,
        "after": {"gcp": after["gcp"], "model_provider": after["model_provider"]},
    })
    if changed:
        if is_gcp:
            plan["action"] = "set" if gcp_set else "cleaned"
        else:
            plan["action"] = "removed" if gcp_removed else "cleaned"
    return plan, (out_doc if changed else None), changed


def plan_gcp_settings(cred: dict, path: Path | None = None) -> dict:
    """只读预览：切到该凭据后 settings.json 是写入、清理还是保持不变。"""
    plan, _doc, _changed = _build_gcp_plan(cred, path)
    return plan


def gcp_status_payload(target: dict | None = None) -> dict:
    """设置页 / 账号详情 / 切号预检共用的只读 GCP 状态（不联网、不写文件）。"""
    path = settings_path()
    try:
        live_cred = mod_accounts.read_live_credential()
    except Exception:
        live_cred = None
    live_cred = live_cred if isinstance(live_cred, dict) else {}
    live_claims = mod_accounts.account_claims(live_cred) if live_cred else {}
    live = {
        "email": live_claims.get("email") or str(live_cred.get("id_token_email") or ""),
        "auth_method": (mod_accounts.credential_auth_method(live_cred) if live_cred else ""),
        "gcp_project": (mod_accounts.credential_project(live_cred)
                        if live_cred and mod_accounts.credential_is_gcp(live_cred) else ""),
    }
    payload = {
        "ok": True,
        "live": live,
        "settings": read_settings_summary(path),
        "target": None,
        "plan": None,
    }
    if target is not None:
        cred = target.get("credential") or {}
        payload["target"] = {
            "id": target.get("id"),
            "email": mod_accounts.account_email(target),
            "label": mod_accounts.account_label(target),
            "auth_method": mod_accounts.credential_auth_method(cred),
            "gcp_project": mod_accounts.account_project(target),
        }
        payload["plan"] = plan_gcp_settings(cred, path)
    return payload


def sync_gcp_settings(cred: dict) -> dict:
    """按凭据同步 settings.json（对齐 agysw 的 SyncCLISettings 语义）。

    - 总是清理 modelProvider=="gemini"（与当前认证模式冲突的残留），其余键保留；
    - auth_method=="gcp" 且带 project_id：把 gcp 块替换为 {project, location}，
      location 缺省 global；settings.json 不存在时创建；
    - consumer：只在已有 gcp 块时删除；settings.json 不存在时不动。
    """
    plan, out_doc, changed = _build_gcp_plan(cred)
    if not plan["ok"]:
        return plan
    if not changed or out_doc is None:
        return plan
    path = Path(plan["path"])
    try:
        created_dir = not path.parent.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        if created_dir:
            try:
                os.chmod(path.parent, 0o700)
            except OSError:
                pass
        mod_util.atomic_write(
            path, (json.dumps(out_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o600)
    except OSError as exc:
        failed = dict(plan)
        failed.update({"ok": False, "changed": False, "action": "error",
                       "error": f"写入 settings.json 失败: {exc}"})
        return failed
    return plan
