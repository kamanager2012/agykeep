#!/usr/bin/env python3
"""浅色主题静态契约：深色硬编码背景不得残留，输入框/开关/浮层改走主题变量。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "agykeep" / "web"


class LightThemeContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = (WEB / "style.css").read_text("utf-8")
        cls.js = "\n".join(p.read_text("utf-8") for p in sorted((WEB / "js").glob("*.js")))
        cls.src = cls.css + "\n" + cls.js

    def test_theme_variables_defined_for_both_themes(self):
        # 表单、开关、toast 都依赖这组变量；缺一个就会回退成透明/硬编码暗色
        self.assertIn("--input:#0d1119;", self.css)
        self.assertIn("--toggle-bg:#0d1119;", self.css)
        self.assertIn("--toast-bg:#20222b;", self.css)
        light = self.css.split('html[data-theme="light"]{', 1)[1].split("}", 1)[0]
        for needle in ("--input:#ffffff;", "--toggle-bg:#ffffff;", "--toast-bg:#ffffff;"):
            self.assertIn(needle, light)

    def test_no_hardcoded_dark_backgrounds_in_components_or_js(self):
        self.assertNotIn("background:#0d1119", self.css)
        self.assertNotIn("background:#20222b", self.css)
        self.assertNotIn("background:#0d1119", self.js)
        # 允许保留在 :root / light 变量定义里的原色值
        self.assertEqual(self.css.count("#0d1119"), 2)
        self.assertEqual(self.css.count("#20222b"), 1)

    def test_inputs_and_textarea_follow_theme(self):
        self.assertIn(".ta{", self.css)
        self.assertRegex(self.css, r"\.ta\{[^}]*background:var\(--input\)")
        self.assertRegex(self.css, r"\.prio input\{[^}]*background:var\(--input\)")
        self.assertIn(".conv-search input{flex:1;background:var(--input)", self.css)
        self.assertEqual(self.js.count("background:var(--input);color:var(--text)"), 6)

    def test_toggle_toast_and_code_use_theme_vars(self):
        self.assertRegex(self.css, r"\.toggle\{[^}]*background:var\(--toggle-bg\)")
        self.assertRegex(self.css, r'\.toggle::after\{[^}]*background:var\(--toggle-knob\)')
        self.assertRegex(self.css, r"\.toast\{[^}]*background:var\(--toast-bg\)")
        self.assertIn("border:1px solid var(--toast-border)", self.css)
        self.assertIn("box-shadow:var(--toast-shadow)", self.css)
        self.assertIn('html[data-theme="light"] .toast.err{', self.css)
        self.assertRegex(self.css, r"\.modal \.code\{background:var\(--input\)")

    def test_light_theme_overrides_for_pale_accents(self):
        self.assertIn('html[data-theme="light"] .icos .switchbtn{', self.css)
        # 亮色系语义色不得再硬编码在组件里（变量层已按主题分别给色值）
        for old in (".pbp.emerald{color:#34d399}", ".mw b.emerald{color:#34d399}",
                    ".mgrid .mv.emerald{color:#34d399}", ".badge.sufficient{background:rgba(16,185,129,.14);border-color:rgba(16,185,129,.35);color:#6ee7b7}"):
            self.assertNotIn(old, self.css)

    def test_all_css_variables_are_defined(self):
        # --weeks 由 JS 内联样式设置（热力图列数），其余变量必须在 :root 有定义
        defined = set(re.findall(r"(--[a-zA-Z0-9-]+)\s*:", self.css))
        used = set(re.findall(r"var\((--[a-zA-Z0-9-]+)", self.src))
        self.assertEqual(sorted(used - defined - {"--weeks"}), [])


if __name__ == "__main__":
    unittest.main()
