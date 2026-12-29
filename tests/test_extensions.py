#!/usr/bin/env python3
"""v1.7.0 扩展管理：MCP 服务器与全局提示词的可逆同步、备份与接口回归。"""
from __future__ import annotations

import http.client
import http.server
import json
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402
from agykeep import extensions, state  # noqa: E402

PATH_NAMES = ("CONFIG_DIR", "STORE_PATH", "LOCK_PATH", "BACKUP_DIR", "GEMINI_DIR",
              "SHARED_CONFIG", "CLI_DIR", "LIVE_TOKEN")
TOKEN = "test-token-ext"


class ExtensionsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = {name: getattr(state, name) for name in PATH_NAMES}
        state.CONFIG_DIR = root / "cfg"
        state.STORE_PATH = state.CONFIG_DIR / "accounts.json"
        state.LOCK_PATH = state.CONFIG_DIR / "lock"
        state.BACKUP_DIR = state.CONFIG_DIR / "backups"
        state.GEMINI_DIR = root / ".gemini"
        state.SHARED_CONFIG = state.GEMINI_DIR / "config"
        state.CLI_DIR = state.GEMINI_DIR / "antigravity-cli"
        state.LIVE_TOKEN = state.CLI_DIR / state.LEGACY_TOKEN_NAME
        for path in (state.CONFIG_DIR, state.SHARED_CONFIG, state.CLI_DIR):
            path.mkdir(parents=True, exist_ok=True)
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(state, name, value)
        state._STORE_CACHE = None
        state._STORE_MTIME_NS = -1
        self.tmp.cleanup()

    def live_path(self) -> Path:
        return state.SHARED_CONFIG / "mcp_config.json"

    def target_path(self) -> Path:
        return state.SHARED_CONFIG / "AGENTS.md"

    def write_live(self, doc):
        self.live_path().write_text(json.dumps(doc), "utf-8")

    def read_live(self) -> dict:
        return json.loads(self.live_path().read_text("utf-8"))


class McpLibraryTest(ExtensionsBase):
    def test_empty_payload_creates_no_files(self):
        data = extensions.extensions_payload()
        self.assertTrue(data["ok"])
        self.assertEqual(data["library_error"], "")
        self.assertEqual(data["mcp"]["servers"], [])
        self.assertEqual(data["mcp"]["unmanaged"], [])
        self.assertEqual(data["mcp"]["error"], "")
        self.assertEqual(data["mcp"]["path"], str(self.live_path()))
        self.assertEqual(data["prompts"]["items"], [])
        self.assertIsNone(data["prompts"]["active_id"])
        self.assertEqual(data["prompts"]["target_path"], str(self.target_path()))
        self.assertFalse(extensions.library_path().exists())
        self.assertFalse(self.live_path().exists())

    def test_mcp_validation(self):
        bad_configs = [
            "not-a-dict",
            {},
            {"command": ""},
            {"command": "npx", "url": "https://example.com/mcp"},
            {"command": "npx", "args": "not-a-list"},
            {"command": "npx", "args": [1]},
            {"command": "npx", "env": {"A": 1}},
            {"command": "npx", "env": {"A=B": "x"}},
            {"url": "ftp://example.com/mcp"},
            {"url": "https://example.com/sse"},
            {"url": "https://example.com/mcp", "headers": {"X": "a\nb"}},
            {"url": "https://example.com/mcp", "headers": {"X": 1}},
        ]
        for cfg in bad_configs:
            with self.subTest(cfg=cfg), self.assertRaises(extensions.ExtensionError):
                extensions.clean_mcp_config(cfg)
        for bad_name in ("", "bad name", "-x", "a" * 65, "中文"):
            with self.subTest(name=bad_name), self.assertRaises(extensions.ExtensionError):
                extensions.mcp_save(bad_name, {"command": "npx"}, True)
        with self.assertRaises(extensions.ExtensionError):
            extensions.mcp_save("ok", {"command": "npx"}, "yes")

        stdio = extensions.clean_mcp_config({
            "command": " uvx ", "args": ["mcp-server-fetch"], "env": {"TOKEN": "v=1"},
            "disabled": True, "type": "stdio", "timeout": 30,
        })
        self.assertEqual(stdio["command"], "uvx")
        self.assertEqual(stdio["args"], ["mcp-server-fetch"])
        self.assertEqual(stdio["env"], {"TOKEN": "v=1"})
        self.assertNotIn("disabled", stdio)
        self.assertNotIn("type", stdio)
        self.assertEqual(stdio["timeout"], 30)   # 未知字段原样保留

        http = extensions.clean_mcp_config({
            "serverUrl": "https://example.com/mcp", "headers": {"Authorization": "Bearer x"},
            "disabled": False,
        })
        self.assertEqual(http, {"url": "https://example.com/mcp",
                                "headers": {"Authorization": "Bearer x"}})

    def test_mcp_save_writes_live_preserves_other_content_and_backs_up(self):
        self.write_live({
            "mcpServers": {"manual": {"command": "run-me", "disabled": False}},
            "plugins": {"keep": True},
        })
        before = self.live_path().read_bytes()
        res = extensions.mcp_save("fetch", {"command": "uvx", "args": ["mcp-server-fetch"],
                                            "disabled": True}, True)
        self.assertTrue(res["created"])
        self.assertTrue(res["enabled"])
        live = self.read_live()
        self.assertEqual(live["plugins"], {"keep": True})
        self.assertEqual(live["mcpServers"]["manual"], {"command": "run-me", "disabled": False})
        self.assertEqual(live["mcpServers"]["fetch"],
                         {"command": "uvx", "args": ["mcp-server-fetch"], "disabled": False})
        self.assertEqual(stat.S_IMODE(extensions.library_path().stat().st_mode), 0o600)
        backups = sorted(extensions.extension_backup_dir().glob("mcp_config-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), before)

        payload = extensions.extensions_payload()["mcp"]
        self.assertEqual(len(payload["servers"]), 1)
        srv = payload["servers"][0]
        self.assertEqual(srv["name"], "fetch")
        self.assertFalse(srv["live_diff"])
        self.assertTrue(srv["live_present"])
        self.assertTrue(srv["live_enabled"])
        self.assertEqual([u["name"] for u in payload["unmanaged"]], ["manual"])

        # 更新：保留原 enabled 与 created_at；未知字段也可保存
        res2 = extensions.mcp_save("fetch", {"url": "https://example.com/mcp", "timeout": 5}, None)
        self.assertFalse(res2["created"])
        self.assertTrue(res2["enabled"])
        self.assertEqual(self.read_live()["mcpServers"]["fetch"],
                         {"url": "https://example.com/mcp", "timeout": 5, "disabled": False})

    def test_mcp_toggle_and_delete(self):
        self.write_live({"mcpServers": {"manual": {"command": "x"}}})
        extensions.mcp_save("api", {"url": "https://example.com/mcp"}, True)
        extensions.mcp_toggle("api", False)
        live = self.read_live()
        self.assertEqual(live["mcpServers"]["api"]["disabled"], True)
        self.assertIn("api", live["mcpServers"])         # 关闭保留条目，与 agy mcp disable 一致
        srv = extensions.extensions_payload()["mcp"]["servers"][0]
        self.assertFalse(srv["enabled"])
        self.assertFalse(srv["live_enabled"])
        self.assertFalse(srv["live_diff"])

        extensions.mcp_toggle("api", True)
        self.assertEqual(self.read_live()["mcpServers"]["api"]["disabled"], False)

        extensions.mcp_delete("api")
        live = self.read_live()
        self.assertNotIn("api", live["mcpServers"])
        self.assertIn("manual", live["mcpServers"])
        self.assertEqual(extensions.extensions_payload()["mcp"]["servers"], [])
        for fn in (lambda: extensions.mcp_toggle("api", True),
                   lambda: extensions.mcp_delete("api")):
            with self.assertRaises(extensions.ExtensionError):
                fn()

    def test_mcp_import_unmanaged_and_existing(self):
        self.write_live({"mcpServers": {
            "a": {"command": "npx", "args": ["a"], "disabled": False},
            "b": {"url": "https://example.com/mcp", "disabled": True},
        }})
        before = self.live_path().read_bytes()
        res = extensions.mcp_import(["a", "b", "missing"])
        self.assertEqual(res["imported"], ["a", "b"])
        self.assertEqual(res["skipped"], ["missing"])
        self.assertEqual(self.live_path().read_bytes(), before)   # 导入不改原生文件
        lib = extensions.load_library()
        self.assertTrue(lib["mcp"]["servers"]["a"]["enabled"])
        self.assertFalse(lib["mcp"]["servers"]["b"]["enabled"])
        payload = extensions.extensions_payload()["mcp"]
        self.assertEqual(payload["unmanaged"], [])
        self.assertTrue(all(not s["live_diff"] for s in payload["servers"]))

        # 同名再导入：只同步启用状态，配置以库为准，不重写原生文件
        extensions.mcp_save("a", {"command": "npx", "args": ["custom"]}, True)
        live = self.read_live()
        live["mcpServers"]["a"]["disabled"] = True
        self.write_live(live)
        before = self.live_path().read_bytes()
        extensions.mcp_import(["a"])
        self.assertEqual(self.live_path().read_bytes(), before)
        lib = extensions.load_library()
        self.assertFalse(lib["mcp"]["servers"]["a"]["enabled"])
        self.assertEqual(lib["mcp"]["servers"]["a"]["config"]["args"], ["custom"])

        with self.assertRaises(extensions.ExtensionError):
            extensions.mcp_import("a")

    def test_mcp_sync_and_corrupt_live_file(self):
        extensions.mcp_save("srv", {"command": "npx", "args": ["x"]}, True)
        self.write_live({"mcpServers": {"manual": {"command": "keep"}}})
        payload = extensions.extensions_payload()["mcp"]
        self.assertTrue(payload["servers"][0]["live_diff"])
        res = extensions.mcp_sync()
        self.assertTrue(res["changed"])
        live = self.read_live()
        self.assertEqual(live["mcpServers"]["srv"],
                         {"command": "npx", "args": ["x"], "disabled": False})
        self.assertIn("manual", live["mcpServers"])
        self.assertFalse(extensions.mcp_sync()["changed"])

        self.live_path().write_text("{broken json", "utf-8")
        before = self.live_path().read_bytes()
        payload = extensions.extensions_payload()["mcp"]
        self.assertIn("不是合法 JSON", payload["error"])
        for call in (lambda: extensions.mcp_save("srv2", {"command": "npx"}, True),
                     lambda: extensions.mcp_toggle("srv", False),
                     lambda: extensions.mcp_delete("srv"),
                     lambda: extensions.mcp_sync()):
            with self.assertRaises(extensions.ExtensionError):
                call()
        self.assertEqual(self.live_path().read_bytes(), before)   # 不覆盖损坏文件

    def test_mcp_rollback_when_library_save_fails(self):
        extensions.mcp_save("srv", {"command": "npx"}, True)
        live_before = self.live_path().read_bytes()
        lib_before = extensions.library_path().read_bytes()
        with mock.patch.object(extensions, "save_library", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                extensions.mcp_save("srv2", {"command": "other"}, True)
        self.assertEqual(self.live_path().read_bytes(), live_before)
        self.assertEqual(extensions.library_path().read_bytes(), lib_before)

    def test_corrupt_library_is_reported_not_overwritten(self):
        extensions.library_path().write_text("{not json", "utf-8")
        data = extensions.extensions_payload()
        self.assertIn("extensions.json 损坏", data["library_error"])
        with self.assertRaises(extensions.ExtensionError):
            extensions.mcp_save("srv", {"command": "npx"}, True)
        self.assertEqual(extensions.library_path().read_text("utf-8"), "{not json")


class PromptLibraryTest(ExtensionsBase):
    def test_prompt_validation_and_crud(self):
        for args in ((None, "", "", "text"), (None, "  ", "", "text"), (None, "A", "", "  \n "),
                     (None, "A", "", "x" * 100_001), (None, "A\nB", "", "text"),
                     (None, "A", "d" * 201, "text")):
            with self.subTest(args=args[:3]), self.assertRaises(extensions.ExtensionError):
                extensions.prompt_save(*args)
        created = extensions.prompt_save(None, "审查", "代码审查预设", "# 角色\n审查代码")
        pid = created["id"]
        self.assertTrue(created["created"])
        payload = extensions.prompts_payload(extensions.load_library())
        self.assertEqual(len(payload["items"]), 1)
        item = payload["items"][0]
        self.assertEqual(item["name"], "审查")
        self.assertEqual(item["content"], "# 角色\n审查代码")
        self.assertFalse(item["active"])
        self.assertFalse(item["over_limit"])

        updated = extensions.prompt_save(pid, "审查 2", "新说明", "# 更新")
        self.assertFalse(updated["created"])
        self.assertEqual(extensions.load_library()["prompts"]["items"][0]["content"], "# 更新")
        with self.assertRaises(extensions.ExtensionError):
            extensions.prompt_save("p000000000000", "x", "", "text")
        extensions.prompt_delete(pid)
        self.assertEqual(extensions.load_library()["prompts"]["items"], [])
        with self.assertRaises(extensions.ExtensionError):
            extensions.prompt_delete(pid)

    def test_enable_captures_raw_content_and_disable_restores(self):
        self.target_path().write_text("用户手写规则", "utf-8")
        pid = extensions.prompt_save(None, "A", "", "# A")["id"]
        extensions.prompt_enable(pid)
        self.assertEqual(self.target_path().read_text("utf-8"), "# A")
        lib = extensions.load_library()
        self.assertEqual(lib["prompts"]["active_id"], pid)
        self.assertEqual(lib["prompts"]["baseline"], {"existed": True, "content": "用户手写规则"})
        names = [it["name"] for it in lib["prompts"]["items"]]
        self.assertEqual(names, ["A", "原始提示词"])
        raw_item = lib["prompts"]["items"][1]
        self.assertEqual(raw_item["content"], "用户手写规则")
        backups = sorted(extensions.extension_backup_dir().glob("prompt_target-*.md"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text("utf-8"), "用户手写规则")

        payload = extensions.prompts_payload(extensions.load_library())
        self.assertTrue(payload["file_matches_active"])
        self.assertTrue(payload["baseline_saved"])
        self.assertEqual(payload["target_bytes"], len("# A".encode("utf-8")))

        extensions.prompt_disable()
        self.assertEqual(self.target_path().read_text("utf-8"), "用户手写规则")
        lib = extensions.load_library()
        self.assertIsNone(lib["prompts"]["active_id"])
        self.assertIsNone(lib["prompts"]["baseline"])
        self.assertEqual([it["name"] for it in lib["prompts"]["items"]], ["A", "原始提示词"])

        # 再次启用不会重复创建「原始提示词」，停用仍恢复手写内容
        extensions.prompt_enable(pid)
        self.assertEqual(len(extensions.load_library()["prompts"]["items"]), 2)
        extensions.prompt_disable()
        self.assertEqual(self.target_path().read_text("utf-8"), "用户手写规则")

    def test_enable_without_file_creates_and_disable_deletes(self):
        pid = extensions.prompt_save(None, "A", "", "# A")["id"]
        extensions.prompt_enable(pid)
        self.assertTrue(self.target_path().is_file())
        lib = extensions.load_library()
        self.assertEqual(lib["prompts"]["baseline"], {"existed": False, "content": ""})
        extensions.prompt_disable()
        self.assertFalse(self.target_path().exists())

    def test_single_active_external_edit_synced_and_active_save_rewrites(self):
        a = extensions.prompt_save(None, "A", "", "# A")["id"]
        b = extensions.prompt_save(None, "B", "", "# B")["id"]
        extensions.prompt_enable(a)
        with self.assertRaises(extensions.ExtensionError):
            extensions.prompt_delete(a)                 # 启用中不可删

        # 外部编辑器改动启用中的文件 → 打开页面/读取时收回 A，不丢改动
        self.target_path().write_text("# A 外部修订", "utf-8")
        payload = extensions.prompts_payload(extensions.load_library())
        self.assertTrue(payload["file_matches_active"])
        item_a = next(it for it in payload["items"] if it["id"] == a)
        self.assertEqual(item_a["content"], "# A 外部修订")

        # 切到 B：A 保留修订，目标文件写 B
        extensions.prompt_enable(b)
        self.assertEqual(self.target_path().read_text("utf-8"), "# B")
        lib = extensions.load_library()
        self.assertEqual(lib["prompts"]["active_id"], b)
        self.assertEqual(next(it for it in lib["prompts"]["items"] if it["id"] == a)["content"],
                         "# A 外部修订")
        # 再次启用 B 时把外部改过的 B 收回；停用后恢复首次启用前的空文件基线
        self.target_path().write_text("# B 外部修订", "utf-8")
        extensions.prompt_enable(a)
        lib = extensions.load_library()
        self.assertEqual(next(it for it in lib["prompts"]["items"] if it["id"] == b)["content"],
                         "# B 外部修订")
        self.assertEqual(self.target_path().read_text("utf-8"), "# A 外部修订")
        extensions.prompt_disable()
        self.assertFalse(self.target_path().exists())   # 首次启用前不存在 → 删除

    def test_save_active_prompt_overwrites_target(self):
        pid = extensions.prompt_save(None, "A", "", "# A")["id"]
        extensions.prompt_enable(pid)
        res = extensions.prompt_save(pid, "A2", "", "# A v2")
        self.assertTrue(res["active"])
        self.assertEqual(self.target_path().read_text("utf-8"), "# A v2")
        self.assertEqual(extensions.load_library()["prompts"]["items"][0]["content"], "# A v2")

    def test_other_rules_import_and_over_limit(self):
        (state.SHARED_CONFIG / "GEMINI.md").write_text("已有全局规则", "utf-8")
        (state.SHARED_CONFIG / "AGENTS.md").write_text("", "utf-8")
        (state.GEMINI_DIR / "GEMINI.md").write_text("", "utf-8")
        payload = extensions.prompts_payload(extensions.load_library())
        self.assertEqual([r["name"] for r in payload["other_rules"]], ["GEMINI.md"])
        self.assertEqual(payload["other_rules"][0]["path"], str(state.SHARED_CONFIG / "GEMINI.md"))
        with self.assertRaises(extensions.ExtensionError):
            extensions.prompt_import()                  # 空文件不能导入

        self.target_path().write_text("# 当前文件内容", "utf-8")
        imported = extensions.prompt_import()
        self.assertTrue(imported["created"])
        lib = extensions.load_library()
        self.assertEqual(lib["prompts"]["items"][0]["content"], "# 当前文件内容")
        self.assertIn("AGENTS.md", lib["prompts"]["items"][0]["name"])
        self.assertEqual(self.target_path().read_text("utf-8"), "# 当前文件内容")

        extensions.prompt_save(None, "Big", "", "x" * 25_000)
        items = extensions.prompts_payload(extensions.load_library())["items"]
        big = next(it for it in items if it["name"] == "Big")
        self.assertTrue(big["over_limit"])
        self.assertEqual(big["bytes"], 25_000)

    def test_prompt_rollback_when_library_save_fails(self):
        self.target_path().write_text("原始内容", "utf-8")
        pid = extensions.prompt_save(None, "A", "", "# A")["id"]
        lib_before = extensions.library_path().read_bytes()
        with mock.patch.object(extensions, "save_library", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                extensions.prompt_enable(pid)
        self.assertEqual(self.target_path().read_text("utf-8"), "原始内容")
        self.assertEqual(extensions.library_path().read_bytes(), lib_before)


class ExtensionsApiTest(ExtensionsBase):
    def setUp(self):
        super().setUp()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), agy.UIHandler)
        self.srv.agy_token = TOKEN
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def request(self, method: str, path: str, payload: dict | None = None,
                token: str | None = TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {}
            if token is not None:
                headers[agy.TOKEN_HEADER] = token
            body = None
            if payload is not None:
                body = json.dumps(payload)
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, json.loads(raw or b"{}")
        finally:
            conn.close()

    def test_extensions_endpoints_and_token_guard(self):
        status, _ = self.request("GET", "/api/extensions", token=None)
        self.assertEqual(status, 401)
        status, data = self.request("GET", "/api/extensions")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertIn("mcp", data)
        self.assertIn("prompts", data)

        status, data = self.request("POST", "/api/extensions/mcp", {
            "action": "save", "name": "fetch",
            "config": {"command": "uvx", "args": ["mcp-server-fetch"]}, "enabled": True,
        })
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        status, data = self.request("GET", "/api/extensions")
        self.assertEqual(data["mcp"]["servers"][0]["name"], "fetch")
        self.assertEqual(self.read_live()["mcpServers"]["fetch"]["disabled"], False)

        status, data = self.request("POST", "/api/extensions/mcp", {
            "action": "save", "name": "bad name", "config": {"command": "x"},
        })
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertIn("名称", data["error"])
        status, data = self.request("POST", "/api/extensions/mcp", {"action": "nope"})
        self.assertEqual(status, 400)
        self.assertIn("未知操作", data["error"])

        status, data = self.request("POST", "/api/extensions/prompts", {
            "action": "save", "name": "A", "description": "", "content": "# A",
        })
        self.assertEqual(status, 200)
        pid = data["id"]
        status, data = self.request("POST", "/api/extensions/prompts", {"action": "enable", "id": pid})
        self.assertEqual(status, 200)
        self.assertEqual(self.target_path().read_text("utf-8"), "# A")
        status, data = self.request("POST", "/api/extensions/prompts", {"action": "delete", "id": pid})
        self.assertEqual(status, 400)
        self.assertIn("先停用", data["error"])
        status, data = self.request("POST", "/api/extensions/prompts", {"action": "disable"})
        self.assertEqual(status, 200)
        self.assertFalse(self.target_path().exists())
        status, data = self.request("POST", "/api/extensions/prompts", {"action": "delete", "id": pid})
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
