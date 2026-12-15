#!/usr/bin/env python3
"""UI 后端日志必须落在私有配置目录，不能被 /tmp 里的同名文件/符号链接劫持。"""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402


class UiLogPrivacyTest(unittest.TestCase):
    def test_log_file_is_owner_only(self):
        with tempfile.TemporaryDirectory(prefix="agykeep-uilog-") as td:
            cfg = Path(td) / "config"
            cfg.mkdir()
            with mock.patch("agykeep.state.CONFIG_DIR", cfg):
                fd = agy._open_ui_log()
                try:
                    os.write(fd, b"hello\n")
                finally:
                    os.close(fd)
            self.assertEqual(stat.S_IMODE((cfg / "ui.log").stat().st_mode), 0o600)
            self.assertEqual((cfg / "ui.log").read_bytes(), b"hello\n")
            self.assertFalse((Path(td) / "agykeep-ui.log").exists())

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "POSIX only")
    def test_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory(prefix="agykeep-uilog-") as td:
            cfg = Path(td) / "config"
            cfg.mkdir()
            victim = Path(td) / "victim.txt"
            victim.write_text("keep", encoding="utf-8")
            (cfg / "ui.log").symlink_to(victim)
            with mock.patch("agykeep.state.CONFIG_DIR", cfg):
                fd = agy._open_ui_log()
                try:
                    os.write(fd, b"attacker\n")
                finally:
                    os.close(fd)
            self.assertEqual(victim.read_text("utf-8"), "keep")

    def test_unwritable_dir_falls_back_to_devnull(self):
        with tempfile.TemporaryDirectory(prefix="agykeep-uilog-") as td:
            not_a_dir = Path(td) / "config"
            not_a_dir.write_text("x", encoding="utf-8")
            with mock.patch("agykeep.state.CONFIG_DIR", not_a_dir):
                fd = agy._open_ui_log()
                try:
                    os.write(fd, b"ignored\n")
                finally:
                    os.close(fd)


if __name__ == "__main__":
    unittest.main()
