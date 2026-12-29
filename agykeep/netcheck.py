"""网络/代理/地区诊断：只做 DNS、TCP、TLS 握手与本机 agy 日志扫描。

不发送任何 HTTP 请求、不携带任何 token/凭据；TLS 握手只验证到 Google 官方
端点的连通性，用于排查代理、DNS、WSL 网络与地区限制类错误。
"""
from __future__ import annotations

import base64
import os
import re
import socket
import ssl
import time
import urllib.parse

from . import calls as mod_calls
from . import envcheck as mod_envcheck
from . import util as mod_util

GOOGLE_HOSTS = ("oauth2.googleapis.com", "cloudcode-pa.googleapis.com")

PROXY_ENV_KEYS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
                  "ALL_PROXY", "all_proxy")
PROXY_ENV_KEYS_ZH = PROXY_ENV_KEYS

_LOG_TAIL_BYTES = 256 * 1024

LOG_PATTERNS = {
    "unsupported_location": re.compile(
        r"UNSUPPORTED_LOCATION|not available in your (?:current )?location|location is not supported", re.I),
    "quota_exhausted": re.compile(r"RESOURCE_EXHAUSTED|quota reached|\(code 429\)", re.I),
    "stream_idle_timeout": re.compile(r"stream idle timeout|streamIdleTimeout", re.I),
    "timeout": re.compile(r"context deadline exceeded|i/o timeout|timed out|Client\.Timeout", re.I),
    "auth": re.compile(r"invalid_grant|invalid_client|authentication failed|unauthorized|HTTP 401", re.I),
    "network": re.compile(r"no such host|connection refused|network is unreachable|dial tcp|connection reset", re.I),
}


def _redact_proxy_url(raw: str) -> dict:
    text = str(raw or "").strip()
    if not text:
        return {}
    if "://" not in text:
        text = "http://" + text
    try:
        parsed = urllib.parse.urlsplit(text)
        scheme = (parsed.scheme or "http").lower()
        host = parsed.hostname or ""
        port = parsed.port or (443 if scheme == "https" else (1080 if scheme.startswith("socks") else 80))
        has_auth = bool(parsed.username or parsed.password)
    except Exception:
        return {"scheme": "?", "host": "", "port": 0, "redacted": "（无法解析）", "has_auth": False}
    display_host = ("[%s]" % host) if ":" in host else host
    redacted = "%s://%s%s:%d" % (scheme, "***@" if has_auth else "", display_host, port)
    return {"scheme": scheme, "host": host, "port": int(port), "redacted": redacted,
            "has_auth": has_auth}


def proxy_config(env: dict | None = None) -> list[dict]:
    env = dict(os.environ) if env is None else env
    rows: list[dict] = []
    seen = set()
    for key in PROXY_ENV_KEYS:
        value = env.get(key)
        if not value or value in seen:
            continue
        seen.add(value)
        info = _redact_proxy_url(value)
        if info:
            info["var"] = key
            rows.append(info)
    return rows


def resolve_host(host: str, port: int = 443) -> dict:
    started = time.time()
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except Exception as exc:
        return {"ok": False, "host": host, "ips": [], "error": "%s: %s" % (type(exc).__name__, str(exc)[:160]),
                "ms": int((time.time() - started) * 1000)}
    ips: list[str] = []
    for info in infos:
        try:
            ip = info[4][0]
        except Exception:
            continue
        if ip not in ips:
            ips.append(ip)
    return {"ok": bool(ips), "host": host, "ips": ips,
            "ms": int((time.time() - started) * 1000)}


def tcp_reachable(host: str, port: int, timeout: float = 6.0) -> dict:
    started = time.time()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            pass
    except Exception as exc:
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:160]),
                "ms": int((time.time() - started) * 1000)}
    return {"ok": True, "error": "", "ms": int((time.time() - started) * 1000)}


def _tls_handshake(host: str, port: int, timeout: float, proxy: dict | None = None) -> dict:
    """建立到 host:port 的 TCP（可经 HTTP CONNECT 代理）并完成 TLS 握手。"""
    started = time.time()
    via = "direct"
    sock = None
    try:
        if proxy is None:
            sock = socket.create_connection((host, int(port)), timeout=timeout)
        else:
            via = "proxy " + proxy["redacted"]
            sock = socket.create_connection((proxy["host"], int(proxy["port"])), timeout=timeout)
            if proxy["scheme"] == "https":
                ctx = ssl.create_default_context()
                sock = ctx.wrap_socket(sock, server_hostname=proxy["host"])
            lines = ["CONNECT %s:%d HTTP/1.1" % (host, int(port)),
                     "Host: %s:%d" % (host, int(port)),
                     "Proxy-Connection: keep-alive"]
            raw = str(proxy.get("_raw") or "")
            if proxy.get("has_auth") and raw:
                parsed = urllib.parse.urlsplit(raw if "://" in raw else "http://" + raw)
                token = base64.b64encode(
                    ("%s:%s" % (urllib.parse.unquote(parsed.username or ""),
                                urllib.parse.unquote(parsed.password or ""))).encode("utf-8")
                ).decode("ascii")
                lines.append("Proxy-Authorization: Basic " + token)
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 8192:
                chunk = sock.recv(1024)
                if not chunk:
                    break
                buf += chunk
            first = buf.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            if " 200" not in first:
                raise OSError("代理 CONNECT 失败: " + first[:120])
        ctx = ssl.create_default_context()
        sock.settimeout(timeout)
        tls = ctx.wrap_socket(sock, server_hostname=host)
        try:
            version = tls.version() or "TLS"
            cert = tls.getpeercert() or {}
        finally:
            try:
                tls.close()
            except OSError:
                pass
        sock = None
        return {"ok": True, "via": via, "tls": version,
                "not_after": cert.get("notAfter") or "",
                "ms": int((time.time() - started) * 1000), "error": ""}
    except Exception as exc:
        return {"ok": False, "via": via,
                "error": "%s: %s" % (type(exc).__name__, str(exc)[:160]),
                "ms": int((time.time() - started) * 1000)}
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def check_endpoint(host: str, proxies: list[dict], timeout: float = 6.0) -> dict:
    attempts = [_tls_handshake(host, 443, timeout, None)]
    usable = [p for p in proxies if p.get("scheme") in ("http", "https")]
    if not attempts[0]["ok"]:
        for proxy in usable:
            attempts.append(_tls_handshake(host, 443, timeout, proxy))
    ok_attempt = next((a for a in attempts if a["ok"]), None)
    return {"host": host, "ok": bool(ok_attempt),
            "via": (ok_attempt or {}).get("via") or attempts[0].get("via", "direct"),
            "tls": (ok_attempt or {}).get("tls", ""),
            "attempts": attempts}


def scan_logs(limit_lines: int = 3) -> dict:
    """扫描本机 agy 日志尾部，归类已知错误特征；只读。"""
    counts = {key: 0 for key in LOG_PATTERNS}
    recent: dict[str, list[str]] = {key: [] for key in LOG_PATTERNS}
    files_scanned = 0
    try:
        files = list(mod_calls._log_files())
    except Exception:
        files = []
    for path in files:
        try:
            with open(path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - _LOG_TAIL_BYTES))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        if not text:
            continue
        files_scanned += 1
        for line in text.splitlines():
            for key, pattern in LOG_PATTERNS.items():
                if pattern.search(line):
                    counts[key] += 1
                    if len(recent[key]) >= limit_lines:
                        recent[key].pop(0)
                    recent[key].append(os.path.basename(str(path)) + ": " + line.strip()[-200:])
    return {"files_scanned": files_scanned, "counts": counts, "recent": recent}


def _hints(result: dict) -> list[str]:
    hints: list[str] = []
    dns_fail = [h["host"] for h in result["dns"] if not h["ok"]]
    if dns_fail:
        hints.append("DNS 解析失败（%s）：检查 /etc/resolv.conf、代理 fake-ip 或系统 DNS" % ", ".join(dns_fail))
    proxy_tcp_fail = [p for p in result["proxies"] if not p["tcp"]["ok"]]
    if proxy_tcp_fail:
        hints.append("代理端口不可达（%s）：代理软件未启动或端口/环境变量写错" % ", ".join(
            p["redacted"] for p in proxy_tcp_fail))
    ep_fail = [e["host"] for e in result["endpoints"] if e.get("attempted") and not e["ok"]]
    if ep_fail:
        if result["proxies"]:
            hints.append("Google 端点直连与经代理均失败（%s）：检查代理是否支持 CONNECT、出口网络或防火墙" % ", ".join(ep_fail))
        else:
            hints.append("Google 端点不可达且没有设置代理环境变量（HTTPS_PROXY/ALL_PROXY）：检查代理或 WSL 网络模式")
    counts = result["logs"]["counts"]
    if counts.get("unsupported_location"):
        hints.append("日志里有 UNSUPPORTED_LOCATION：当前出口地区不受支持，换出口地区/IP")
    if counts.get("stream_idle_timeout"):
        hints.append("日志里有 stream idle timeout：这是 agy 自身 5 分钟流空闲超时，不是断网；重开会话或换账号即可")
    if counts.get("quota_exhausted"):
        hints.append("日志里有配额耗尽（429/RESOURCE_EXHAUSTED）：用 `agykeep quota` 查余量后手动切号")
    if counts.get("auth"):
        hints.append("日志里有认证失败：确认账号未被吊销；需要时重新走官方 `agy login` / `agykeep add`")
    if mod_util.on_wsl() and not result["proxies"] and ep_fail:
        hints.append("WSL 下未设置代理：mirrored 模式的 TUN 可能无法直连，请设置 HTTPS_PROXY/ALL_PROXY 指向宿主机代理端口")
    return hints


def run_netcheck(timeout: float = 6.0, connect: bool = True, env: dict | None = None) -> dict:
    isolated_env = env is not None
    env = dict(os.environ) if env is None else dict(env)
    timeout = max(1.0, min(30.0, float(timeout or 6.0)))
    proxies = proxy_config(env)
    # 补上原始 URL 供 CONNECT 认证使用（不进入输出）
    raw_by_redacted = {}
    for key in PROXY_ENV_KEYS:
        val = env.get(key)
        if val:
            info = _redact_proxy_url(val)
            if info:
                raw_by_redacted[info["redacted"]] = val
    for p in proxies:
        p["_raw"] = raw_by_redacted.get(p["redacted"], "")
    proxy_rows = []
    for p in proxies:
        tcp = tcp_reachable(p["host"], p["port"], timeout)
        row = {k: v for k, v in p.items() if k not in ("_raw", "host", "port")}
        row["host"] = p["host"]
        row["port"] = p["port"]
        row["tcp"] = tcp
        proxy_rows.append(row)
    dns = [resolve_host(host) for host in GOOGLE_HOSTS]
    endpoints = []
    for host in GOOGLE_HOSTS:
        if connect:
            ep = check_endpoint(host, proxies, timeout)
            ep["attempted"] = True
            # 清理内部原始代理字段（若有）
            endpoints.append(ep)
        else:
            endpoints.append({"host": host, "ok": False, "via": "", "tls": "",
                              "attempts": [], "attempted": False})
    logs = scan_logs()
    env_report = mod_envcheck.check_env(env=(env if isolated_env else None))
    result = {
        "ok": all(e["ok"] for e in endpoints) if connect else all(d["ok"] for d in dns),
        "connect": connect,
        "platform": mod_util.platform_tag(),
        "proxies": proxy_rows,
        "dns": dns,
        "endpoints": endpoints,
        "logs": logs,
        "env": env_report,
        "ts": int(time.time()),
    }
    result["hints"] = _hints(result)
    if env_report.get("conflicts"):
        names = ", ".join(c["var"] for c in env_report["conflicts"][:4])
        if len(env_report["conflicts"]) > 4:
            names += " …"
        result["hints"].append(
            "发现 %d 个环境变量会压过 agy 配置（%s）：在运行 agy 的 shell 里 unset，或从启动文件移除后重开终端"
            % (len(env_report["conflicts"]), names))
    for p in proxies:
        p.pop("_raw", None)
    return result
