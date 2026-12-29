#!/usr/bin/env python3
"""会话阅读器（conversations/<id>.db protobuf 解析）的回归测试，不访问网络。"""
from __future__ import annotations
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402

CID = "11111111-2222-3333-4444-555555555555"


def _varint(n: int) -> bytes:
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            out += bytes([b])
            return out


def pb(field: int, value) -> bytes:
    """编码一个 protobuf 字段（string/bytes → wt=2，int → wt=0）。"""
    if isinstance(value, int):
        return _varint(field << 3) + _varint(value)
    if isinstance(value, str):
        value = value.encode("utf-8")
    return _varint((field << 3) | 2) + _varint(len(value)) + value


def step_ts(sec: int, nano: int = 0) -> bytes:
    return pb(5, pb(1, pb(1, sec) + pb(2, nano)))


def user_payload(text: str) -> bytes:
    return step_ts(1795500000) + pb(19, pb(2, text))


def assistant_payload(text: str, tool: str = "", command: str = "") -> bytes:
    inner = pb(1, text)
    if tool:
        inner += pb(7, pb(2, tool) + pb(3, command))
    return step_ts(1795500001) + pb(20, inner)


def tool_result_payload(text: str, tool: str = "run_command") -> bytes:
    return step_ts(1795500002) + pb(5, pb(4, pb(2, tool))) + pb(140, pb(2, pb(1, text)))


def error_payload(text: str) -> bytes:
    return step_ts(1795500003) + pb(24, text)


class ConversationReaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "conversations"
        self.dir.mkdir(parents=True)
        self._saved = (agy.CONVERSATION_DB, agy._agy_conv_dirs)
        agy.CONVERSATION_DB = Path(self.tmp.name) / "summaries.db"  # 不存在 → 摘要为空
        agy._agy_conv_dirs = lambda: [str(self.dir)]
        self._make_db()

    def tearDown(self):
        agy.CONVERSATION_DB, agy._agy_conv_dirs = self._saved
        self.tmp.cleanup()

    def _make_db(self):
        db = self.dir / (CID + ".db")
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE steps (idx integer PRIMARY KEY, step_type integer, status integer, "
                    "metadata blob, error_details blob, step_payload blob, step_format integer)")
        rows = [
            (0, 14, user_payload("你好，看看工作区")),
            (1, 15, assistant_payload("先看看目录", tool="run_command", command='{"CommandLine":"ls"}')),
            (2, 132, tool_result_payload("Command output: a.txt b.txt")),
            (3, 15, assistant_payload("有两个文件")),
            (4, 17, error_payload("API error: quota")),
            (5, 101, b"\x08\x01"),  # 系统提醒，应忽略
        ]
        for idx, stype, payload in rows:
            con.execute("INSERT INTO steps (idx, step_type, status, metadata, step_payload, step_format) "
                        "VALUES (?, ?, 3, NULL, ?, 0)", (idx, stype, payload))
        con.commit()
        con.close()

    def test_parse_single_steps(self):
        cases = [
            (14, user_payload("hi"), "user", "hi"),
            (15, assistant_payload("答案"), "assistant", "答案"),
            (132, tool_result_payload("out"), "tool", "out"),
            (17, error_payload("boom"), "error", "boom"),
        ]
        for stype, payload, role, text in cases:
            item = agy._parse_conv_step(0, stype, payload)
            self.assertIsNotNone(item, stype)
            self.assertEqual(item["role"], role)
            self.assertEqual(item["text"], text)
            self.assertGreater(item["ts"], 0)

    def test_tool_fields(self):
        item = agy._parse_conv_step(1, 15, assistant_payload("去看", tool="run_command", command='{"CommandLine":"ls"}'))
        self.assertEqual(item["tool"], "run_command")
        self.assertIn("CommandLine", item["command"])

    def test_read_conversation_order_and_roles(self):
        data = agy.read_conversation(CID, limit=50)
        self.assertTrue(data["ok"], data)
        self.assertEqual([m["role"] for m in data["messages"]],
                         ["user", "assistant", "tool", "assistant", "error"])
        self.assertEqual(data["messages"][0]["text"], "你好，看看工作区")
        self.assertFalse(data["has_more"])
        self.assertEqual(data["steps_total"], 6)
        self.assertEqual(data["title"], "(无标题)")

    def test_read_conversation_pagination(self):
        full = agy.read_conversation(CID, limit=50)["messages"]
        newest = agy.read_conversation(CID, limit=10)
        self.assertEqual(newest["messages"], full)
        older = agy.read_conversation(CID, before=full[0]["idx"], limit=10)
        # before 指向第一条（idx 0）之前 → 没有更早的消息
        self.assertEqual(older["messages"], [])

    def test_has_more_ignores_older_non_message_steps(self):
        cid = "44444444-4444-4444-8444-444444444444"
        db = self.dir / (cid + ".db")
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE steps (idx integer PRIMARY KEY, step_type integer, status integer, "
                    "metadata blob, error_details blob, step_payload blob, step_format integer)")
        # 系统步骤与空 payload 的生成步骤都不算更早的消息
        con.execute("INSERT INTO steps VALUES (0, 101, 3, NULL, NULL, ?, 0)", (b"\x08\x01",))
        con.execute("INSERT INTO steps VALUES (5, 15, 3, ?, NULL, NULL, 0)", (b"\x08\x01",))
        con.execute("INSERT INTO steps VALUES (10, 14, 3, NULL, NULL, ?, 0)", (user_payload("only"),))
        con.commit()
        con.close()
        data = agy.read_conversation(cid, limit=10)
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["messages"]), 1)
        self.assertFalse(data["has_more"])
        self.assertEqual(data["next_before"], 10)

    def test_bad_ids_rejected(self):
        self.assertIsNone(agy.conversation_db_path("../../etc/passwd"))
        self.assertIsNone(agy.conversation_db_path("not-a-uuid"))
        self.assertFalse(agy.read_conversation("no-such-db")["ok"])

    def test_dur_text(self):
        self.assertEqual(agy._dur_text(30), "30 秒")
        self.assertEqual(agy._dur_text(125), "2 分钟")
        self.assertEqual(agy._dur_text(3725), "1 小时 2 分")
        self.assertEqual(agy._dur_text(90000), "25 小时 0 分")
        self.assertEqual(agy._dur_text(200000), "2 天 7 小时")

    def test_failed_and_changed_files_parsing(self):
        # 失败工具结果：status=7 + error_details / .31.2 错误文本；编辑工具提取 Path / diff 路径
        err = pb(2, "process exited with code 1")
        payload = step_ts(1795500002) + pb(5, pb(4, pb(2, "run_command"))) + pb(31, pb(2, "boom"))
        item = agy._parse_conv_step(2, 132, payload, status=7, error_details=err)
        self.assertTrue(item["failed"])
        self.assertEqual(item["text"], "boom")
        # error_details 兜底
        payload2 = step_ts(1795500002) + pb(5, pb(4, pb(2, "run_command")))
        item2 = agy._parse_conv_step(2, 132, payload2, status=7, error_details=pb(2, "killed"))
        self.assertTrue(item2["failed"])
        self.assertEqual(item2["text"], "killed")

        edit_cmd = json.dumps({"Path": "/repo/src/a.py", "Target": "x", "Replacement": "y", "Edits": []})
        assistant = agy._parse_conv_step(
            3, 15, assistant_payload("改一下", tool="edit_file", command=edit_cmd))
        self.assertEqual(assistant["files"], ["/repo/src/a.py"])
        write_cmd = json.dumps({"Path": "/repo/src/b.py", "Content": "x", "Overwrite": True})
        assistant2 = agy._parse_conv_step(
            4, 15, assistant_payload("", tool="write_file", command=write_cmd))
        self.assertEqual(assistant2["files"], ["/repo/src/b.py"])
        # read_file 不是改动工具
        read_cmd = json.dumps({"Path": "/repo/src/a.py", "StartLine": 1})
        assistant3 = agy._parse_conv_step(
            5, 15, assistant_payload("", tool="read_file", command=read_cmd))
        self.assertNotIn("files", assistant3)
        # apply_patch 从补丁头提取
        patch = "*** Begin Patch\n*** Update File: /repo/x.py\n@@\n-a\n+b\n*** Add File: /repo/y.py\n+z\n*** End Patch"
        assistant4 = agy._parse_conv_step(
            6, 15, assistant_payload("", tool="apply_patch", command=patch))
        self.assertEqual(assistant4["files"], ["/repo/x.py", "/repo/y.py"])
        # 用户错误步骤始终标记失败
        err_step = agy._parse_conv_step(7, 17, error_payload("quota"))
        self.assertTrue(err_step["failed"])

    def _make_rich_db(self):
        db = self.dir / "22222222-2222-4222-8222-222222222222.db"
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE steps (idx integer PRIMARY KEY, step_type integer, status integer, "
                    "metadata blob, error_details blob, step_payload blob, step_format integer)")
        edit_cmd = json.dumps({"Path": "/repo/a.py", "Target": "x", "Replacement": "y"})
        rows = [
            (0, 14, 3, None, user_payload("Fix parser bug")),
            (1, 15, 3, None, assistant_payload("Editing", tool="edit_file", command=edit_cmd)),
            (2, 132, 3, None, tool_result_payload("ok", "edit_file")),
            (3, 15, 3, None, assistant_payload("Running tests", tool="run_command",
                                               command='{"CommandLine":"pytest"}')),
            (4, 132, 7, pb(2, "failed"), tool_result_payload("FAILED", "run_command")),
            (5, 15, 3, None, assistant_payload("Done")),
            (6, 14, 3, None, user_payload("Second question")),
            (7, 15, 3, None, assistant_payload("Answer 2")),
        ]
        for idx, stype, status, err, payload in rows:
            con.execute("INSERT INTO steps VALUES (?,?,?,?,?,?,0)",
                        (idx, stype, status, None, err, payload))
        con.commit()
        con.close()
        return "22222222-2222-4222-8222-222222222222"

    def test_group_rounds_summary(self):
        cid = self._make_rich_db()
        data = agy.read_conversation(cid, limit=50)
        rounds = agy.group_conversation_rounds(data["messages"])
        self.assertEqual(len(rounds), 2)
        r1, r2 = rounds
        self.assertEqual(r1["title"], "Fix parser bug")
        self.assertEqual(r1["messages"], 6)
        self.assertEqual(r1["tools"], 2)
        self.assertEqual(r1["changed_files"], 1)
        self.assertEqual(r1["files"], ["/repo/a.py"])
        self.assertEqual(r1["failed"], 1)
        self.assertEqual((r1["first"], r1["last"]), (0, 5))
        self.assertEqual(r2["title"], "Second question")
        self.assertEqual(r2["tools"], 0)
        self.assertEqual(r2["failed"], 0)
        self.assertEqual(r2["round"], 2)
        # 加载消息时失败标记与文件路径都保留
        self.assertTrue(data["messages"][4]["failed"])
        self.assertEqual(data["messages"][1]["files"], ["/repo/a.py"])

    def test_conversation_markdown(self):
        cid = self._make_rich_db()
        data = agy.read_conversation_all(cid)
        md = agy.conversation_markdown(data, lang="zh")
        self.assertIn("# (无标题)", md)
        self.assertIn("## 第 1 轮 · Fix parser bug", md)
        self.assertIn("## 第 2 轮 · Second question", md)
        self.assertIn("**改动文件**:", md)
        self.assertIn("`/repo/a.py`", md)
        self.assertIn("失败", md)
        self.assertIn("pytest", md)
        self.assertIn("agy --conversation " + cid, md)
        en = agy.conversation_markdown(data, lang="en")
        self.assertIn("# (Untitled)", en)
        self.assertIn("## Round 1 · Fix parser bug", en)
        self.assertIn("**Changed files**:", en)
        self.assertIn("failed", en)

    def test_read_conversation_all_paginates(self):
        cid = "33333333-3333-4333-8333-333333333333"
        db = self.dir / (cid + ".db")
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE steps (idx integer PRIMARY KEY, step_type integer, status integer, "
                    "metadata blob, error_details blob, step_payload blob, step_format integer)")
        for i in range(430):
            con.execute("INSERT INTO steps VALUES (?,?,?,?,?,?,0)",
                        (i, 14, 3, None, None, user_payload("q%d" % i)))
        con.commit()
        con.close()
        data = agy.read_conversation_all(cid)
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["messages"]), 430)
        self.assertEqual(data["messages"][0]["idx"], 0)
        self.assertEqual(data["messages"][-1]["idx"], 429)
        self.assertFalse(data["has_more"])
        self.assertFalse(data["truncated"])
        # max_messages 截断时标记 truncated 并保留最近消息
        cut = agy.read_conversation_all(cid, max_messages=100)
        self.assertEqual(len(cut["messages"]), 100)
        self.assertTrue(cut["truncated"])
        self.assertTrue(cut["has_more"])
        self.assertEqual(cut["messages"][-1]["idx"], 429)

    def test_list_conversations_includes_workspace(self):
        summaries = Path(self.tmp.name) / "summaries.db"
        con = sqlite3.connect(str(summaries))
        con.execute("CREATE TABLE conversation_summaries(conversation_id TEXT, title TEXT, preview TEXT, "
                    "step_count INTEGER, last_modified_time TEXT, workspace_uris TEXT)")
        con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?)",
                    (CID, "Workspace test", "", 4, "2026-12-30T00:00:00Z",
                     json.dumps(["file:///home/demo/projects/alpha"])))
        con.commit()
        con.close()
        agy.CONVERSATION_DB = summaries
        agy._CONV_CACHE.update({"ts": 0.0, "rows": []})
        rows = agy.list_conversations(10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["workspace"], "/home/demo/projects/alpha")

    def test_cli_conv_markdown(self):
        cid = self._make_rich_db()
        out = io.StringIO()
        args = SimpleNamespace(conversation=cid, limit=120, md=True, json=False)
        with contextlib.redirect_stdout(out):
            rc = agy.cmd_conv(args)
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("## 第 1 轮 · Fix parser bug", text)
        self.assertIn("`/repo/a.py`", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
