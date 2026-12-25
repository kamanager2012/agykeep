"""账号库：加载/保存/事务/备份/导入导出。"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import tarfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import conversations as mod_conversations
from . import quota_stats as mod_quota_stats
from . import state as mod_state
from . import util as mod_util
from . import vault as mod_vault



# ---------------------------------------------------------------- 账号库

def empty_store() -> dict:
    return {"version": 1, "active": None, "accounts": {}}



def _normalize_store(data: dict) -> dict:
    """把磁盘上的账号库收敛成可用形状：手改坏、旧格式、半截写入都不让上层崩。"""
    data.setdefault("version", 1)
    if not isinstance(data.get("active"), str) or not data.get("active"):
        data["active"] = None
    accounts = data.get("accounts")
    fixed: dict = {}
    dropped = 0
    if isinstance(accounts, dict):
        for aid, acct in accounts.items():
            if not isinstance(aid, str) or not isinstance(acct, dict):
                dropped += 1
                continue
            if not isinstance(acct.get("id"), str) or not acct.get("id"):
                acct["id"] = aid
            cred = acct.get("credential")
            if cred is not None and not isinstance(cred, dict):
                acct.pop("credential", None)
            elif isinstance(cred, dict) and not isinstance(cred.get("token"), dict):
                cred["token"] = {}
            acct["tags"] = mod_quota_stats._clean_tags(acct.get("tags"))
            acct["group"] = mod_quota_stats._clean_group(acct.get("group"))
            acct["sort_order"] = mod_quota_stats._clean_sort_order(acct.get("sort_order"))
            # v1.5.2 起资格预检已移除；旧版留下的结果可能过期，加载时丢弃，
            # 避免 UI/选号把「上次不可用」当成当前状态。
            for stale_key in ("agy_eligible", "agy_ineligible_code",
                              "agy_ineligible_reason", "agy_checked_at"):
                acct.pop(stale_key, None)
            fixed[aid] = acct
    data["accounts"] = fixed
    id_map = _sanitize_account_ids(data)
    log = data.get("switch_log")
    clean_log = []
    if isinstance(log, list):
        for item in log:
            if not isinstance(item, dict):
                continue
            try:
                ts = int(item.get("ts") or 0)
            except (TypeError, ValueError):
                continue
            if ts <= 0:
                continue
            rid = str(item.get("id") or "")
            pid = str(item.get("prev_id") or "")
            clean_log.append({"ts": ts, "id": id_map.get(rid, rid),
                              "email": str(item.get("email") or ""),
                              "prev_id": id_map.get(pid, pid)})
    clean_log.sort(key=lambda e: e["ts"])
    data["switch_log"] = clean_log[-5000:]
    if not isinstance(data.get("settings"), dict):
        data.pop("settings", None)
    if not isinstance(data.get("last_switch"), dict):
        data.pop("last_switch", None)
    if dropped:
        mod_conversations._note_error("store_normalize", ValueError("丢弃 %d 条格式错误的账号" % dropped))
    return data



def load_store() -> dict:
    if not mod_state.STORE_PATH.exists():
        return empty_store()
    try:
        data = json.loads(mod_state.STORE_PATH.read_text("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("顶层不是对象")
    except Exception as exc:
        return _recover_store(exc)
    return _normalize_store(data)



def _recover_store(exc: Exception) -> dict:
    """账号库损坏时从 .bak 自动恢复；损坏文件留档，不静默丢数据。"""
    bak = mod_state.STORE_PATH.with_name(mod_state.STORE_PATH.name + ".bak")
    try:
        data = json.loads(bak.read_text("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("备份顶层不是对象")
    except Exception:
        raise SystemExit(
            f"账号库损坏且 .bak 不可用: {mod_state.STORE_PATH}: {exc}\n"
            f"  备份: {bak}\n"
            f"  修复: agykeep restore <备份文件> --force，或重新 import")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    corrupt = mod_state.STORE_PATH.with_name(mod_state.STORE_PATH.name + f".corrupt-{stamp}")
    try:
        os.replace(mod_state.STORE_PATH, corrupt)
    except OSError:
        pass
    data = _normalize_store(data)
    mod_util.atomic_write(mod_state.STORE_PATH, mod_util.json_dumps(data), 0o600)
    try:
        print(f"agykeep: 账号库损坏，已从 .bak 自动恢复（损坏文件留档: {corrupt}）",
              file=sys.stderr, flush=True)
    except Exception:
        pass
    return data



def _store_mtime_ns() -> int:
    try:
        return mod_state.STORE_PATH.stat().st_mtime_ns
    except OSError:
        return -1



def save_store(store: dict) -> None:
    """统一在锁内写账号库；写前保留上一版 .bak，写入用原子替换。"""
    global _STORE_MTIME_NS
    _sanitize_account_ids(store)      # 所有写入的最后一道 id 防线
    mod_state.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with mod_util.file_lock():
        try:
            if mod_state.STORE_PATH.exists():
                bak = mod_state.STORE_PATH.with_name(mod_state.STORE_PATH.name + ".bak")
                shutil.copy2(mod_state.STORE_PATH, bak)
                os.chmod(bak, 0o600)
        except OSError:
            pass
        mod_util.atomic_write(mod_state.STORE_PATH, mod_util.json_dumps(store), 0o600)
        # 写盘后同步进程内缓存：ensure_fresh 等路径会「重读磁盘 → 只合并字段 → 写回」，
        # 若缓存仍指向旧 dict，下一次 get_store() 会因 mtime 已对齐而返回旧快照。
        mod_state._STORE_CACHE = store
        mod_state._STORE_MTIME_NS = _store_mtime_ns()



def get_store() -> dict:
    """服务端进程内规范 store：单实例缓存 + mtime 失效重载。

    HTTP 是多线程的，各自 load_store() 会拿到不同快照导致丢更新；
    统一从这里取同一个 dict，配合 save_store 的锁，跨进程（CLI）写入也能通过
    mtime 变化被感知并重载。
    """
    global _STORE_CACHE, _STORE_MTIME_NS
    if mod_state._STORE_CACHE is not None and _store_mtime_ns() == mod_state._STORE_MTIME_NS:
        return mod_state._STORE_CACHE
    with mod_util.file_lock():
        if mod_state._STORE_CACHE is None or _store_mtime_ns() != mod_state._STORE_MTIME_NS:
            mod_state._STORE_CACHE = load_store()
            mod_state._STORE_MTIME_NS = _store_mtime_ns()
    return mod_state._STORE_CACHE



@contextmanager
def store_txn():
    """账号库写事务：文件锁内重新读盘 → 私有副本修改 → 原子写回再发布缓存。

    修复跨进程「读-改-写」丢更新，同时隔离未提交的中间态，避免并发读线程看到半成品或脏回滚。
    """
    global _STORE_CACHE, _STORE_MTIME_NS
    mod_state.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with mod_util.file_lock():
        working = load_store()
        try:
            yield working
            save_store(working)
        except BaseException:
            # 事务未提交：清理可能被中途写入污染的进程缓存。
            mod_state._STORE_CACHE = None
            mod_state._STORE_MTIME_NS = -1
            raise



def secure_paths() -> None:
    """收紧数据目录/文件权限（兼容历史遗留的 0755/0644，防止同机其他用户读到邮箱）。"""
    for path in (mod_state.CONFIG_DIR, mod_state.PROFILE_DIR, mod_state.BACKUP_DIR,
                 mod_state.CACHE_DIR):
        try:
            path.mkdir(parents=True, exist_ok=True)
            os.chmod(path, 0o700)
        except OSError:
            pass
    sensitive = (
        mod_state.STORE_PATH,
        mod_state.STORE_PATH.with_name(mod_state.STORE_PATH.name + ".bak"),
        mod_state.LOCK_PATH,
        mod_state.LOGIN_FLOWS_PATH,
        mod_state.QUOTA_HISTORY_PATH,
        mod_state._QUOTA_CACHE_FILE,
    )
    for path in sensitive:
        try:
            if path.exists():
                os.chmod(path, 0o600)
        except OSError:
            pass



def _valid_backup_files() -> list[Path]:
    """backups/ 下合法的备份文件：非隐藏、普通文件、非符号链接、.tar.gz / .tar.gz.enc。"""
    base = mod_state.BACKUP_DIR
    if not base.is_dir():
        return []
    files: list[Path] = []
    try:
        entries = list(base.iterdir())
    except OSError:
        return files
    for path in entries:
        name = path.name
        if name.startswith(".") or not (name.endswith(".tar.gz") or name.endswith(".tar.gz.enc")):
            continue
        try:
            if path.is_symlink() or not path.is_file():
                continue
        except OSError:
            continue
        files.append(path)
    return files


def list_backups() -> list[dict]:
    """列出 backups/ 下的备份（最新在前）；元数据不含口令或内容。"""
    entries: list[tuple[int, str, dict]] = []
    for path in _valid_backup_files():
        try:
            st = path.stat()
        except OSError:
            continue
        row = {
            "name": path.name,
            "path": str(path),
            "size": st.st_size,
            "modified": int(st.st_mtime),
            "encrypted": path.name.endswith(".tar.gz.enc"),
            "safety": path.name.startswith("pre-restore-"),
        }
        entries.append((st.st_mtime_ns, path.name, row))
    entries.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [row for _ns, _name, row in entries]


def prune_backup_archives(keep: int = 10) -> list[str]:
    """只留最近 N 个合法备份，返回被删除的文件名列表。"""
    keep = max(1, int(keep))
    entries: list[tuple[int, str, Path]] = []
    for path in _valid_backup_files():
        try:
            entries.append((path.stat().st_mtime_ns, path.name, path))
        except OSError:
            continue
    entries.sort(key=lambda item: (item[0], item[1]), reverse=True)
    deleted: list[str] = []
    for _ns, _name, old in entries[keep:]:
        try:
            old.unlink()
            deleted.append(old.name)
        except OSError:
            pass
    return deleted


def _prune_backup_archives(keep: int = 10) -> None:
    """只留最近 N 个数据备份（明文 tar.gz 与加密 .tar.gz.enc），避免 backups/ 无限增长。"""
    prune_backup_archives(keep=keep)



def _tar_backup_bytes() -> bytes:
    targets = [p for p in (mod_state.STORE_PATH, mod_state.LOGIN_FLOWS_PATH, mod_state.QUOTA_HISTORY_PATH) if p.exists()]
    if not targets:
        raise SystemExit("没有可备份的数据（账号库为空）")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in targets:
            tar.add(str(path), arcname=path.name)
    return buf.getvalue()



def backup_config(out_path: str = "", *, encrypt: bool = False,
                  passphrase: str | None = None,
                  passphrase_file: str | None = None) -> Path:
    """备份账号库/登录流程/额度历史为 0600 文件（恢复用）。

    默认是兼容旧版的明文 tar.gz；传 ``encrypt=True``（或提供口令/口令文件）时
    在内存里加密成 AES-256-GCM 信封（``*.tar.gz.enc``），明文不会落盘。
    """
    mod_state.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    do_encrypt = bool(encrypt or passphrase or passphrase_file)
    default_name = f"agykeep-{stamp}.tar.gz.enc" if do_encrypt else f"agykeep-{stamp}.tar.gz"
    out = Path(out_path).expanduser() if out_path else mod_state.BACKUP_DIR / default_name
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = _tar_backup_bytes()
    if do_encrypt:
        try:
            pw = mod_vault.resolve_passphrase(passphrase, passphrase_file, prompt=True)
            payload = mod_vault.encrypt_with_passphrase(payload, pw)
        except mod_vault.VaultError as exc:
            raise SystemExit(str(exc))
    mod_util.atomic_write(out, payload, 0o600)
    _prune_backup_archives()
    return out



def restore_config(archive: str, *, force: bool = False,
                   passphrase: str | None = None,
                   passphrase_file: str | None = None) -> dict:
    """从 tar.gz / 加密信封恢复数据；只接受白名单文件名，恢复前自动备份当前数据。"""
    global _STORE_CACHE, _STORE_MTIME_NS
    src = Path(archive).expanduser()
    if not src.exists():
        raise SystemExit(f"备份文件不存在: {src}")
    try:
        raw = src.read_bytes()
    except OSError as exc:
        raise SystemExit(f"读不了备份文件 {src}: {exc}")
    encrypted = mod_vault.is_encrypted_blob(raw)
    tar_bytes = raw
    if encrypted:
        try:
            tar_bytes = mod_vault.decrypt_blob(
                raw, passphrase=passphrase, passphrase_file=passphrase_file,
                prompt=os.isatty(0))
        except mod_vault.VaultError as exc:
            raise SystemExit(str(exc))
    allowed = {mod_state.STORE_PATH.name, mod_state.LOGIN_FLOWS_PATH.name, mod_state.QUOTA_HISTORY_PATH.name}
    try:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:*") as tar:
            members = tar.getmembers()
            bad = [m.name for m in members if m.name not in allowed or not m.isfile()]
            if bad:
                raise SystemExit("备份内容异常（只接受 agykeep 数据文件）: " + ", ".join(bad[:5]))
            payloads = {}
            for member in members:
                fh = tar.extractfile(member)
                payloads[member.name] = fh.read() if fh else b""
    except tarfile.TarError as exc:
        raise SystemExit(f"备份文件不是有效的 tar 归档: {exc}")
    if mod_state.STORE_PATH.name not in payloads:
        raise SystemExit("备份里没有 accounts.json，拒绝恢复")
    try:
        restored_store = json.loads(payloads[mod_state.STORE_PATH.name].decode("utf-8"))
        if not isinstance(restored_store, dict):
            raise ValueError("顶层不是对象")
        payloads[mod_state.STORE_PATH.name] = mod_util.json_dumps(
            _normalize_store(restored_store))
    except Exception as exc:
        raise SystemExit(f"备份里的 accounts.json 无法解析: {exc}")
    if not force:
        raise SystemExit("恢复会覆盖当前账号库；确认请加 --force（会先自动备份当前数据）")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safety = backup_config(str(mod_state.BACKUP_DIR / f"pre-restore-{stamp}.tar.gz"))
    for name, data in payloads.items():
        mod_util.atomic_write(mod_state.CONFIG_DIR / name, data, 0o600)
    mod_state._STORE_CACHE = None
    mod_state._STORE_MTIME_NS = -1
    return {"ok": True, "restored": sorted(payloads), "safety_backup": str(safety),
            "encrypted": encrypted}



def account_claims(cred: dict) -> dict:
    claims = {}
    id_token = cred.get("id_token")
    if isinstance(id_token, str) and id_token:
        claims.update(mod_util.decode_jwt(id_token))
    if not claims.get("email"):
        email = cred.get("id_token_email") or (
            cred.get("token", {}).get("id_token_email")
            if isinstance(cred.get("token"), dict) else ""
        )
        if email:
            claims.setdefault("email", email)
    return claims



def account_email(acct: dict) -> str:
    if acct.get("email"):
        return acct["email"]
    claims = account_claims(acct.get("credential") or {})
    return claims.get("email") or ""



def account_label(acct: dict) -> str:
    base = account_email(acct) or acct.get("name") or acct.get("id", "")[:10]
    project = account_project(acct)
    if project and project.lower() not in base.lower():
        return f"{base} · GCP {project}"
    return base



def account_expiry(acct: dict) -> float | None:
    tok = (acct.get("credential") or {}).get("token") or {}
    return mod_util.parse_ts(tok.get("expiry")) or mod_util.parse_ts(tok.get("expiry_time"))



def credential_project(cred: dict | None) -> str:
    """凭据顶层的 GCP 项目 ID。

    只认顶层 project_id（与 agy / agysw 凭据结构一致）；token.project_id 是
    Antigravity-Manager 等工具给 consumer token 附带的配额项目，不代表 GCP 模式。
    """
    if not isinstance(cred, dict):
        return ""
    return str(cred.get("project_id") or cred.get("projectId") or "").strip()



def credential_auth_method(cred: dict | None) -> str:
    """凭据声明的认证方式；与 agy/agysw 一致，缺省是 consumer，不凭 project_id 猜 GCP。"""
    cred = cred if isinstance(cred, dict) else {}
    return str(cred.get("auth_method") or "").strip().lower() or "consumer"



def credential_region(cred: dict | None) -> str:
    cred = cred if isinstance(cred, dict) else {}
    return str(cred.get("region") or "").strip().lower()



def credential_is_gcp(cred: dict | None) -> bool:
    return credential_auth_method(cred) == "gcp"



def credential_identity_project(cred: dict | None) -> str:
    """用于账号身份去重的 GCP 项目；consumer 账号恒为空（忽略残留 project 元数据）。"""
    return credential_project(cred) if credential_is_gcp(cred) else ""


AICODE_SCOPE = "https://www.googleapis.com/auth/aicode"


def credential_scopes(cred: dict | None) -> str:
    """凭据里记录的 OAuth 授权 scope（可能来自 cc-switch / AM 导入；官方 agy 不写）。"""
    cred = cred if isinstance(cred, dict) else {}
    tok = cred.get("token") if isinstance(cred.get("token"), dict) else {}
    for obj in (cred, tok):
        for key in ("granted_scopes", "scopes", "scope"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, list):
                items = [str(x).strip() for x in val if isinstance(x, str) and x.strip()]
                if items:
                    return " ".join(items)
    return ""


def credential_scope_state(cred: dict | None) -> bool | None:
    """是否记录了 aicode scope：True / False / None（未记录，无法离线判断）。"""
    raw = credential_scopes(cred)
    if not raw:
        return None
    for item in raw.split():
        token = item.strip().rstrip("/").lower()
        if token == AICODE_SCOPE.lower() or token.endswith("/aicode"):
            return True
    return False



def account_project(acct: dict | None) -> str:
    """账号库条目对应的 GCP 项目：只看凭据或显式 auth_method=gcp。

    历史账号库里 ``project_id`` 也用于展示 Antigravity 配额里的项目（consumer
    账号同样可能有该字段），因此不能仅凭顶层 project_id 判定 GCP 身份。
    """
    acct = acct if isinstance(acct, dict) else {}
    cred = acct.get("credential") or {}
    meta_is_gcp = str(acct.get("auth_method") or "").strip().lower() == "gcp"
    if credential_is_gcp(cred):
        return credential_project(cred) or (str(acct.get("project_id") or "").strip() if meta_is_gcp else "")
    if str(cred.get("auth_method") or "").strip().lower() == "consumer":
        # 显式 consumer 凭据：忽略历史残留的 project_id/auth_method 元数据
        return ""
    if meta_is_gcp:
        return str(acct.get("project_id") or "").strip()
    return ""



def merge_credential(acct: dict, cred: dict) -> None:
    acct["credential"] = cred
    claims = account_claims(cred)
    if claims.get("email"):
        acct["email"] = claims["email"]
    if claims.get("sub"):
        acct["sub"] = claims["sub"]
    if claims.get("name"):
        acct.setdefault("name", claims["name"])
    if claims.get("picture"):
        acct.setdefault("picture", claims["picture"])
    project = credential_project(cred)
    if credential_is_gcp(cred):
        acct["auth_method"] = "gcp"
        if project:
            acct["project_id"] = project
        else:
            acct.pop("project_id", None)
        acct["region"] = credential_region(cred) or "global"
    elif str(cred.get("auth_method") or "").strip().lower() == "consumer":
        # 只有显式 consumer 凭据才清理旧的 GCP 状态；无 auth_method 的旧凭据/导入
        # 数据保留历史 project_id 元数据（只用于展示，不当作 GCP 身份）。
        if str(acct.get("auth_method") or "").lower() == "gcp":
            acct.pop("project_id", None)
        acct.pop("auth_method", None)
        acct.pop("region", None)
    if not acct.get("authenticated_at"):
        acct["authenticated_at"] = int(mod_util.now())



def find_account(store: dict, cred: dict) -> tuple[str | None, dict | None]:
    """按 sub 优先、其次邮箱找到账号；GCP 项目账号与同邮箱 consumer 账号互不覆盖。"""
    claims = account_claims(cred)
    sub = claims.get("sub")
    email = (claims.get("email") or "").lower()
    project = credential_identity_project(cred)
    if sub:
        for aid, acct in store["accounts"].items():
            if acct.get("sub") == sub and account_project(acct) == project:
                return aid, acct
    if email:
        for aid, acct in store["accounts"].items():
            if (account_email(acct) or "").lower() == email and account_project(acct) == project:
                return aid, acct
    return None, None



def dedupe_store(store: dict) -> list[tuple[str, str]]:
    """同一个 Google 账号（sub 或邮箱 + GCP 项目）只留一条，保留令牌最新、信息最全的那条。"""
    groups: dict[str, list[str]] = {}
    for aid, acct in list(store["accounts"].items()):
        key = (account_email(acct) or acct.get("sub") or "").strip().lower() or aid
        project = account_project(acct)
        if project:
            key += "|gcp:" + project.lower()
        groups.setdefault(key, []).append(aid)

    def score(aid: str):
        acct = store["accounts"][aid]
        return (
            bool(acct.get("sub")),
            account_expiry(acct) or 0.0,
            bool((acct.get("credential") or {}).get("token", {}).get("refresh_token")),
            acct.get("authenticated_at") or 0,
        )

    merged: list[tuple[str, str]] = []
    for ids in groups.values():
        if len(ids) < 2:
            continue
        ranked = sorted(ids, key=score, reverse=True)
        keep_id = ranked[0]
        keep = store["accounts"][keep_id]
        for other_id in ranked[1:]:
            other = store["accounts"].pop(other_id)
            for field in ("sub", "email", "name", "picture"):
                if not keep.get(field) and other.get(field):
                    keep[field] = other[field]
            keep["tags"] = mod_quota_stats._clean_tags(list(keep.get("tags") or []) + list(other.get("tags") or []))
            if not keep.get("group") and other.get("group"):
                keep["group"] = mod_quota_stats._clean_group(other.get("group"))
            keep["sort_order"] = min(mod_quota_stats._clean_sort_order(keep.get("sort_order")),
                                     mod_quota_stats._clean_sort_order(other.get("sort_order")))
            if store.get("active") == other_id:
                store["active"] = keep_id
            merged.append((keep_id, other_id))
    return merged



def _same_live_state(acct: dict, cred: dict) -> bool:
    """live 文件与账号库里的凭据是否是同一份状态（用于避免轮询触发无意义写盘）。"""
    old = acct.get("credential") or {}
    if bool(old.get("unified")) != bool(cred.get("unified")):
        return False
    if (old.get("auth_method") or "") != (cred.get("auth_method") or ""):
        return False
    if account_project(acct) != credential_identity_project(cred):
        return False
    if credential_region(old) != credential_region(cred):
        return False
    old_tok = old.get("token") or {}
    new_tok = cred.get("token") or {}
    for key in ("access_token", "refresh_token", "expiry", "expiry_time", "token_type"):
        if old_tok.get(key) != new_tok.get(key):
            return False
    claims = account_claims(cred)
    old_email = (account_email(acct) or "").lower()
    new_email = (claims.get("email") or "").lower()
    if new_email and old_email != new_email:
        return False
    new_sub = claims.get("sub")
    if new_sub and acct.get("sub") not in (None, "", new_sub):
        return False
    return True



def upsert_live(store: dict, cred: dict, touch_active: bool = True) -> str:
    """把一份凭据收进账号库，返回账号 id。

    live 文件通常每次 agy 启动/刷新都会重写；如果 token 和当前 active 都没变，
    这里不改任何字段，避免 4 秒一次的 /api/state 轮询把 accounts.json 写放大。
    """
    claims = account_claims(cred)
    sub, email = claims.get("sub"), (claims.get("email") or "").lower()
    _sanitize_account_ids(store)
    aid, acct = find_account(store, cred)
    if (acct is not None and _same_live_state(acct, cred)
            and (not touch_active or store.get("active") == aid)
            and not acct.get("requires_reauth")):
        return aid
    created = acct is None
    if acct is None:
        project = credential_identity_project(cred)
        if sub:
            aid = sub
        elif email:
            aid = "email:" + email
        else:
            aid = "cred:" + mod_util.short_id(json.dumps(cred.get("token", {}), sort_keys=True))
        if project:
            aid = aid + ":gcp:" + project
        if not _valid_account_id(aid):
            aid = _fallback_account_id(aid, {"credential": cred})
        aid = _unique_account_id(set(store["accounts"]), aid)
        acct = {"id": aid, "created_at": int(mod_util.now()),
                "sort_order": max((mod_quota_stats._clean_sort_order(a.get("sort_order"))
                                   for a in store["accounts"].values()), default=-1) + 1}
        store["accounts"][aid] = acct
    merge_credential(acct, cred)
    acct.setdefault("created_at", int(mod_util.now()))
    acct["last_synced_at"] = int(mod_util.now())
    acct["requires_reauth"] = False
    if created and not acct.get("sub"):
        enrich_identity(acct)
    if touch_active:
        store["active"] = aid
    return aid



def export_store_payload(store: dict, include_creds: bool = True) -> dict:
    accounts = []
    for aid, acct in (store.get("accounts") or {}).items():
        row = {"id": aid}
        for key in mod_state.ACCOUNT_EXPORT_FIELDS:
            if key in acct:
                row[key] = acct[key]
        if not row.get("email"):
            row["email"] = account_email(acct)
        if include_creds:
            row["credential"] = acct.get("credential") or {}
        accounts.append(row)
    return {
        "ok": True,
        "format": "agykeep",
        "version": 1,
        "exported_at": mod_util.now(),
        "creds": include_creds,
        "active": store.get("active"),
        "settings": store.get("settings") or {},
        "last_switch": store.get("last_switch") or None,
        "account_order": [aid for _, (aid, _) in sorted(
            enumerate((store.get("accounts") or {}).items()),
            key=lambda pair: (mod_quota_stats._clean_sort_order(pair[1][1].get("sort_order")), pair[0]))],
        "accounts": accounts,
    }



def parse_store_payload(raw: str) -> dict:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 解析失败: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("format") not in ("agykeep", "agy-baton", "agy-switch"):
        raise ValueError("不是 agykeep（或旧版 agy-baton/agy-switch）全状态导出文件")
    if payload.get("version") != 1:
        raise ValueError("不支持的全状态导出版本")
    if not isinstance(payload.get("accounts"), list):
        raise ValueError("导出文件缺少 accounts 数组")
    if not isinstance(payload.get("settings", {}), dict):
        raise ValueError("导出文件 settings 格式错误")
    order = payload.get("account_order", [])
    if not isinstance(order, list) or any(not isinstance(x, str) for x in order):
        raise ValueError("导出文件 account_order 必须是字符串数组")
    active = payload.get("active")
    if active is not None and not isinstance(active, str):
        raise ValueError("导出文件 active 必须是字符串或 null")
    return payload



# 账号 id 会进入 HTML 属性、API 参数和导出文件；导入时先拒绝明显会破坏
# 内联事件/HTML 的字符。前端仍统一用 jsArg() 编码，这里是第一道防线。
_AID_BAD_RE = re.compile(r"[\x00-\x1f\x7f'\"\\<>`\u2028\u2029]")


def _valid_account_id(aid: str) -> bool:
    return bool(aid) and len(aid) <= 320 and not _AID_BAD_RE.search(aid)


def _fallback_account_id(aid, acct=None) -> str:
    """为不安全的旧 id 生成稳定、可显示的替代 id（不丢账号）。"""
    seed = str(aid or "")
    cred = acct.get("credential") if isinstance(acct, dict) else None
    try:
        seed += "\n" + json.dumps(cred, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        pass
    return "acct:" + mod_util.short_id(seed)


def _unique_account_id(taken: set, preferred: str, limit: int = 320) -> str:
    candidate = preferred
    n = 2
    while candidate in taken or not _valid_account_id(candidate):
        suffix = f"-{n}"
        candidate = preferred[:max(1, limit - len(suffix))] + suffix
        n += 1
        if n > 10000:                 # 极端冲突：退回稳定哈希，保证不产生非法/超长 id
            return _fallback_account_id(preferred)
    return candidate


def _sanitize_account_ids(store: dict) -> dict:
    """把账号库里的不安全 id 收敛成安全 id；返回旧 id -> 新 id 映射。

    账号 id 会进入 HTML 属性、API 参数和导出文件。历史库/第三方导入可能带入
    引号、反斜杠、尖括号或控制字符；这里统一做一次性迁移，并同步 active、
    switch_log、last_switch。保存入口也会调用，避免未来新增写入路径绕过。
    """
    accounts = store.get("accounts") if isinstance(store, dict) else None
    if not isinstance(accounts, dict):
        return {}
    fixed = {}
    mapping = {}
    reserved = {aid for aid in accounts
                if isinstance(aid, str) and _valid_account_id(aid)}
    for aid, acct in accounts.items():
        if not isinstance(acct, dict):
            fixed[aid] = acct
            continue
        if isinstance(aid, str) and _valid_account_id(aid):
            # 键本身合法时保持键不变（兼容既有测试/外部引用）；字段只收敛到键。
            new_id = aid
            if not isinstance(acct.get("id"), str) or not _valid_account_id(acct.get("id")):
                acct["id"] = aid
        else:
            preferred = acct.get("id")
            if not isinstance(preferred, str) or not _valid_account_id(preferred):
                preferred = _fallback_account_id(aid, acct)
            new_id = _unique_account_id(reserved | set(fixed), preferred)
            mapping[aid] = new_id
            acct["id"] = new_id
        fixed[new_id] = acct
    def clean_ref(value) -> str:
        # 历史日志里可能残留没有对应账号的不安全 id；统一清空，避免继续进入前端/导出。
        if isinstance(value, str) and _valid_account_id(value):
            return value
        return mapping.get(value, "") if isinstance(value, str) else ""

    if mapping:
        store["accounts"] = fixed
    active = store.get("active")
    if active is not None:
        if not isinstance(active, str) or not _valid_account_id(active):
            store["active"] = mapping.get(active) if isinstance(active, str) else None
    last = store.get("last_switch")
    if isinstance(last, dict):
        for key in ("id", "prev_id"):
            if key in last:
                last[key] = clean_ref(last.get(key))
    for entry in store.get("switch_log") or []:
        if not isinstance(entry, dict):
            continue
        for key in ("id", "prev_id"):
            if key in entry:
                entry[key] = clean_ref(entry.get(key))
    if mapping:
        mod_conversations._note_error(
            "store_id_sanitize", ValueError("规范化 %d 个不安全账号 id" % len(mapping)))
    return mapping


def _valid_credential(cred) -> bool:
    if not isinstance(cred, dict) or not isinstance(cred.get("token"), dict):
        return False
    tok = cred["token"]
    return bool(tok.get("refresh_token") or tok.get("access_token"))



def _import_identity(item: dict) -> dict:
    cred = item.get("credential")
    has_cred = _valid_credential(cred)
    claims = account_claims(cred) if has_cred else {}
    cred_sub = claims.get("sub") if isinstance(claims.get("sub"), str) else ""
    cred_email = str(claims.get("email") or "").strip().lower()
    file_sub = item.get("sub") if isinstance(item.get("sub"), str) else ""
    file_email = str(item.get("email") or "").strip().lower()
    if cred_sub and file_sub and cred_sub != file_sub:
        raise ValueError("账号 sub 与凭据身份不一致")
    if cred_email and file_email and cred_email != file_email:
        raise ValueError("账号邮箱与凭据身份不一致")
    cred_project = credential_identity_project(cred) if has_cred else ""
    file_is_gcp = str(item.get("auth_method") or "").strip().lower() == "gcp"
    file_project = str(item.get("project_id") or "").strip() if file_is_gcp else ""
    if cred_project and file_project and cred_project != file_project:
        raise ValueError("账号 project_id 与凭据身份不一致")
    project = cred_project or file_project
    raw_aid = item.get("id")
    if raw_aid is not None and not isinstance(raw_aid, str):
        raise ValueError("账号 id 必须是字符串")
    sub = cred_sub or file_sub
    email = cred_email or file_email
    explicit_aid = str(raw_aid or "").strip()
    aid = explicit_aid or sub or ("email:" + email if email else "")
    if not explicit_aid and aid and project and ":gcp:" not in aid:
        aid = aid + ":gcp:" + project
    if aid and not _valid_account_id(aid):
        raise ValueError("账号 id 含有不安全字符（引号、反斜杠、尖括号或控制字符）")
    return {"cred": cred, "has_cred": has_cred, "cred_sub": cred_sub,
            "cred_email": cred_email, "sub": sub, "email": email,
            "project": project, "aid": aid,
            "label": file_email or str(raw_aid or "") or "未知账号"}



def _find_account_identity(accounts: dict, sub: str, email: str, project: str = ""):
    want_project = str(project or "").strip()
    for aid, acct in accounts.items():
        if sub and acct.get("sub") == sub and account_project(acct) == want_project:
            return aid, acct
    if email:
        for aid, acct in accounts.items():
            if ((account_email(acct) or "").strip().lower() == email
                    and account_project(acct) == want_project):
                return aid, acct
    return None, None



def _import_account_match(store: dict, ident: dict):
    accounts = store.get("accounts") or {}
    project = ident.get("project") or ""
    aid, acct = _find_account_identity(accounts, ident["cred_sub"], ident["cred_email"], project)
    if acct is not None:
        if ident["aid"] and ident["aid"] != aid and ident["aid"] in accounts:
            raise ValueError("账号 ID 与凭据身份冲突")
        return aid, acct
    if ident["has_cred"] and (ident["cred_sub"] or ident["cred_email"]):
        if ident["aid"] and ident["aid"] in accounts:
            raise ValueError("账号 ID 已被其他凭据身份使用")
        return None, None
    aid, acct = _find_account_identity(accounts, ident["sub"], ident["email"], project)
    if acct is not None:
        return aid, acct
    if ident["aid"] in accounts:
        return ident["aid"], accounts[ident["aid"]]
    return None, None



def import_store_payload(store: dict, payload: dict, *, mode: str = "merge",
                         overwrite: bool = False) -> dict:
    if mode not in ("merge", "replace"):
        raise ValueError("导入模式必须是 merge 或 replace")
    if not isinstance(overwrite, bool):
        raise ValueError("overwrite 必须是布尔值")
    items = payload.get("accounts") or []
    if mode == "replace" and not payload.get("creds"):
        raise ValueError("完整覆盖需要包含登录凭据；不含凭据的文件只能合并导入")
    if mode == "replace" and not items:
        raise ValueError("完整覆盖文件没有账号，已拒绝清空账号库")

    idents = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("导入文件包含无效账号记录")
        ident = _import_identity(item)
        if mode == "replace" and not ident["has_cred"]:
            raise ValueError("完整覆盖文件包含缺少凭据的账号，已拒绝部分覆盖")
        if mode == "replace" and not ident["aid"]:
            raise ValueError("完整覆盖文件包含无法识别身份的账号，已拒绝部分覆盖")
        if ident["aid"]:
            key = ("sub:" + ident["sub"] if ident["sub"] else
                   "email:" + ident["email"] if ident["email"] else "id:" + ident["aid"])
            if ident.get("project"):
                key += "|gcp:" + str(ident["project"]).lower()
            if key in seen:
                raise ValueError("导入文件包含重复账号身份")
            seen.add(key)
        idents.append(ident)
    if mode == "replace" and len(seen) != len(items):
        raise ValueError("完整覆盖文件账号身份不完整，已拒绝部分覆盖")

    result = {"added": [], "updated": [], "skipped": [], "missing_creds": [],
              "total": len(items), "mode": mode}
    target = empty_store() if mode == "replace" else store
    for item, ident in zip(items, idents):
        aid, acct = _import_account_match(target, ident)
        if acct is None and not ident["has_cred"]:
            result["missing_creds"].append(ident["label"])
            continue
        if acct is not None and not overwrite and mode == "merge":
            result["skipped"].append(ident["label"])
            continue
        if acct is None:
            acct = {"id": ident["aid"], "created_at": int(item.get("created_at") or mod_util.now())}
            target["accounts"][ident["aid"]] = acct
            merge_credential(acct, ident["cred"])
            result["added"].append(ident["label"])
        else:
            if ident["has_cred"] and (overwrite or mode == "replace"):
                merge_credential(acct, ident["cred"])
            result["updated"].append(ident["label"])
        for key in mod_state.ACCOUNT_EXPORT_FIELDS:
            if key not in item or key in ("email", "sub"):
                continue
            if key == "tags":
                acct[key] = mod_quota_stats._clean_tags(item[key])
            elif key == "group":
                acct[key] = mod_quota_stats._clean_group(item[key])
            elif key == "sort_order":
                acct[key] = mod_quota_stats._clean_sort_order(item[key])
            else:
                acct[key] = item[key]
        if ident["email"]:
            acct["email"] = ident["email"]
        if ident["sub"]:
            acct["sub"] = ident["sub"]
        if ident["has_cred"]:
            # 凭据是身份事实来源：重新合并一次，避免导出文件里不一致的顶层字段
            # （auth_method / project_id / region）覆盖凭据声明。
            merge_credential(acct, ident["cred"])
    if mode == "replace":
        if len(target["accounts"]) != len(items):
            raise ValueError("完整覆盖文件账号身份不完整，已拒绝部分覆盖")
        order = payload.get("account_order") or []
        ordered = {aid: target["accounts"][aid] for aid in order if aid in target["accounts"]}
        for aid, acct in target["accounts"].items():
            if aid not in ordered:
                ordered[aid] = acct
        target["accounts"] = ordered
        target["settings"] = dict(payload.get("settings") or {})
        active = payload.get("active")
        target["active"] = active if active in target["accounts"] else None
        if isinstance(payload.get("last_switch"), dict):
            target["last_switch"] = payload["last_switch"]
        store.clear()
        store.update(target)
    result["active"] = store.get("active")
    result["settings_restored"] = mode == "replace"
    return result



def fetch_userinfo(cred: dict, timeout: int = 0) -> dict:
    """兼容旧调用：不再请求 Google userinfo。

    账号身份只从 agy 写下的凭据（id_token / id_token_email）离线解析；
    需要头像/姓名时由用户自己维护，agykeep 不再代账号发 userinfo 请求。
    """
    return {}


def enrich_identity(acct: dict) -> None:
    """离线补全身份：只读凭据里已有的 id_token / 邮箱，不访问网络。"""
    claims = account_claims(acct.get("credential") or {})
    if claims.get("email") and not acct.get("email"):
        acct["email"] = claims["email"]
    if claims.get("sub") and not acct.get("sub"):
        acct["sub"] = claims["sub"]
    if claims.get("name") and not acct.get("name"):
        acct["name"] = claims["name"]
    if claims.get("picture") and not acct.get("picture"):
        acct["picture"] = claims["picture"]
    if not acct.get("email"):
        acct["email"] = acct.get("id_token_email") or ""



def is_unified_credential(cred: dict | None) -> bool:
    """是否为 agy 1.6.1+ 的 unified 凭据（需要 -unified 文件 + -unified-session 标记）。"""
    return isinstance(cred, dict) and bool(cred.get("unified"))



def _is_managed_token_path(path: Path) -> bool:
    return path.name in (mod_state.LEGACY_TOKEN_NAME, mod_state.UNIFIED_TOKEN_NAME)



def _read_token_file(path: Path) -> dict | None:
    try:
        if path.exists():
            data = json.loads(path.read_text("utf-8"))
            if (isinstance(data, dict) and isinstance(data.get("token"), dict)
                    and (data["token"].get("refresh_token") or data["token"].get("access_token"))):
                return data
    except (OSError, ValueError):
        pass
    return None



def token_dir_candidates(cli_dir: Path) -> list[Path]:
    """按 agy 1.6.1 真实加载优先级返回凭据候选路径。

    仅当 antigravity-oauth-token-unified 与 -unified-session 同时存在时，
    agy 才会加载 unified 文件；否则会忽略 -unified 并回退 legacy 文件。
    """
    unified = cli_dir / mod_state.UNIFIED_TOKEN_NAME
    session = cli_dir / mod_state.UNIFIED_SESSION_NAME
    legacy = cli_dir / mod_state.LEGACY_TOKEN_NAME
    if unified.exists() and session.exists():
        return [unified, legacy]
    return [legacy, unified]



def read_token_from_dir(cli_dir: Path) -> tuple[dict | None, Path | None]:
    for cand in token_dir_candidates(cli_dir):
        data = _read_token_file(cand)
        if data is not None:
            return data, cand
    return None, None



def _unlink_quiet(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass



def write_token_to_dir(cli_dir: Path, cred: dict) -> list[Path]:
    """把凭据写入指定 antigravity-cli 目录，并清理冲突格式的残留文件。"""
    cli_dir.mkdir(parents=True, exist_ok=True)
    unified = cli_dir / mod_state.UNIFIED_TOKEN_NAME
    session = cli_dir / mod_state.UNIFIED_SESSION_NAME
    legacy = cli_dir / mod_state.LEGACY_TOKEN_NAME
    payload = mod_util.json_dumps(cred)
    if is_unified_credential(cred):
        mod_util.atomic_write(unified, payload, 0o600)
        if not session.exists():
            mod_util.atomic_write(session, b"", 0o600)
        else:
            try:
                os.chmod(session, 0o600)
            except OSError:
                pass
        _unlink_quiet(legacy)
        return [unified, session]
    mod_util.atomic_write(legacy, payload, 0o600)
    _unlink_quiet(unified)
    _unlink_quiet(session)
    return [legacy]



def active_live_token_path() -> Path:
    """返回当前生效的 live 凭据文件路径（兼容单文件覆盖测试）。"""
    if not _is_managed_token_path(mod_state.LIVE_TOKEN):
        return mod_state.LIVE_TOKEN
    for cand in token_dir_candidates(mod_state.LIVE_TOKEN.parent):
        if cand.exists():
            return cand
    return mod_state.LIVE_TOKEN



def read_live_credential(attempts: int = 4) -> dict | None:
    """读 agy 当前凭据。

    agy 在刷新 token 时会重写这个文件，中间存在极短的空窗期（文件被 unlink 后重建）。
    实测撞上过一次：状态显示「未登录」但文件 1 秒后就在。因此这里做短重试，
    避免把瞬时状态误判成未登录。
    """
    managed = _is_managed_token_path(mod_state.LIVE_TOKEN)
    for i in range(attempts):
        if managed:
            data, _path = read_token_from_dir(mod_state.LIVE_TOKEN.parent)
        else:
            data = _read_token_file(mod_state.LIVE_TOKEN)
        if data is not None:
            return data
        if i + 1 < attempts:
            time.sleep(0.08 * (i + 1))
    return None



def backup_live() -> None:
    src = active_live_token_path()
    if not src.exists():
        return
    mod_state.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        target = mod_state.BACKUP_DIR / f"antigravity-oauth-token.{stamp}"
        shutil.copy2(src, target)
        os.chmod(target, 0o600)
    except OSError:
        pass
    backups = sorted(mod_state.BACKUP_DIR.glob("antigravity-oauth-token.*"))
    for old in backups[:-20]:
        try:
            old.unlink()
        except OSError:
            pass



def write_live_credential(cred: dict) -> list[Path]:
    backup_live()
    if _is_managed_token_path(mod_state.LIVE_TOKEN):
        return write_token_to_dir(mod_state.LIVE_TOKEN.parent, cred)
    mod_util.atomic_write(mod_state.LIVE_TOKEN, mod_util.json_dumps(cred), 0o600)
    return [mod_state.LIVE_TOKEN]
