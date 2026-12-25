#!/usr/bin/env python3
"""网络诊断、TUI 选号与新增 CLI 参数回归。"""
from __future__ import annotations

import io
import json
import socket
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402
from agykeep import cli, cli_main, netcheck, pick, state  # noqa: E402


class NetcheckTest(unittest.TestCase):
    def test_proxy_config_redacts_credentials_and_defaults_ports(self):
        env = {"HTTPS_PROXY": "http://user:pass@127.0.0.1:7890",
               "HTTP_PROXY": "127.0.0.1:8080",
               "ALL_PROXY": "socks5://alice:secret@proxy.local:1080"}
        rows = netcheck.proxy_config(env)
        by_var = {r["var"]: r for r in rows}
        self.assertEqual(by_var["HTTPS_PROXY"]["port"], 7890)
        self.assertTrue(by_var["HTTPS_PROXY"]["has_auth"])
        self.assertEqual(by_var["HTTPS_PROXY"]["redacted"], "http://***@127.0.0.1:7890")
        self.assertNotIn("user", json.dumps(rows))
        self.assertNotIn("pass", json.dumps(rows))
        self.assertEqual(by_var["HTTP_PROXY"]["port"], 8080)
        self.assertEqual(by_var["ALL_PROXY"]["scheme"], "socks5")
        self.assertEqual(by_var["ALL_PROXY"]["port"], 1080)

    def test_resolve_host_failure_and_tcp_reachable(self):
        with mock.patch.object(socket, "getaddrinfo", side_effect=socket.gaierror("bad dns")):
            row = netcheck.resolve_host("example.invalid")
        self.assertFalse(row["ok"])
        self.assertIn("bad dns", row["error"])
        fake = mock.MagicMock()
        fake.__enter__.return_value = fake
        with mock.patch.object(socket, "create_connection", return_value=fake):
            self.assertTrue(netcheck.tcp_reachable("127.0.0.1", 7890, 0.5)["ok"])
        with mock.patch.object(socket, "create_connection", side_effect=OSError("refused")):
            row = netcheck.tcp_reachable("127.0.0.1", 7890, 0.5)
        self.assertFalse(row["ok"])
        self.assertIn("refused", row["error"])

    def test_check_endpoint_falls_back_to_http_proxy(self):
        proxies = netcheck.proxy_config({"HTTPS_PROXY": "http://127.0.0.1:7890"})
        direct_fail = {"ok": False, "via": "direct", "error": "timeout", "ms": 1}
        proxy_ok = {"ok": True, "via": "proxy http://***@127.0.0.1:7890",
                    "tls": "TLSv1.3", "ms": 5, "error": ""}
        with mock.patch.object(netcheck, "_tls_handshake", side_effect=[direct_fail, proxy_ok]) as hs:
            res = netcheck.check_endpoint("oauth2.googleapis.com", proxies, 1.0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["via"], proxy_ok["via"])
        self.assertEqual(len(res["attempts"]), 2)
        self.assertEqual(hs.call_count, 2)
        self.assertIs(hs.call_args_list[1].args[3], proxies[0])

    def test_run_netcheck_aggregates_hints_and_cleans_internal_fields(self):
        endpoints = [
            {"host": "oauth2.googleapis.com", "ok": True, "via": "direct", "tls": "TLSv1.3",
             "attempts": [{"via": "direct", "ok": True, "ms": 10}], "attempted": True},
            {"host": "cloudcode-pa.googleapis.com", "ok": False, "via": "direct", "tls": "",
             "attempts": [{"via": "direct", "ok": False, "error": "timed out", "ms": 6000}],
             "attempted": True},
        ]
        logs = {"files_scanned": 2, "counts": {k: 0 for k in netcheck.LOG_PATTERNS},
                "recent": {k: [] for k in netcheck.LOG_PATTERNS}}
        logs["counts"]["unsupported_location"] = 1
        logs["counts"]["stream_idle_timeout"] = 2
        env = {"HTTPS_PROXY": "http://u:p@127.0.0.1:7890"}
        with mock.patch.object(netcheck, "resolve_host", return_value={
                "ok": True, "host": "x", "ips": ["142.250.0.1"], "ms": 1}), \
             mock.patch.object(netcheck, "tcp_reachable", return_value={"ok": True, "error": "", "ms": 1}), \
             mock.patch.object(netcheck, "check_endpoint", side_effect=endpoints), \
             mock.patch.object(netcheck, "scan_logs", return_value=logs):
            res = netcheck.run_netcheck(timeout=1, connect=True, env=env)
        self.assertFalse(res["ok"])
        self.assertTrue(res["proxies"][0]["tcp"]["ok"])
        self.assertNotIn("_raw", res["proxies"][0])
        self.assertNotIn("u:p", json.dumps(res))
        joined = "\n".join(res["hints"])
        self.assertIn("Google 端点直连与经代理均失败", joined)
        self.assertIn("UNSUPPORTED_LOCATION", joined)
        self.assertIn("stream idle timeout", joined)

    def test_run_netcheck_no_connect_only_dns(self):
        dns_ok = {"ok": True, "host": "x", "ips": ["1.2.3.4"], "ms": 1}
        dns_bad = {"ok": False, "host": "y", "ips": [], "error": "NXDOMAIN", "ms": 1}
        logs = {"files_scanned": 0, "counts": {k: 0 for k in netcheck.LOG_PATTERNS},
                "recent": {k: [] for k in netcheck.LOG_PATTERNS}}
        with mock.patch.object(netcheck, "resolve_host", side_effect=[dns_ok, dns_bad]), \
             mock.patch.object(netcheck, "scan_logs", return_value=logs):
            res = netcheck.run_netcheck(connect=False, env={})
        self.assertFalse(res["ok"])
        self.assertTrue(all(not e["attempted"] for e in res["endpoints"]))
        self.assertTrue(any("DNS 解析失败" in h for h in res["hints"]))

    def test_scan_logs_classifies_patterns(self):
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "agy.log"
            log.write_text("\n".join([
                "I0101 00:00:00.000000 Failed: UNSUPPORTED_LOCATION for region",
                "W0101 00:00:01.000000 stream idle timeout after 5m",
                "E0101 00:00:02.000000 RESOURCE_EXHAUSTED (code 429)",
                "normal line",
            ]), encoding="utf-8")
            with mock.patch.object(netcheck.mod_calls, "_log_files", return_value=[log]):
                row = netcheck.scan_logs()
        self.assertEqual(row["files_scanned"], 1)
        self.assertEqual(row["counts"]["unsupported_location"], 1)
        self.assertEqual(row["counts"]["stream_idle_timeout"], 1)
        self.assertEqual(row["counts"]["quota_exhausted"], 1)
        self.assertTrue(row["recent"]["unsupported_location"])


class PickTest(unittest.TestCase):
    def test_pick_key_action(self):
        self.assertEqual(pick.pick_key_action("\x1b[B", 0, 3), ("move", 1))
        self.assertEqual(pick.pick_key_action("j", 2, 3), ("move", 0))
        self.assertEqual(pick.pick_key_action("\x1b[A", 0, 3), ("move", 2))
        self.assertEqual(pick.pick_key_action("g", 2, 3), ("move", 0))
        self.assertEqual(pick.pick_key_action("G", 0, 3), ("move", 2))
        self.assertEqual(pick.pick_key_action("\r", 1, 3), ("select", 1))
        self.assertEqual(pick.pick_key_action("\x1b", 1, 3), ("cancel", 1))
        self.assertEqual(pick.pick_key_action("q", 1, 3), ("cancel", 1))
        self.assertEqual(pick.pick_key_action("x", 1, 3), ("none", 1))
        self.assertEqual(pick.pick_key_action("\r", 0, 0), ("cancel", 0))

    def test_build_pick_lines_marks_active_selection_and_warnings(self):
        store = {"active": "a1", "accounts": {
            "a1": {"id": "a1", "email": "a1@example.com"},
            "a2": {"id": "a2", "email": "a2@example.com", "disabled": True,
                   "project_id": "proj-x", "auth_method": "gcp",
                   "credential": {"project_id": "proj-x"}},
        }}
        quotas = {"a1": {"groups": [{"name": "Gemini", "buckets": [
            {"id": "gemini-5h", "label": "5h", "remaining": 0.4},
            {"id": "gemini-weekly", "label": "week", "remaining": 0.9}]}]}}
        lines = pick.build_pick_lines(store, quotas, selected=1, color=False)
        self.assertEqual(len(lines), 2)
        self.assertIn("●", lines[0])
        self.assertIn("5h 40%", lines[0])
        self.assertNotIn("›", lines[0])
        self.assertIn("›", lines[1])
        self.assertIn("已禁用", lines[1])
        self.assertIn("GCP proj-x", lines[1])
        self.assertIn("额度未缓存", lines[1])


class CliSurfaceTest(unittest.TestCase):
    def test_parser_supports_new_commands_and_flags(self):
        parser = cli_main.build_parser()
        args = parser.parse_args(["use", "2", "--json", "--target", "desktop", "--target", "ide"])
        self.assertTrue(args.json)
        self.assertEqual(args.targets, ["desktop", "ide"])
        args = parser.parse_args(["preflight", "a@example.com", "--json", "--restart", "--target", "all"])
        self.assertEqual(args.account, "a@example.com")
        self.assertTrue(args.restart)
        self.assertEqual(args.targets, ["all"])
        args = parser.parse_args(["netcheck", "--json", "--no-connect", "--timeout", "3"])
        self.assertTrue(args.no_connect)
        self.assertAlmostEqual(args.timeout, 3.0)
        args = parser.parse_args(["pick", "--restart", "--target", "all", "--no-keyring"])
        self.assertTrue(args.restart)
        self.assertTrue(args.no_keyring)
        args = parser.parse_args(["backup", "--encrypt", "--passphrase-file", "/tmp/pw"])
        self.assertTrue(args.encrypt)
        self.assertEqual(args.passphrase_file, "/tmp/pw")
        args = parser.parse_args(["restore", "x.tar.gz.enc", "--force", "--passphrase-file", "/tmp/pw"])
        self.assertEqual(args.archive, "x.tar.gz.enc")
        args = parser.parse_args(["snapshots"])
        self.assertEqual(args.snapshot_action, "list")
        args = parser.parse_args(["snapshots", "restore", "x.tar.gz.enc", "--force"])
        self.assertEqual((args.snapshot_action, args.name, args.force), ("restore", "x.tar.gz.enc", True))
        args = parser.parse_args(["snapshots", "prune", "--keep", "5"])
        self.assertEqual(args.keep, 5)

    def test_cmd_netcheck_json_smoke(self):
        fake = {"ok": True, "connect": False, "platform": "linux", "proxies": [],
                "dns": [], "endpoints": [], "logs": {"files_scanned": 0, "counts": {}, "recent": {}},
                "hints": [], "ts": 1}
        buf = io.StringIO()
        with mock.patch.object(netcheck, "run_netcheck", return_value=fake):
            with redirect_stdout(buf):
                rc = cli.cmd_netcheck(SimpleNamespace(json=True, timeout=1, no_connect=True))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["ok"], True)

    def test_cmd_preflight_json_smoke(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            saved = {n: getattr(state, n) for n in
                     ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "BACKUP_DIR", "LIVE_TOKEN")}
            state.CONFIG_DIR = root / "cfg"
            state.STORE_PATH = state.CONFIG_DIR / "accounts.json"
            state.LOCK_PATH = state.CONFIG_DIR / "lock"
            state.BACKUP_DIR = state.CONFIG_DIR / "backups"
            state.LIVE_TOKEN = root / "live.json"
            state._STORE_CACHE = None
            state._STORE_MTIME_NS = -1
            old_pids = agy.agy_pids
            agy.agy_pids = lambda: []
            try:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli.cmd_preflight(SimpleNamespace(
                        account=None, json=True, restart=False, no_sync=False,
                        no_keyring=True, targets=None, full_sync=False))
                self.assertEqual(rc, 0)
                data = json.loads(buf.getvalue())
                self.assertTrue(data["ok"])
                self.assertEqual(data["targets"], ["cli"])
                self.assertIsNone(data["target"])
            finally:
                agy.agy_pids = old_pids
                for name, value in saved.items():
                    setattr(state, name, value)
                state._STORE_CACHE = None
                state._STORE_MTIME_NS = -1


if __name__ == "__main__":
    unittest.main(verbosity=2)
