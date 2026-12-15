#!/usr/bin/env python3
"""Web UI 英文模式：拼接出来的状态/错误消息不能按短词条碎片替换成中英混排。

`trText` 是用 EN_TEXT 的子串替换做汉译英的（EN_KEYS 按长度倒序）。toast 里的消息
大多是「中文前缀 + 动态内容」拼出来的，只要某个完整前缀没进词表，就会被拆成
"SwitchFailed"、"已Switch到" 这类既非中文也非英文的结果。这里用 node 真跑一遍
10_utils.js 的 trText，锁定那些拼出来的消息。
"""
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UTILS = ROOT / "agykeep" / "web" / "js" / "10_utils.js"
ACTIONS = ROOT / "agykeep" / "web" / "js" / "80_actions.js"
sys.path.insert(0, str(ROOT))

HARNESS = textwrap.dedent("""\
    const fs = require('fs');
    const vm = require('vm');
    globalThis.document = {
      addEventListener() {}, removeEventListener() {}, querySelector() { return null; },
      querySelectorAll() { return []; },
      createTreeWalker() { return { nextNode() { return null; } }; },
      body: {}, documentElement: { lang: '' }, title: ''
    };
    globalThis.window = {
      addEventListener() {}, location: { hash: '', reload() {} },
      matchMedia() { return { matches: false, addEventListener() {} }; }
    };
    globalThis.localStorage = { getItem() { return null; }, setItem() {} };
    globalThis.MutationObserver = class { observe() {} disconnect() {} };
    globalThis.NodeFilter = { SHOW_TEXT: 4 };
    globalThis.location = { hash: '', reload() {} };
    const src = fs.readFileSync(process.argv[2], 'utf8');
    vm.runInThisContext(src + '\\n;globalThis.__t = { trText, setLang(l) { UI_LANG = l; } };',
                        { filename: '10_utils.js' });
    globalThis.__t.setLang('en');
    const samples = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
    console.log(JSON.stringify(samples.map(s => globalThis.__t.trText(s))));
""")


def translate(samples):
    """用 node 加载真正的 10_utils.js，返回 trText 的结果。"""
    with tempfile.TemporaryDirectory(prefix="agykeep-i18n-") as td:
        harness = Path(td) / "harness.js"
        harness.write_text(HARNESS, encoding="utf-8")
        data = Path(td) / "samples.json"
        data.write_text(json.dumps(samples, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(["node", str(harness), str(UTILS), str(data)],
                              check=True, capture_output=True, text=True)
    return json.loads(proc.stdout)


WARNING_HARNESS = textwrap.dedent("""\
    const fs = require('fs');
    const vm = require('vm');
    globalThis.document = {
      addEventListener() {}, removeEventListener() {}, querySelector() { return null; },
      querySelectorAll() { return []; },
      createTreeWalker() { return { nextNode() { return null; } }; },
      body: {}, documentElement: { lang: '' }, title: ''
    };
    globalThis.window = {
      addEventListener() {}, location: { hash: '', reload() {} },
      matchMedia() { return { matches: false, addEventListener() {} }; }
    };
    globalThis.localStorage = { getItem() { return null; }, setItem() {} };
    globalThis.MutationObserver = class { observe() {} disconnect() {} };
    globalThis.NodeFilter = { SHOW_TEXT: 4 };
    globalThis.location = { hash: '', reload() {} };
    vm.runInThisContext(fs.readFileSync(process.argv[2], 'utf8'), { filename: '10_utils.js' });
    vm.runInThisContext(fs.readFileSync(process.argv[3], 'utf8'), { filename: '80_actions.js' });
    const samples = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));
    const out = samples.map(([s, lang]) => {
      vm.runInThisContext("UI_LANG = '" + lang + "'");
      return localizeSwitchWarning(s);
    });
    console.log(JSON.stringify(out));
""")


def localize_warnings(samples):
    """用 node 加载真实的 10_utils.js + 80_actions.js，返回 warning 本地化结果。"""
    with tempfile.TemporaryDirectory(prefix="agykeep-i18n-") as td:
        harness = Path(td) / "warning_harness.js"
        harness.write_text(WARNING_HARNESS, encoding="utf-8")
        data = Path(td) / "samples.json"
        data.write_text(json.dumps(samples, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(["node", str(harness), str(UTILS), str(ACTIONS), str(data)],
                              check=True, capture_output=True, text=True)
    return json.loads(proc.stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ComposedMessageTranslationTest(unittest.TestCase):
    def test_composed_messages_are_complete_english(self):
        expected = {
            "保存失败：账号不存在": "Save failed: Account not found",
            "切换失败：未授权：令牌已失效（服务重启过），刷新页面即可":
                "Switch failed: Unauthorized: the token expired (the service restarted); refresh the page",
            "已切换到 a@b.com": "Switched to a@b.com",
            "已导出 3 个账号（含凭据）": "Exported 3  accounts (with credentials)",
            "已导出 3 个账号（不含凭据）": "Exported 3  accounts (without credentials)",
            "复制失败，请手动复制：x": "Copy failed, please copy manually: x",
            "导入完成：新增 2，更新 1，跳过 0，缺凭据 0":
                "Import complete: added 2, updated 1, skipped 0, missing credentials 0",
            "开终端失败：foo，已复制命令": "Failed to open a terminal: foo, command copied",
            "登录失败：账号不存在": "Login failed: Account not found",
            "检查失败：禁止跨站访问": "Check failed: Cross-site access denied",
            "整批额度刷新超过总时限":
                "Batch quota refresh exceeded the total time limit",
            "Refreshed 3 accounts, 4 failed: 整批额度刷新超过总时限":
                "Refreshed 3 accounts, 4 failed: Batch quota refresh exceeded the total time limit",
        }
        got = translate(list(expected))
        for (chinese, want), got_text in zip(expected.items(), got):
            self.assertEqual(got_text, want, chinese)

    def test_dynamic_switch_warnings_are_complete_english(self):
        old_session = ("还有 2 个 agy 会话在用旧账号，点右上「重启 agy 会话」后新账号才生效")
        keychain = "系统钥匙串里的凭据与目标账号不一致（文件已核对通过），agy 读文件不受影响"
        unavailable = "该账号上次检查显示不可用（free tier），仍按你的要求切换；若 agy 报错可切回其他账号"
        got = localize_warnings([
            [old_session, "en"],
            [keychain, "en"],
            [unavailable, "en"],
            [old_session + "；" + keychain, "en"],
            [old_session, "zh"],
        ])
        self.assertEqual(
            got[0],
            "2 agy session(s) are still using the old account; restart agy sessions (top right) "
            "for the new account to take effect")
        self.assertEqual(
            got[1],
            "The system keychain credential does not match the target account (the file check passed); "
            "agy reads the file, so this does not affect it")
        self.assertEqual(
            got[2],
            "This account was last checked as unavailable (free tier); switching anyway as requested. "
            "If agy reports an error, switch back to another account")
        self.assertEqual(got[3], got[0] + "; " + got[1])
        self.assertEqual(got[4], old_session)


if __name__ == "__main__":
    unittest.main()
