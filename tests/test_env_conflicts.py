#!/usr/bin/env python3
"""环境变量冲突检测（只读）：AGY_LLM_GATEWAY_* / 旧版 GEMINI_* 覆盖检测与脱敏。"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agykeep import cli, envcheck, netcheck  # noqa: E402

FILES_LOGS = {"files_scanned": 0, "counts": {k: 0 for k in netcheck.LOG_PATTERNS},
              "recent": {k: [] for k in netcheck.LOG_PATTERNS}}


class EnvCheckTest(unittest.TestCase):
    def test_no_conflicts_for_unrelated_or_empty_vars(self):
        res = envcheck.check_env(env={
            "PATH": "/usr/bin", "HTTPS_PROXY": "http://127.0.0.1:7890",
            "GEMINI_API_KEY": "", "AGY_LLM_GATEWAY_URL": "   ",
        })
        self.assertTrue(res["ok"])
        self.assertEqual(res["conflicts"], [])
        self.assertEqual(res["hints"], [])
        self.assertEqual(res["files_scanned"], 0)
        self.assertEqual(res["monitored"], len(envcheck.KNOWN_VARS))

    def test_process_conflicts_are_redacted(self):
        env = {
            "AGY_LLM_GATEWAY_URL": "https://user:pass@gateway.example.com:8443/v1beta?key=abc",
            "AGY_LLM_GATEWAY_API_KEY": "sk-super-secret",
            "AGY_LLM_GATEWAY_HEADERS": '{"Authorization":"Bearer topsecret"}',
            "AGY_LLM_GATEWAY_WIRE_PROTOCOL": "openai",
            "AGY_LLM_GATEWAY_MODELS": "model-a,model-b",
            "GEMINI_API_KEY": "AIza-secret-key",
            "GOOGLE_GEMINI_BASE_URL": "https://legacy.example.com",
            "AGY_LLM_GATEWAY_CUSTOM_FLAG": "x" * 200,
        }
        res = envcheck.check_env(env=env)
        self.assertFalse(res["ok"])
        by_var = {c["var"]: c for c in res["conflicts"]}
        expected = ["AGY_LLM_GATEWAY_URL", "AGY_LLM_GATEWAY_API_KEY",
                    "AGY_LLM_GATEWAY_WIRE_PROTOCOL", "AGY_LLM_GATEWAY_MODELS",
                    "AGY_LLM_GATEWAY_HEADERS", "GEMINI_API_KEY", "GOOGLE_GEMINI_BASE_URL",
                    "AGY_LLM_GATEWAY_CUSTOM_FLAG"]
        self.assertEqual([c["var"] for c in res["conflicts"]], expected)
        self.assertTrue(all(c["in_process"] for c in res["conflicts"]))
        self.assertEqual(by_var["AGY_LLM_GATEWAY_URL"]["value"],
                         "https://gateway.example.com:8443/v1beta?…")
        self.assertTrue(by_var["AGY_LLM_GATEWAY_URL"]["redacted"])
        self.assertEqual(by_var["AGY_LLM_GATEWAY_API_KEY"]["value"], "[已脱敏 · 15 字符]")
        self.assertEqual(by_var["GEMINI_API_KEY"]["value"],
                         "[已脱敏 · %d 字符]" % len("AIza-secret-key"))
        self.assertEqual(by_var["AGY_LLM_GATEWAY_WIRE_PROTOCOL"]["value"], "openai")
        self.assertFalse(by_var["AGY_LLM_GATEWAY_WIRE_PROTOCOL"]["redacted"])
        self.assertEqual(by_var["GOOGLE_GEMINI_BASE_URL"]["value"], "https://legacy.example.com")
        self.assertEqual(by_var["GOOGLE_GEMINI_BASE_URL"]["scope"], "legacy")
        custom = by_var["AGY_LLM_GATEWAY_CUSTOM_FLAG"]
        self.assertEqual(len(custom["value"]), 97)
        self.assertTrue(custom["value"].endswith("…"))
        self.assertIn("自定义", custom["impact"])
        self.assertIn("unset AGY_LLM_GATEWAY_URL", by_var["AGY_LLM_GATEWAY_URL"]["advice"])
        blob = json.dumps(res, ensure_ascii=False)
        for secret in ("user:pass", "pass@", "key=abc", "sk-super-secret", "topsecret",
                       "AIza-secret-key"):
            self.assertNotIn(secret, blob)
        self.assertTrue(any("会压过 agy 配置" in h for h in res["hints"]))

    def test_shell_files_detected_with_line_numbers_and_no_secret_leak(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            bashrc = home / ".bashrc"
            bashrc.write_text("\n".join([
                "# export AGY_LLM_GATEWAY_URL=https://ignored.example",
                'export AGY_LLM_GATEWAY_URL="https://u:p@env.example/v1"',
                "export GEMINI_API_KEY=AIza-rc-secret",
                "AGY_LLM_GATEWAY_TIER_PRO=5",
                "PATH=/usr/bin",
                "export HTTPS_PROXY=http://127.0.0.1:7890",
                "",
            ]), "utf-8")
            zshrc = home / ".zshrc"
            zshrc.write_text("export AGY_LLM_GATEWAY_WIRE_PROTOCOL=openai\n", "utf-8")
            fish = home / ".config" / "fish" / "config.fish"
            fish.parent.mkdir(parents=True)
            fish.write_text("set -gx AGY_LLM_GATEWAY_URL https://fish.example/v1\n", "utf-8")
            envd = home / ".config" / "environment.d" / "10-agy.conf"
            envd.parent.mkdir(parents=True)
            envd.write_text("GOOGLE_GEMINI_BASE_URL=https://envd.example\n", "utf-8")

            res = envcheck.check_env(env={}, files=[bashrc, zshrc, fish, envd], home=home)
            self.assertEqual(res["files_scanned"], 4)
            self.assertEqual([c["var"] for c in res["conflicts"]], [
                "AGY_LLM_GATEWAY_URL", "AGY_LLM_GATEWAY_WIRE_PROTOCOL",
                "AGY_LLM_GATEWAY_TIER_PRO", "GEMINI_API_KEY", "GOOGLE_GEMINI_BASE_URL",
            ])
            by_var = {c["var"]: c for c in res["conflicts"]}
            url = by_var["AGY_LLM_GATEWAY_URL"]
            self.assertFalse(url["in_process"])
            self.assertEqual([(f["path"], f["line"]) for f in url["files"]],
                             [("~/.bashrc", 2), ("~/.config/fish/config.fish", 1)])
            self.assertEqual(url["value"], "https://env.example/v1")
            self.assertIn("https://fish.example/v1", url["files"][1]["excerpt"])
            self.assertTrue(any("~/.bashrc 第 2 行" in a for a in url["advice"]))
            self.assertTrue(any("config.fish 第 1 行" in a for a in url["advice"]))
            key = by_var["GEMINI_API_KEY"]
            masked = "[已脱敏 · %d 字符]" % len("AIza-rc-secret")
            self.assertEqual(key["value"], masked)
            self.assertEqual(key["files"][0]["excerpt"], "export GEMINI_API_KEY=" + masked)
            self.assertEqual(by_var["AGY_LLM_GATEWAY_TIER_PRO"]["value"], "5")
            self.assertEqual(by_var["GOOGLE_GEMINI_BASE_URL"]["files"][0]["path"],
                             "~/.config/environment.d/10-agy.conf")
            blob = json.dumps(res, ensure_ascii=False)
            for secret in ("u:p", "AIza-rc-secret", "ignored.example"):
                self.assertNotIn(secret, blob)
            self.assertTrue(any("shell 启动文件" in h for h in res["hints"]))
            # 只读：文件一个字节都没改
            self.assertIn("u:p@env.example", bashrc.read_text("utf-8"))

    def test_default_shell_files_scanned_without_modifying(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            bashrc = home / ".bashrc"
            bashrc.write_text("export GEMINI_API_KEY=AIza-home-only\n", "utf-8")
            profile = home / ".profile"
            profile.write_text("export PATH=/usr/bin\n", "utf-8")
            fish = home / ".config" / "fish" / "config.fish"
            fish.parent.mkdir(parents=True)
            fish.write_text("set -gx AGY_LLM_GATEWAY_URL https://fish.example/v1\n", "utf-8")
            before = bashrc.read_bytes()
            files = envcheck.default_shell_files(home)
            self.assertIn(bashrc, files)
            self.assertIn(profile, files)
            self.assertIn(fish, files)
            with mock.patch.dict(os.environ, {}, clear=True):
                res = envcheck.check_env(home=home)
            by_var = {c["var"]: c for c in res["conflicts"]}
            self.assertEqual(set(by_var), {"GEMINI_API_KEY", "AGY_LLM_GATEWAY_URL"})
            self.assertEqual(by_var["GEMINI_API_KEY"]["files"][0]["path"], "~/.bashrc")
            self.assertEqual(by_var["AGY_LLM_GATEWAY_URL"]["files"][0]["path"],
                             "~/.config/fish/config.fish")
            self.assertEqual(bashrc.read_bytes(), before)

    def test_run_netcheck_embeds_env_report_and_hint(self):
        dns_ok = {"ok": True, "host": "x", "ips": ["1.2.3.4"], "ms": 1}
        env = {"AGY_LLM_GATEWAY_URL": "https://gw.example/v1",
               "AGY_LLM_GATEWAY_API_KEY": "sk-netcheck-secret"}
        with mock.patch.object(netcheck, "resolve_host", return_value=dns_ok), \
             mock.patch.object(netcheck, "scan_logs", return_value=FILES_LOGS):
            res = netcheck.run_netcheck(connect=False, env=env)
        self.assertTrue(res["ok"])
        self.assertFalse(res["env"]["ok"])
        self.assertEqual(res["env"]["files_scanned"], 0)   # 隔离环境不扫真实 ~/.bashrc
        self.assertEqual([c["var"] for c in res["env"]["conflicts"]],
                         ["AGY_LLM_GATEWAY_URL", "AGY_LLM_GATEWAY_API_KEY"])
        self.assertTrue(any("环境变量会压过 agy 配置" in h for h in res["hints"]))
        self.assertNotIn("sk-netcheck-secret", json.dumps(res, ensure_ascii=False))

    def test_cli_netcheck_prints_env_conflicts_without_secrets(self):
        report = envcheck.check_env(env={"GEMINI_API_KEY": "AIza-cli-secret"})
        fake = {"ok": True, "connect": False, "platform": "linux", "proxies": [],
                "dns": [], "endpoints": [],
                "logs": {"files_scanned": 0, "counts": {}, "recent": {}},
                "env": report, "hints": [], "ts": 1}
        buf = io.StringIO()
        with mock.patch.object(netcheck, "run_netcheck", return_value=fake):
            with redirect_stdout(buf):
                rc = cli.cmd_netcheck(SimpleNamespace(json=False, timeout=1, no_connect=True))
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("环境变量覆盖", out)
        self.assertIn("GEMINI_API_KEY", out)
        self.assertIn("[已脱敏", out)
        self.assertNotIn("AIza-cli-secret", out)

        ok_fake = dict(fake, env=envcheck.check_env(env={}))
        buf = io.StringIO()
        with mock.patch.object(netcheck, "run_netcheck", return_value=ok_fake):
            with redirect_stdout(buf):
                rc = cli.cmd_netcheck(SimpleNamespace(json=False, timeout=1, no_connect=True))
        self.assertEqual(rc, 0)
        self.assertIn("未发现会压过 agy 配置", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
