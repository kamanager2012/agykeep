"""HTTP 服务器、路由与安全校验。"""
from __future__ import annotations

import copy
import http.server
import json
import secrets
import sys
import time
import urllib.parse
from pathlib import Path

from . import accounts as mod_accounts
from . import calls as mod_calls
from . import cli as mod_cli
from . import conversations as mod_conversations
from . import credentials as mod_credentials
from . import extensions as mod_extensions
from . import import_am as mod_import_am
from . import net as mod_net
from . import netcheck as mod_netcheck
from . import notify as mod_notify
from . import oauth as mod_oauth
from . import preflight as mod_preflight
from . import pricing as mod_pricing
from . import profiles as mod_profiles
from . import quota as mod_quota
from . import quota_stats as mod_quota_stats
from . import request_log as mod_request_log
from . import settings as mod_settings
from . import state as mod_state
from . import switch as mod_switch
from . import targets as mod_targets
from . import update as mod_update
from . import usage_export as mod_usage_export
from . import usage_heatmap as mod_usage_heatmap
from . import usage_hours as mod_usage_hours
from . import util as mod_util
from . import vault as mod_vault
from . import web as mod_web



class LocalHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


BACKUP_KEEP = 10


def _gcp_entry(email: str, project: str) -> dict:
    return {"email": str(email or "").strip().lower(), "project": str(project or "").strip()}


def _dedupe_gcp(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        if not isinstance(row, dict) or not row.get("project"):
            continue
        email = str(row.get("email") or "").strip().lower()
        project = str(row.get("project") or "").strip()
        key = (email, project.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(_gcp_entry(email, project))
    return out


def _gcp_entries_from_store(store: dict, emails: list[str]) -> list[dict]:
    want = {str(e).strip().lower() for e in emails if isinstance(e, str) and "@" in str(e)}
    rows: list[dict] = []
    if not want:
        return rows
    for acct in (store or {}).get("accounts", {}).values():
        email = (mod_accounts.account_email(acct) or "").strip().lower()
        project = mod_accounts.account_project(acct)
        if email in want and project:
            rows.append(_gcp_entry(email, project))
    return _dedupe_gcp(rows)


def _preview_target_names(qs: dict, settings: dict) -> list[str]:
    """显式 target 覆盖设置里的 desktop_sync/full_sync；否则跟随设置。"""
    raw = str(qs.get("target") or "").strip()
    if raw:
        return mod_targets.normalize_sync_targets(raw, full_sync=False)
    targets_arg = ["desktop"] if settings.get("desktop_sync") else None
    return mod_targets.normalize_sync_targets(
        targets_arg, full_sync=bool(settings.get("full_sync")))


def _backup_name_valid(name) -> bool:
    if not isinstance(name, str) or not name or len(name) > 240:
        return False
    if name.startswith(".") or "/" in name or "\\" in name:
        return False
    if any(ord(ch) < 32 for ch in name):
        return False
    try:
        if Path(name).name != name:
            return False
    except ValueError:
        return False
    return name.endswith(".tar.gz") or name.endswith(".tar.gz.enc")


class UIHandler(http.server.BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    server_version = "agykeep/" + mod_state.VERSION
    flows = mod_state.LOGIN_FLOWS
    flows_lock = mod_state.LOGIN_LOCK

    def version_string(self) -> str:
        return "agykeep"

    def log_message(self, fmt, *args):  # 静音；_send 只记失败/变更请求
        pass

    def _guard(self, *, api: bool) -> bool:
        """本地 API 防护：Host 白名单（防 DNS rebinding）+ CSRF 头校验 + 会话令牌。"""
        if not mod_conversations.host_allowed(self.headers.get("Host") or ""):
            self._json({"error": "禁止访问：Host 不受信任"}, 403)
            return False
        if not mod_conversations.fetch_site_allowed(self.headers.get("Sec-Fetch-Site") or "", api=api):
            self._json({"error": "禁止跨站访问"}, 403)
            return False
        origin = self.headers.get("Origin") or ""
        if origin and not mod_conversations.origin_allowed(origin):
            self._json({"error": "禁止跨站访问"}, 403)
            return False
        if api:
            token = (self.headers.get(mod_state.TOKEN_HEADER) or "").strip()
            if not token:
                for header in mod_state.LEGACY_TOKEN_HEADERS:
                    token = (self.headers.get(header) or "").strip()
                    if token:
                        break
            expect = getattr(self.server, "agy_token", "") or ""
            if not token:
                self._json({"error": "未授权：缺少访问令牌（请在 UI 页面内操作）"}, 401)
                return False
            if not (expect and secrets.compare_digest(token, expect)):
                # 服务重启会换发令牌，旧页面拿的是上一进程的令牌
                self._json({"error": "未授权：令牌已失效（服务重启过），刷新页面即可"}, 401)
                return False
        return True

    def _send(self, status: int, body: bytes, ctype: str, extra_headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, val in (extra_headers or {}).items():
            self.send_header(key, val)
        for key, val in mod_conversations.security_headers().items():
            self.send_header(key, val)
        self.end_headers()
        cost_ms = (time.perf_counter() - getattr(self, "_t0", time.perf_counter())) * 1000
        log_all = mod_state.env_first("AGYKEEP_HTTP_LOG", "AGY_BATON_HTTP_LOG", "AGY_SWITCH_HTTP_LOG") == "all"
        if log_all or status >= 400 or getattr(self, "command", "") == "POST" or cost_ms >= 800:
            try:
                print("agykeep http %s %s %s %.0fms" % (
                    getattr(self, "command", "-"),
                    (getattr(self, "path", "") or "").split("?", 1)[0], status, cost_ms),
                    file=sys.stderr, flush=True)
            except Exception:
                pass
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, data, status: int = 200):
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")
        try:
            mod_conversations._record_request(status, (time.perf_counter() - getattr(self, "_t0", time.perf_counter())) * 1000.0)
        except Exception:
            pass

    def _body(self) -> dict:
        raw_len = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_len)
        except (TypeError, ValueError) as exc:
            raise mod_net.BadRequest("Content-Length 不合法") from exc
        if length < 0:
            raise mod_net.BadRequest("Content-Length 不能为负数")
        if length <= 0:
            return {}
        if length > mod_state.MAX_BODY_BYTES:
            raise mod_net.BodyTooLarge("请求体 %d 字节，超过上限 %d" % (length, mod_state.MAX_BODY_BYTES))
        raw = self.rfile.read(length)
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise mod_net.BadRequest("请求体不是合法 JSON") from exc
        if not isinstance(data, dict):
            raise mod_net.BadRequest("请求体必须是 JSON 对象")
        return data

    def do_HEAD(self):
        # 无响应体，仅供健康检查/探活；不暴露任何账号或额度。
        self._t0 = time.perf_counter()
        path = urllib.parse.urlsplit(self.path)
        if not self._guard(api=path.path.startswith("/api/")):
            return
        self._send(200, b"", "text/plain; charset=utf-8")

    def do_GET(self):
        self._t0 = time.perf_counter()
        path = urllib.parse.urlsplit(self.path)
        try:
            if path.path == "/healthz":
                if not self._guard(api=False):
                    return
                self._json({"ok": True, "version": mod_state.VERSION,
                            "uptime": int(mod_util.now() - mod_state.STARTED_AT)})
                return
            if not self._guard(api=path.path.startswith("/api/")):
                return
            if path.path in ("/", "/index.html"):
                html = (mod_web.STATE_HTML.replace("__AGY_VERSION__", mod_quota.agy_version())
                                    .replace("__APP_BUILD__", mod_state.VERSION)
                                    .replace("__AGY_TOKEN_VALUE__", getattr(self.server, "agy_token", "")))
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            elif path.path == "/api/health":
                self._json(mod_conversations.health_payload())
            elif path.path == "/api/state":
                force = "force=1" in (path.query or "")
                with mod_util.file_lock():
                    before = copy.deepcopy(mod_accounts.get_store())
                    working = copy.deepcopy(before)
                    # live 凭据只读一次：捕获账号库与渲染状态共用同一份快照，
                    # 未登录（文件缺失）时避免每次 /api/state 轮询重复等待重试。
                    live_cred = mod_accounts.read_live_credential()
                    mod_credentials.capture_live(working, cred=live_cred)
                    if working != before:          # live 无变化时不再每次轮询都重写账号库
                        mod_accounts.save_store(working)
                    # state_payload 会遍历账号并触发额度/会话逻辑；锁外继续用共享 dict
                    # 会与并发写事务交错，改为锁内快照后再渲染。
                    snapshot = copy.deepcopy(working)
                payload = mod_conversations.state_payload(
                    snapshot, force_quota=force, live_cred=live_cred)
                payload["app_version"] = mod_state.VERSION
                self._json(payload)
            elif path.path == "/api/calls":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                try:
                    days = max(1, min(90, int(qs.get("days", "7"))))
                    limit = max(1, min(2000, int(qs.get("limit", "200"))))
                    offset = max(0, min(10 ** 7, int(qs.get("offset", "0"))))
                except ValueError:
                    days, limit, offset = 7, 200, 0
                self._json(mod_calls.calls_payload(days=days, limit=limit, offset=offset,
                                         account=(qs.get("account") or "").strip(),
                                         kind=(qs.get("kind") or "").strip()))
            elif path.path == "/api/requests":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                try:
                    raw_days = (qs.get("days") or "7").strip().lower()
                    days = 0 if raw_days in ("all", "0", "全部") else max(1, min(3650, int(raw_days)))
                    page = max(1, int(qs.get("page", "1")))
                    size = max(1, min(500, int(qs.get("size", "50"))))
                except ValueError:
                    days, page, size = 7, 1, 50
                try:
                    status = int(qs.get("status") or 0)
                except ValueError:
                    status = 0
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                timeline = mod_update.request_account_timeline(store)
                self._json(mod_request_log.agy_request_log(days=days, page=page, size=size,
                                           model=(qs.get("model") or "").strip(), status=status,
                                           account=(qs.get("account") or "").strip(),
                                           switch_log=timeline))
            elif path.path == "/api/usage":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                hours = 0
                start = (qs.get("start") or "").strip()
                end = (qs.get("end") or "").strip()
                if start or end:
                    d1 = mod_usage_hours.parse_date(start)
                    d2 = mod_usage_hours.parse_date(end)
                    if (not start or not end or d1 is None or d2 is None or d1 > d2):
                        self._json({"error": "start/end 需为 YYYY-MM-DD 且 start ≤ end"}, 400)
                        return
                    days = (d2 - d1).days + 1
                    if days > 3660:
                        self._json({"error": "日期区间不能超过 10 年"}, 400)
                        return
                else:
                    try:
                        raw_days = (qs.get("days") or "7").strip().lower()
                        days = 0 if raw_days in ("all", "0", "全部") else max(1, min(3650, int(raw_days)))
                        raw_hours = (qs.get("hours") or "").strip()
                        if raw_hours:
                            hours = max(1, min(24, int(raw_hours)))
                    except ValueError:
                        days, hours = 7, 0
                with mod_util.file_lock():
                    before = copy.deepcopy(mod_accounts.get_store())
                    working = copy.deepcopy(before)
                    mod_credentials.capture_live(working)
                    if working != before:
                        mod_accounts.save_store(working)
                    store = copy.deepcopy(working)
                quotas = mod_quota.cached_quotas(store)
                try:
                    payload = mod_usage_hours.usage_payload(
                        store, quotas, days=days, hours=hours, start=start, end=end)
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                    return
                self._json(payload)
            elif path.path == "/api/usage/heatmap":
                self._json(mod_usage_heatmap.heatmap_payload())
            elif path.path == "/api/usage/day":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                try:
                    self._json(mod_usage_heatmap.day_payload(qs.get("date") or ""))
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
            elif path.path == "/api/usage/export":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                fmt = (qs.get("format") or "csv").strip().lower()
                if fmt not in ("csv", "xlsx"):
                    self._json({"error": "format 只支持 csv 或 xlsx"}, 400)
                    return
                hours = 0
                start = (qs.get("start") or "").strip()
                end = (qs.get("end") or "").strip()
                if start or end:
                    d1 = mod_usage_hours.parse_date(start)
                    d2 = mod_usage_hours.parse_date(end)
                    if (not start or not end or d1 is None or d2 is None or d1 > d2):
                        self._json({"error": "start/end 需为 YYYY-MM-DD 且 start ≤ end"}, 400)
                        return
                    days = (d2 - d1).days + 1
                    if days > 3660:
                        self._json({"error": "日期区间不能超过 10 年"}, 400)
                        return
                else:
                    try:
                        raw_days = (qs.get("days") or "7").strip().lower()
                        days = 0 if raw_days in ("all", "0", "全部") else max(1, min(3650, int(raw_days)))
                        raw_hours = (qs.get("hours") or "").strip()
                        if raw_hours:
                            hours = max(1, min(24, int(raw_hours)))
                    except ValueError:
                        days, hours = 7, 0
                model = (qs.get("model") or "").strip()
                account = (qs.get("account") or "").strip()
                try:
                    status = int(qs.get("status") or 0)
                except ValueError:
                    status = 0
                if (qs.get("scope") or "").strip().lower() == "all":
                    days, hours, model, status, account = 0, 0, "", 0, ""
                    start, end = "", ""
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                timeline = mod_update.request_account_timeline(store)
                try:
                    result = mod_usage_export.build_export(
                        days=days, hours=hours, model=model, status=status,
                        account=account, switch_log=timeline,
                        lang=(qs.get("lang") or "zh").strip().lower(), fmt=fmt,
                        start=start or None, end=end or None)
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                    return
                mod_conversations.audit_log(
                    "usage_export", format=fmt, days=result["days"], hours=result["hours"],
                    range_start=result.get("start") or "", range_end=result.get("end") or "",
                    filtered=bool(model or status or account), rows=len(result["rows"]))
                self._send(
                    200, result["data"], result["content_type"],
                    extra_headers={"Content-Disposition":
                                   'attachment; filename="%s"' % result["filename"]})
            elif path.path == "/api/settings":
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                self._json({
                    "ok": True,
                    "settings": mod_notify.load_settings(store),
                    "daemon": mod_conversations.agy_daemon_status_cached(),
                    "accounts": len(store["accounts"]),
                })
            elif path.path == "/api/pricing":
                self._json(mod_pricing.pricing_payload())
            elif path.path == "/api/extensions":
                self._json(mod_extensions.extensions_payload())
            elif path.path == "/api/account/token":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                aid = qs.get("id") or ""
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                acct = store["accounts"].get(aid)
                if not acct:
                    return self._json({"error": "账号不存在"}, 404)
                cred = acct.get("credential") or {}
                tok = (cred.get("token") or {}).get("access_token") or ""
                mod_conversations.audit_log("token_view", id=aid, email=mod_accounts.account_email(acct))
                self._json({
                    "ok": True, "id": aid, "email": mod_accounts.account_email(acct),
                    "access_token": tok,
                    "expires_at": mod_accounts.account_expiry(acct),
                    "expires_text": mod_util.human_left(mod_accounts.account_expiry(acct)) if mod_accounts.account_expiry(acct) else "",
                    "token_type": (cred.get("token") or {}).get("token_type") or "",
                    "scope": cred.get("scope") or "",
                    "auth_method": cred.get("auth_method") or "",
                    "unified": mod_accounts.is_unified_credential(cred),
                    "has_refresh_token": bool((cred.get("token") or {}).get("refresh_token")),
                    "id_token_email": cred.get("id_token_email") or "",
                })
            elif path.path == "/api/agy/sessions":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                try:
                    limit = max(5, min(200, int(qs.get("limit", "60"))))
                except ValueError:
                    limit = 60
                sessions = mod_credentials.agy_running_sessions(fresh=(qs.get("force") or "") == "1")
                self._json({
                    "ok": True,
                    **sessions,
                    "conversations": mod_conversations.list_conversations(limit),
                    "agy_version": mod_quota.agy_version(),
                    "can_restart": bool(sessions.get("running_count")),
                })
            elif path.path == "/api/conversations":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                try:
                    limit = max(1, min(100, int(qs.get("limit", "20"))))
                except ValueError:
                    limit = 20
                self._json({
                    "ok": True, "db": str(mod_state.CONVERSATION_DB),
                    "exists": mod_state.CONVERSATION_DB.exists(),
                    "conversations": mod_conversations.list_conversations(limit),
                })
            elif path.path == "/api/conversation":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                cid = (qs.get("id") or "").strip()
                if not cid:
                    return self._json({"ok": False, "error": "缺少 id"}, 400)
                before = qs.get("before")
                try:
                    before_idx = int(before) if before else None
                except ValueError:
                    before_idx = None
                try:
                    limit = max(10, min(400, int(qs.get("limit", "120"))))
                except ValueError:
                    limit = 120
                data = mod_conversations.read_conversation(cid, before=before_idx, limit=limit)
                if not data.get("ok"):
                    # 与 token / add-poll 等路由保持一致：资源不存在返回 404
                    return self._json(data, 404)
                self._json(data)
            elif path.path == "/api/conversation/export":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                cid = (qs.get("id") or "").strip()
                if not cid:
                    return self._json({"ok": False, "error": "缺少 id"}, 400)
                lang = "en" if (qs.get("lang") or "").strip().lower() == "en" else "zh"
                data = mod_conversations.read_conversation_all(cid)
                if not data.get("ok"):
                    return self._json(data, 404)
                text = mod_conversations.conversation_markdown(data, lang=lang)
                mod_conversations.audit_log(
                    "conversation_export", id=cid, language=lang,
                    messages=len(data.get("messages") or []),
                    truncated=bool(data.get("has_more") or data.get("truncated")))
                filename = "agykeep-conversation-%s.md" % (cid[:8] or "export")
                self._send(200, text.encode("utf-8"), "text/markdown; charset=utf-8",
                           extra_headers={"Content-Disposition":
                                          'attachment; filename="%s"' % filename})
            elif path.path == "/api/profiles":
                self._json({"ok": True, "profiles": mod_profiles.profile_list()})
            elif path.path == "/api/agy/daemon":
                self._json({"ok": True, "daemon": mod_conversations.agy_daemon_status()})
            elif path.path == "/api/export":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                # 安全默认：API 默认只导出元数据；显式 creds=1 才导出登录凭据。
                raw_creds = str(qs.get("creds", "0")).strip().lower()
                with_creds = raw_creds in ("1", "true", "yes", "on")
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                self._json(mod_accounts.export_store_payload(store, include_creds=with_creds))
            elif path.path == "/api/update/check":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                self._json(dict(ok=True, **mod_update.check_update(force=(qs.get("force") or "") == "1")))
            elif path.path == "/api/preflight":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                settings = mod_notify.load_settings(store)
                needle = (qs.get("account") or "").strip()
                target = mod_credentials.resolve_account(store, needle) if needle else None
                restart = ((qs.get("restart") == "1") if "restart" in qs
                           else bool(settings.get("restart_after_switch")))
                keyring = (False if qs.get("no_keyring") == "1"
                           else bool(settings.get("keyring", True)))
                result = mod_preflight.run_preflight(
                    store, target, restart=restart, sync=qs.get("no_sync") != "1",
                    keyring=keyring,
                    targets=["desktop"] if settings.get("desktop_sync") else None,
                    full_sync=bool(settings.get("full_sync")))
                self._json(result)
            elif path.path == "/api/netcheck":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                try:
                    timeout = float(qs.get("timeout") or 6.0)
                except ValueError:
                    timeout = 6.0
                timeout = max(1.0, min(30.0, timeout))
                connect = (qs.get("no_connect") or "") != "1"
                self._json(mod_netcheck.run_netcheck(timeout=timeout, connect=connect))
            elif path.path == "/api/snapshots":
                self._json({"ok": True, "dir": str(mod_vault.snapshot_dir()),
                            "snapshots": mod_vault.list_snapshots()})
            elif path.path == "/api/backups":
                self._json({"ok": True, "dir": str(mod_state.BACKUP_DIR),
                            "keep": BACKUP_KEEP, "backups": mod_accounts.list_backups()})
            elif path.path == "/api/gcp/status":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                needle = (qs.get("id") or qs.get("account") or "").strip()
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                target = mod_credentials.resolve_account(store, needle) if needle else None
                self._json(mod_targets.gcp_status_payload(target))
            elif path.path == "/api/switch/preview":
                qs = dict(urllib.parse.parse_qsl(path.query or ""))
                needle = (qs.get("id") or qs.get("account") or "").strip()
                if not needle:
                    self._json({"error": "缺少账号 id"}, 400)
                    return
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                target = mod_credentials.resolve_account(store, needle)
                settings = mod_notify.load_settings(store)
                try:
                    target_names = _preview_target_names(qs, settings)
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                    return
                keyring = bool(settings.get("keyring", True))
                if "restart" in qs:
                    restart = qs.get("restart") == "1"
                else:
                    restart = bool(settings.get("restart_after_switch"))
                cred = target.get("credential") or {}
                preflight = mod_preflight.run_preflight(
                    store, target, restart=restart, sync=True, keyring=keyring,
                    targets=target_names, full_sync=False)
                self._json({
                    "ok": True,
                    "account": {
                        "id": target.get("id"),
                        "email": mod_accounts.account_email(target),
                        "label": mod_accounts.account_label(target),
                        "auth_method": mod_accounts.credential_auth_method(cred),
                        "gcp_project": mod_accounts.account_project(target),
                        "disabled": bool(target.get("disabled")),
                        "requires_reauth": bool(target.get("requires_reauth")),
                    },
                    "targets": target_names,
                    "restart": restart,
                    "desktop": mod_targets.desktop_plan(),
                    "settings": mod_targets.plan_gcp_settings(cred),
                    "snapshot": {
                        "dir": str(mod_vault.snapshot_dir()),
                        "keep": mod_vault.SNAPSHOT_KEEP,
                        "will_create": True,
                        "count": len(mod_vault.list_snapshots()),
                        "key_present": mod_vault.snapshot_key_path().is_file(),
                    },
                    "preflight": preflight,
                })
            elif path.path == "/api/import/sources":
                live_email = ""
                live_unified = False
                try:
                    cred = mod_accounts.read_live_credential()
                    if cred:
                        live_email = mod_accounts.account_claims(cred).get("email") or ""
                        live_unified = mod_accounts.is_unified_credential(cred)
                except Exception:
                    pass
                am_rows = []
                try:
                    am_rows = [{k: v for k, v in it.items() if not k.startswith("_")}
                               for it in mod_import_am.am_accounts()]
                except Exception:
                    am_rows = []
                self._json({"live_email": live_email,
                            "live_path": str(mod_accounts.active_live_token_path()),
                            "live_unified": live_unified,
                            "ccswitch": [str(mod_state.CC_STORE)] if mod_state.CC_STORE.exists() else [],
                            "am": {"dir": str(mod_state.AM_STORE), "accounts": am_rows}})
            elif path.path == "/api/add/poll":
                flow_id = dict(urllib.parse.parse_qsl(path.query)).get("flow", "")
                with self.flows_lock:
                    flow = self.flows.get(flow_id)
                if not flow:
                    return self._json({"error": "登录流程不存在或已结束"}, 404)
                status, data = flow.poll()
                if status == "ok":
                    with mod_accounts.store_txn() as store:
                        aid = mod_accounts.upsert_live(store, data, touch_active=False)
                        mod_accounts.save_store(store)
                    flow.forget()
                    acct = store["accounts"][aid]
                    return self._json({
                        "status": "ok", "email": mod_accounts.account_email(acct), "id": aid,
                        "gcp_project": mod_accounts.account_project(acct),
                        "auth_method": mod_accounts.credential_auth_method(acct.get("credential") or {}),
                    })
                if status == "error":
                    flow.forget()
                    return self._json({"status": "error", "error": data.get("error")})
                # 回调监听已不可用，或等待超过 2 分钟：提示可以粘贴回调地址手动完成
                manual = (not flow.listener_ok) or (mod_util.now() - flow.created > 120)
                return self._json({"status": "pending", "manual": manual})
            else:
                self._json({"error": "not found"}, 404)
        except SystemExit as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:
            mod_conversations._note_error("http_get", exc)
            mod_conversations.audit_log("http_error", method="GET", path=path.path,
                      error="%s: %s" % (type(exc).__name__, exc))
            self._json({"error": "内部错误（详情见服务日志）"}, 500)

    def do_POST(self):
        self._t0 = time.perf_counter()
        path = urllib.parse.urlsplit(self.path).path
        try:
            if not self._guard(api=True):
                return
            if (self.headers.get("Content-Length") or "0").strip() not in ("0", ""):
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if ctype != "application/json":
                    self._json({"error": "Content-Type 必须是 application/json"}, 415)
                    return
            if path == "/api/switch":
                payload = self._body()
                raw_targets = payload.get("targets")
                if raw_targets is not None and not isinstance(raw_targets, list):
                    self._json({"error": "targets 必须是数组"}, 400)
                    return
                target_mode = payload.get("target")
                if target_mode is not None and not isinstance(target_mode, str):
                    self._json({"error": "target 必须是字符串"}, 400)
                    return
                if raw_targets is None and isinstance(target_mode, str) and target_mode.strip():
                    raw_targets = target_mode.strip()
                    explicit_targets = True
                else:
                    explicit_targets = raw_targets is not None
                with mod_accounts.store_txn() as store:
                    settings = mod_notify.load_settings(store)
                    keyring = bool(payload["keyring"]) if "keyring" in payload else settings["keyring"]
                    full_sync = bool(payload["full_sync"]) if "full_sync" in payload else settings["full_sync"]
                    desktop_sync = (bool(payload["desktop_sync"]) if "desktop_sync" in payload
                                    else bool(settings.get("desktop_sync")))
                    restart = bool(payload["restart"]) if "restart" in payload else settings["restart_after_switch"]
                    if explicit_targets:
                        targets = raw_targets
                        # UI 直接选目标时以所选目标为准；只有显式 full_sync 才额外叠加 IDE
                        full_sync_arg = bool(payload["full_sync"]) if "full_sync" in payload else False
                    else:
                        targets = ["desktop"] if desktop_sync else None
                        full_sync_arg = full_sync
                    conv_hint = str(payload.get("conversation") or "").strip()
                    if not mod_state.CONV_ID_RE.match(conv_hint):
                        conv_hint = ""
                    # 凭据续期由官方 agy 在运行时处理；锁内只做本地凭据写入/库事务。
                    target = mod_switch.switch_to(payload.get("id", ""), store, verbose=False,
                                       do_refresh=False,
                                       keyring=keyring, full_sync=full_sync_arg, restart=restart,
                                       conversation=conv_hint, targets=targets)
                    mod_accounts.save_store(store)
                    result_extra = mod_cli.switch_result_payload(target, store)
                mod_conversations.audit_log("switch", id=target.get("id"), email=mod_accounts.account_email(target),
                          restarted=bool(target.get("_switch_restarted")))
                mod_quota.verify_switch_async(mod_accounts.account_email(target))
                rr = target.get("_switch_restarted") or {}
                try:
                    mod_import_am.notify_if_enabled(store, "已切换账号",
                                      mod_accounts.account_email(target) + "（agy 新会话生效）",
                                      tag="switch:" + mod_accounts.account_email(target), ttl=60)
                except Exception:
                    pass
                running_now = len(mod_credentials.agy_pids())
                warn_text = target.get("_switch_warning") or ""
                if running_now and not rr:
                    warn_text = (warn_text + "；" if warn_text else "") + (
                        "还有 %d 个 agy 会话在用旧账号，点右上「重启 agy 会话」后新账号才生效" % running_now)
                resume = {}
                if bool(payload.get("resume")) and not rr:
                    conv = str(payload.get("conversation") or "").strip()
                    if conv and not mod_state.CONV_ID_RE.match(conv):
                        resume = {"ok": False, "error": "conversation 需要完整 UUID",
                                  "fallback": "agy -c"}
                    else:
                        if not conv:
                            rows = mod_conversations.list_conversations(1)
                            conv = rows[0]["id"] if rows else ""
                        if conv:
                            detail = mod_conversations.read_conversation(conv, limit=1) or {}
                            resume = mod_conversations.open_terminal(conversation=conv,
                                                   cwd=(detail.get("workspace") or ""))
                            resume["conversation"] = conv
                            resume["title"] = detail.get("title") or ""
                            resume.setdefault("fallback", "agy --conversation " + conv)
                        else:
                            resume = {"ok": False, "error": "本地没有可续接的对话",
                                      "fallback": "agy -c"}
                self._json({"ok": True, "email": mod_accounts.account_email(target), "id": target["id"],
                            "verified": bool(target.get("_switch_verified")),
                            "warning": warn_text,
                            "running": running_now, "restarted": rr, "resume": resume,
                            "targets": result_extra.get("targets") or ["cli"],
                            "files": result_extra.get("files") or [],
                            "snapshot": result_extra.get("snapshot") or "",
                            "snapshot_error": result_extra.get("snapshot_error") or "",
                            "desktop": result_extra.get("desktop"),
                            "ide_files": result_extra.get("ide_files") or [],
                            "settings": result_extra.get("settings"),
                            "keyring_verified": result_extra.get("keyring_verified"),
                            "label": result_extra.get("label") or mod_accounts.account_label(target),
                            "active": result_extra.get("active")})
            elif path == "/api/backup":
                body = self._body()
                encrypt = body.get("encrypt") is True
                passphrase = body.get("passphrase")
                if encrypt:
                    if not isinstance(passphrase, str) or not passphrase:
                        self._json({"error": "加密备份需要口令"}, 400)
                        return
                    if len(passphrase) > 1024:
                        self._json({"error": "口令过长"}, 400)
                        return
                elif passphrase not in (None, ""):
                    self._json({"error": "未启用加密时不要传口令"}, 400)
                    return
                with mod_util.file_lock():
                    out = mod_accounts.backup_config(
                        encrypt=encrypt, passphrase=passphrase if encrypt else None)
                mod_conversations.audit_log("backup", encrypted=encrypt, name=out.name)
                self._json({"ok": True, "path": str(out), "name": out.name,
                            "encrypted": encrypt,
                            "size": out.stat().st_size if out.exists() else 0})
            elif path == "/api/backups/restore":
                body = self._body()
                name = body.get("name")
                if not _backup_name_valid(name):
                    self._json({"error": "备份文件名不合法"}, 400)
                    return
                base = mod_state.BACKUP_DIR.resolve()
                raw_path = base / name
                # 必须先是目录内的普通文件且不是符号链接，再做 resolve（resolve 会跟随链接）
                if raw_path.is_symlink() or not raw_path.is_file():
                    self._json({"error": "备份不存在"}, 404)
                    return
                candidate = raw_path.resolve()
                if candidate.parent != base or not candidate.is_file():
                    self._json({"error": "备份不存在"}, 404)
                    return
                if body.get("force") is not True:
                    self._json({"error": "恢复备份会覆盖当前账号库，需要 force=true"}, 400)
                    return
                encrypted = name.endswith(".tar.gz.enc")
                passphrase = body.get("passphrase")
                if passphrase is not None and not isinstance(passphrase, str):
                    self._json({"error": "口令必须是字符串"}, 400)
                    return
                if passphrase and len(passphrase) > 1024:
                    self._json({"error": "口令过长"}, 400)
                    return
                if encrypted and not passphrase:
                    self._json({"error": "加密备份需要口令"}, 400)
                    return
                if not encrypted and passphrase:
                    self._json({"error": "未加密备份不要传口令"}, 400)
                    return
                try:
                    blob = candidate.read_bytes()
                except OSError:
                    self._json({"error": "备份不存在"}, 404)
                    return
                looks_encrypted = mod_vault.is_encrypted_blob(blob)
                if encrypted and not looks_encrypted:
                    self._json({"error": "加密备份文件损坏或格式不匹配"}, 400)
                    return
                if not encrypted and looks_encrypted:
                    self._json({"error": "备份内容与扩展名不匹配（这是加密文件）"}, 400)
                    return
                with mod_util.file_lock():
                    info = mod_accounts.restore_config(
                        str(candidate), force=True, passphrase=passphrase if encrypted else None)
                mod_conversations.audit_log("backup_restore", name=name, encrypted=encrypted)
                self._json({"ok": True, "name": name, "encrypted": bool(info.get("encrypted")),
                            "restored": info["restored"], "safety_backup": info["safety_backup"]})
            elif path == "/api/backups/prune":
                body = self._body()
                keep = body.get("keep", BACKUP_KEEP)
                if isinstance(keep, bool) or not isinstance(keep, int) or keep < 1 or keep > 1000:
                    self._json({"error": "keep 必须是 1–1000 的整数"}, 400)
                    return
                with mod_util.file_lock():
                    deleted = mod_accounts.prune_backup_archives(keep=keep)
                mod_conversations.audit_log("backup_prune", keep=keep, deleted=len(deleted))
                self._json({"ok": True, "deleted": len(deleted),
                            "backups": mod_accounts.list_backups()})
            elif path == "/api/snapshots/restore":
                body = self._body()
                name = str(body.get("name") or "").strip()
                if (not name or len(name) > 240 or Path(name).name != name
                        or name.startswith(".") or not name.endswith(mod_vault.SNAPSHOT_SUFFIX)):
                    self._json({"error": "快照文件名不合法"}, 400)
                    return
                snap_dir = mod_vault.snapshot_dir().resolve()
                candidate = (snap_dir / name).resolve()
                if candidate.parent != snap_dir or not candidate.is_file():
                    self._json({"error": "快照不存在"}, 404)
                    return
                if body.get("force") is not True:
                    self._json({"error": "恢复快照会覆盖当前账号库，需要 force=true"}, 400)
                    return
                with mod_util.file_lock():
                    info = mod_accounts.restore_config(str(candidate), force=True)
                mod_conversations.audit_log("snapshot_restore", name=name)
                self._json({"ok": True, "name": name, "restored": info["restored"],
                            "safety_backup": info["safety_backup"]})
            elif path == "/api/snapshots/prune":
                body = self._body()
                keep = body.get("keep", 30)
                if isinstance(keep, bool) or not isinstance(keep, int) or keep < 1 or keep > 1000:
                    self._json({"error": "keep 必须是 1–1000 的整数"}, 400)
                    return
                deleted = mod_vault.prune_snapshots(keep=keep)
                mod_conversations.audit_log("snapshot_prune", keep=keep, deleted=len(deleted))
                self._json({"ok": True, "deleted": len(deleted),
                            "snapshots": mod_vault.list_snapshots()})
            elif path == "/api/account/update":
                body = self._body()
                aid = body.get("id") or ""
                label = body.get("label")
                disabled = body.get("disabled")
                tags = mod_quota_stats._clean_tags(body.get("tags")) if "tags" in body else None
                group = mod_quota_stats._clean_group(body.get("group")) if "group" in body else None
                sort_order = mod_quota_stats._clean_sort_order(body.get("sort_order")) if "sort_order" in body else None
                if "tags" in body and (not isinstance(body.get("tags"), list)
                                       or any(not isinstance(t, str) for t in body.get("tags", []))):
                    self._json({"error": "tags 必须是字符串数组"}, 400)
                    return
                if "group" in body and body.get("group") is not None and not isinstance(body.get("group"), str):
                    self._json({"error": "group 必须是字符串或 null"}, 400)
                    return
                if isinstance(label, str):
                    label = label.strip()[:40]
                prios = {}
                for _k in ("priority", "priority_gemini", "priority_claude"):
                    if _k not in body:
                        continue
                    _raw = body.get(_k)
                    if _raw in (None, ""):
                        prios[_k] = None
                        continue
                    _n = mod_quota_stats._clean_priority(_raw)
                    if _n is None:
                        return self._json({"error": _k + " 必须是 1–100 的整数"}, 400)
                    prios[_k] = _n
                with mod_accounts.store_txn() as store:
                    acct = store["accounts"].get(aid)
                    if not acct:
                        return self._json({"error": "账号不存在"}, 404)
                    if label is not None:
                        if label:
                            acct["custom_label"] = label
                        else:
                            acct.pop("custom_label", None)
                    if tags is not None:
                        acct["tags"] = tags
                    if group is not None:
                        if group:
                            acct["group"] = group
                        else:
                            acct.pop("group", None)
                    if sort_order is not None:
                        acct["sort_order"] = sort_order
                    if disabled is not None:
                        if bool(disabled):
                            acct["disabled"] = True
                        else:
                            acct.pop("disabled", None)
                    for _k, _v in prios.items():
                        if _v is None:
                            acct.pop(_k, None)
                        else:
                            acct[_k] = _v
                    mod_accounts.save_store(store)
                    self._json({
                        "ok": True, "id": aid,
                        "label": acct.get("custom_label") or "",
                        "tags": mod_quota_stats._clean_tags(acct.get("tags")),
                        "group": mod_quota_stats._clean_group(acct.get("group")),
                        "sort_order": mod_quota_stats._clean_sort_order(acct.get("sort_order")),
                        "disabled": bool(acct.get("disabled")),
                        "priority": mod_quota_stats.account_priority(acct),
                    })
            elif path == "/api/account/order":
                body = self._body()
                order = body.get("order")
                if (not isinstance(order, list) or not order
                        or any(not isinstance(aid, str) or not aid for aid in order)):
                    self._json({"error": "order 必须是非空账号 ID 数组"}, 400)
                    return
                with mod_accounts.store_txn() as store:
                    try:
                        mod_quota_stats.reorder_accounts(store, order)
                    except ValueError as exc:
                        self._json({"error": str(exc)}, 400)
                        return
                mod_conversations.audit_log("account_order", count=len(order))
                self._json({"ok": True, "order": order})
            elif path == "/api/profiles/start":
                body = self._body()
                needle = str(body.get("account") or body.get("id") or "").strip()
                if not needle:
                    self._json({"error": "缺少账号"}, 400)
                    return
                conv = str(body.get("conversation") or "").strip()
                args = ["--conversation", conv] if mod_state.CONV_ID_RE.match(conv) else []
                result = mod_profiles.profile_start(needle, args)
                mod_conversations.audit_log("profile_start", account=needle, pid=result.get("pid"))
                self._json(result)
            elif path == "/api/profiles/stop":
                body = self._body()
                needle = str(body.get("account") or body.get("id") or "").strip()
                if not needle:
                    self._json({"error": "缺少账号"}, 400)
                    return
                result = mod_profiles.profile_stop(needle)
                mod_conversations.audit_log("profile_stop", account=needle, stopped=result.get("stopped"))
                self._json(result)
            elif path == "/api/profiles/config/clone":
                body = self._body()
                needle = str(body.get("account") or body.get("id") or "").strip()
                force = body.get("force", False)
                if not needle or not isinstance(force, bool):
                    self._json({"error": "参数错误"}, 400)
                    return
                try:
                    result = mod_cli.profile_clone_config(needle, force=force)
                except ValueError as exc:
                    self._json({"error": str(exc)}, 409)
                    return
                mod_conversations.audit_log("profile_clone_config", account=needle)
                self._json(result)
            elif path == "/api/terminal/open":
                body = self._body()
                conv = (body.get("conversation") or "").strip()
                cwd = (body.get("cwd") or "").strip()
                if not cwd and conv:
                    # 指定会话时优先 cd 回它记录的工作区，文件工具的相对路径才是对的
                    cwd = mod_credentials.conversation_cwd(conv)
                self._json(mod_conversations.open_terminal(conversation=conv, cwd=cwd))
            elif path == "/api/agy/daemon/restart":
                self._json(mod_conversations.restart_agy_daemon())
            elif path == "/api/agy/restart":
                body = self._body()
                conv = (body.get("conversation") or "").strip()
                raw_targets = body.get("targets")
                targets = raw_targets if isinstance(raw_targets, list) else None
                rr = mod_credentials.restart_agy_sessions(conversation=conv if mod_state.CONV_ID_RE.match(conv) else "",
                                          targets=targets)
                mod_conversations.audit_log("restart_agy", conversation=conv or "", killed=rr["killed"],
                          respawned=len(rr.get("respawned") or []),
                          failed=len(rr.get("failed") or []),
                          targets=len(targets or []))
                self._json({"ok": True, "count": rr["killed"], "respawned": rr["respawned"],
                            "terminal": rr.get("terminal") or {}, "total": rr["total"],
                            "failed": rr.get("failed") or [],
                            "resolved": rr.get("resolved") or {},
                            "targeted": bool(rr.get("targeted"))})
            elif path == "/api/remove":
                payload = self._body()
                with mod_accounts.store_txn() as store:
                    aid = payload.get("id")
                    if aid not in store["accounts"]:
                        return self._json({"error": "账号不存在"}, 404)
                    account = store["accounts"].pop(aid)
                    if store.get("active") == aid:
                        store["active"] = None
                    mod_accounts.save_store(store)
                mod_conversations.audit_log("remove_account", id=aid, email=mod_accounts.account_email(account))
                self._json({"ok": True, "email": mod_accounts.account_email(account)})
            elif path == "/api/eligibility/check":
                # 锁只保护快照获取；资格检查会做网络 I/O，绝不能把全局写锁带进去
                with mod_util.file_lock():
                    store = mod_accounts.get_store()
                self._json(mod_quota.check_agy_eligibility(store))
            elif path == "/api/quota/refresh":
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                one = (qs.get("id") or [""])[0].strip()
                body = self._body()
                ids = body.get("ids") if isinstance(body, dict) else None
                with mod_util.file_lock():
                    store = copy.deepcopy(mod_accounts.get_store())
                selected_ids = None
                if one:
                    if one not in store["accounts"]:
                        return self._json({"error": "账号不存在"}, 404)
                    selected_ids = [one]
                elif ids is not None:
                    if (not isinstance(ids, list) or not ids or len(ids) > 200
                            or any(not isinstance(aid, str) or not aid for aid in ids)):
                        self._json({"error": "ids 必须是 1–200 个账号 ID"}, 400)
                        return
                    ids = list(dict.fromkeys(ids))
                    missing = [aid for aid in ids if aid not in store["accounts"]]
                    if missing:
                        self._json({"error": "账号不存在: " + ", ".join(missing[:3])}, 404)
                        return
                    selected_ids = ids
                started = mod_quota.start_quota_refresh(store, account_ids=selected_ids)
                self._json({"ok": True, "async": True,
                            "count": started["count"],
                            "started": started["started"],
                            "already_running": started["already_running"],
                            "pending": started["pending"]})
            elif path == "/api/extensions/mcp":
                payload = self._body()
                try:
                    result = mod_extensions.mcp_action(payload)
                except mod_extensions.ExtensionError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                action = str(payload.get("action") or "")
                names = payload.get("names")
                mod_conversations.audit_log(
                    "ext_mcp_" + action,
                    name=str(payload.get("name") or "")[:64],
                    names=",".join(str(n) for n in names)[:180] if isinstance(names, list) else "")
                self._json(dict({"ok": True}, **result))
            elif path == "/api/extensions/prompts":
                payload = self._body()
                try:
                    result = mod_extensions.prompts_action(payload)
                except mod_extensions.ExtensionError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                action = str(payload.get("action") or "")
                mod_conversations.audit_log(
                    "ext_prompt_" + action,
                    id=str(payload.get("id") or "")[:32],
                    name=str(payload.get("name") or "")[:80])
                self._json(dict({"ok": True}, **result))
            elif path == "/api/pricing":
                payload = self._body()
                try:
                    result = mod_pricing.pricing_action(payload)
                except mod_pricing.PricingFetchError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 502)
                except mod_pricing.PricingError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                action = str(payload.get("action") or "")
                mod_conversations.audit_log(
                    "pricing_" + action,
                    count=result.get("count", ""),
                    source=str(payload.get("source") or "")[:32])
                self._json(result)
            elif path == "/api/settings":
                payload = self._body()
                updates = {}
                for key in mod_state.DEFAULT_SETTINGS:
                    if key not in payload:
                        continue
                    try:
                        updates[key] = mod_settings._coerce_setting(key, payload[key])
                    except (TypeError, ValueError):
                        self._json({"error": mod_settings.friendly_setting_error(key)}, 400)
                        return
                with mod_accounts.store_txn() as store:
                    settings = mod_notify.load_settings(store)
                    settings.update(updates)
                    store["settings"] = settings
                mod_conversations.audit_log("settings", keys=",".join(sorted(updates)))
                self._json({"ok": True, "settings": settings})
            elif path == "/api/quota/history/clear":
                removed = 0
                try:
                    if mod_state.QUOTA_HISTORY_PATH.exists():
                        removed = mod_state.QUOTA_HISTORY_PATH.stat().st_size
                        mod_state.QUOTA_HISTORY_PATH.unlink()
                except OSError:
                    pass
                with mod_state._SNAP_LOCK:
                    mod_state._LAST_SNAP.clear()
                self._json({"ok": True, "removed_bytes": removed})
            elif path == "/api/import/apply":
                body = self._body()
                if body.get("kind") == "full":
                    try:
                        payload = mod_accounts.parse_store_payload(str(body.get("json") or ""))
                        mode = str(body.get("mode") or "merge")
                        overwrite = bool(body.get("overwrite"))
                        if body.get("dry_run"):
                            with mod_util.file_lock():
                                store = mod_accounts.load_store()
                            result = mod_accounts.import_store_payload(store, payload, mode=mode, overwrite=overwrite)
                        else:
                            with mod_accounts.store_txn() as store:
                                result = mod_accounts.import_store_payload(store, payload, mode=mode, overwrite=overwrite)
                            mod_conversations.audit_log("import", kind="full", mode=mode,
                                      added=len(result["added"]), updated=len(result["updated"]))
                    except ValueError as exc:
                        self._json({"error": str(exc)}, 400)
                        return
                    gcp_accounts = []
                    for item in payload.get("accounts") or []:
                        cred = item.get("credential") if isinstance(item, dict) else None
                        if not isinstance(cred, dict) or not mod_accounts.credential_is_gcp(cred):
                            continue
                        email = str(item.get("email") or "").strip().lower()
                        if not email:
                            email = str(mod_accounts.account_claims(cred).get("email") or "").strip().lower()
                        gcp_accounts.append(_gcp_entry(email, mod_accounts.credential_project(cred)))
                    self._json({"ok": True, **result, "gcp_accounts": _dedupe_gcp(gcp_accounts)})
                    return

                skipped: list[str] = []
                batch_gcp: list[dict] = []

                def _apply():
                    added = []
                    with mod_accounts.store_txn() as store:
                        if body.get("kind") == "live":
                            aid = mod_credentials.capture_live(store, silent=True)
                            if aid:
                                added.append(mod_accounts.account_email(store["accounts"][aid]))
                        elif body.get("kind") == "ccswitch":
                            # 安全：HTTP 层不接受请求指定路径，只读固定来源
                            paths = [mod_state.CC_STORE] if mod_state.CC_STORE.exists() else []
                            for p in paths:
                                try:
                                    added.extend(mod_cli.import_ccswitch_store(store, p))
                                except Exception as exc:
                                    added.append("错误: " + str(exc)[:80])
                        elif body.get("kind") == "am":
                            emails = body.get("emails") or []
                            if isinstance(emails, str):
                                emails = [emails]
                            added.extend(mod_import_am.import_am_accounts(store, emails or None,
                                                            overwrite=bool(body.get("overwrite")),
                                                            skipped=skipped))
                        elif body.get("kind") == "batch":
                            raw = (body.get("json") or "").strip()
                            try:
                                payload = json.loads(raw)
                            except json.JSONDecodeError as exc:
                                raise SystemExit(f"JSON 解析失败: {exc}")
                            items = payload if isinstance(payload, list) else [payload]
                            for item in items:
                                if not isinstance(item, dict):
                                    continue
                                cred = item.get("credential") if "credential" in item else item
                                if not isinstance(cred, dict) or not isinstance(cred.get("token"), dict):
                                    continue
                                aid = mod_accounts.upsert_live(store, cred, touch_active=False)
                                acct = store["accounts"][aid]
                                added.append(mod_accounts.account_email(acct))
                                project = mod_accounts.account_project(acct)
                                if project:
                                    batch_gcp.append(_gcp_entry(mod_accounts.account_email(acct), project))
                        mod_accounts.save_store(store)
                        if body.get("kind") == "batch":
                            gcp_rows = _dedupe_gcp(batch_gcp)
                        else:
                            gcp_rows = _gcp_entries_from_store(store, added)
                    return added, gcp_rows

                added, gcp_rows = _apply()
                mod_conversations.audit_log("import", kind=body.get("kind") or "", added=len(added))
                self._json({"ok": True, "added": added, "skipped": skipped,
                            "gcp_accounts": gcp_rows})
            elif path == "/api/add/complete":
                body = self._body()
                flow_id = str(body.get("flow") or "")
                text = str(body.get("url") or body.get("code") or "").strip()
                if not text:
                    return self._json({"error": "请粘贴授权码或登录后落地页的完整地址"}, 400)
                with self.flows_lock:
                    flow = self.flows.get(flow_id)
                if not flow:
                    return self._json({"error": "登录流程不存在或已超时，请重新点「登录新账号」再试"}, 404)
                try:
                    flow.exchange(text)
                except Exception as exc:
                    return self._json({"error": "提交授权失败：" + str(exc)}, 400)
                return self._json({"ok": True, "status": "pending",
                                   "message": "已把授权码交给官方 agy，等待它完成登录"})
            elif path == "/api/add/start":
                mod_oauth._prune_login_flows()
                flow = mod_oauth.LoginFlow().start()
                if flow.error or not flow.auth_url:
                    err = flow.error or "没有返回授权链接"
                    flow.forget()
                    return self._json({"error": "启动官方 agy 登录失败：" + err}, 500)
                with self.flows_lock:
                    self.flows[flow.state] = flow
                    for key in list(self.flows)[:-5]:
                        old = self.flows.pop(key)
                        try:
                            old.forget()
                        except Exception:
                            pass
                    mod_oauth._save_login_flows()
                self._json({"flow_id": flow.state, "auth_url": flow.auth_url,
                            "expires_in": mod_state.LOGIN_TIMEOUT})
            else:
                self._json({"error": "not found"}, 404)
        except SystemExit as exc:
            self._json({"error": str(exc)}, 400)
        except mod_oauth.ReauthNeeded as exc:
            self._json({"error": str(exc)}, 400)
        except mod_net.BodyTooLarge as exc:
            self._json({"error": str(exc)}, 413)
        except mod_net.BadRequest as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:
            mod_conversations._note_error("http_post", exc)
            mod_conversations.audit_log("http_error", method="POST", path=path,
                      error="%s: %s" % (type(exc).__name__, exc))
            self._json({"error": "内部错误（详情见服务日志）"}, 500)
