"""终端 TUI 账号选择器（`agykeep pick`）。

只负责选号；选中后交给 cmd_use 完成切号/续接。纯标准库，POSIX 终端
（Linux / macOS / WSL）用 termios 原始模式读取方向键；非 TTY 直接拒绝。
"""
from __future__ import annotations

import os
import select
import sys

from . import accounts as mod_accounts
from . import quota as mod_quota
from . import quota_stats as mod_quota_stats

_UP = ("\x1b[A", "k", "\x10")
_DOWN = ("\x1b[B", "j", "\x0e")
_SELECT = ("\r", "\n", " ")
_CANCEL = ("q", "\x1b", "\x03", "\x04")


def pick_key_action(key: str, index: int, count: int) -> tuple[str, int]:
    """把按键映射为 (action, new_index)；纯函数便于单测。"""
    if count <= 0:
        return "cancel", 0
    index = max(0, min(int(index), count - 1))
    if key in _UP:
        return "move", (index - 1) % count
    if key in _DOWN:
        return "move", (index + 1) % count
    if key == "g":
        return "move", 0
    if key == "G":
        return "move", count - 1
    if key in _SELECT:
        return "select", index
    if key in _CANCEL:
        return "cancel", index
    return "none", index


def pick_row(acct: dict, quotas: dict, active_id: str, *, selected: bool = False,
             color: bool = False) -> str:
    """单行展示：光标、当前标记、邮箱/label、最紧额度、禁用/重登提示。"""
    aid = acct.get("id") or ""
    cursor = "›" if selected else " "
    current = "●" if aid == active_id else " "
    label = mod_accounts.account_label(acct) or aid[:20]
    bits = []
    q = quotas.get(aid) or {}
    buckets = [b for b in mod_quota_stats._flat_buckets(q)
               if isinstance(b.get("remaining"), (int, float))
               and not isinstance(b.get("remaining"), bool)]
    if buckets:
        tight = min(buckets, key=lambda b: float(b["remaining"]))
        name = str(tight.get("short") or tight.get("label") or tight.get("id") or "")
        bits.append("%s %d%%" % (name[:10], int(round(float(tight["remaining"]) * 100))))
    else:
        bits.append("额度未缓存")
    if acct.get("disabled"):
        bits.append("已禁用")
    if acct.get("requires_reauth"):
        bits.append("需重新登录")
    project = mod_accounts.account_project(acct)
    if project:
        bits.append("GCP " + project)
    line = "%s %s %-36s  %s" % (cursor, current, label[:36], " · ".join(bits))
    if color:
        if selected:
            line = "\x1b[7m" + line + "\x1b[0m"
        elif acct.get("disabled"):
            line = "\x1b[2m" + line + "\x1b[0m"
    return line


def build_pick_lines(store: dict, quotas: dict | None = None, selected: int = 0,
                     *, color: bool = False) -> list[str]:
    accounts = list((store or {}).get("accounts", {}).values())
    quotas = quotas if quotas is not None else mod_quota.cached_quotas(store)
    active_id = (store or {}).get("active") or ""
    lines = []
    for idx, acct in enumerate(accounts):
        lines.append(pick_row(acct, quotas, active_id, selected=(idx == selected), color=color))
    return lines


def _read_key(fd: int) -> str:
    first = os.read(fd, 1)
    if not first:
        return "\x04"
    if first != b"\x1b":
        return first.decode("utf-8", "replace")
    seq = first
    while True:
        ready, _, _ = select.select([fd], [], [], 0.05)
        if not ready:
            break
        nxt = os.read(fd, 1)
        if not nxt:
            break
        seq += nxt
        if len(seq) >= 3:
            break
    return seq.decode("utf-8", "replace")


def pick_account_tui(store: dict) -> str | None:
    """交互式选择账号，返回账号 id；q/Esc 返回 None。需真实终端。"""
    accounts = list((store or {}).get("accounts", {}).values())
    if not accounts:
        raise SystemExit("账号库是空的：先 `agykeep import` 或 `agykeep add`")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("pick 需要在交互终端里运行；脚本请用 `agykeep use <序号/邮箱>`")
    import termios
    import tty
    quotas = mod_quota.cached_quotas(store)
    active_id = store.get("active") or ""
    try:
        index = next((i for i, a in enumerate(accounts) if a.get("id") == active_id), 0)
    except Exception:
        index = 0
    fd = sys.stdin.fileno()
    old_attrs = termios.tcgetattr(fd)
    color = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
    out = sys.stdout
    try:
        tty.setraw(fd)
        while True:
            lines = build_pick_lines(store, quotas, index, color=color)
            out.write("\x1b[2J\x1b[H")
            out.write("\x1b[1magykeep pick\x1b[0m  ↑/↓ 或 j/k 选择 · Enter 切换 · g/G 首尾 · q 取消\n")
            out.write("\x1b[2m当前账号: " + (active_id[:60] or "未选择") + "\x1b[0m\n\n")
            out.write("\n".join(lines) + "\n")
            out.flush()
            key = _read_key(fd)
            action, index = pick_key_action(key, index, len(accounts))
            if action == "cancel":
                out.write("\x1b[2J\x1b[H")
                out.flush()
                return None
            if action == "select":
                out.write("\x1b[2J\x1b[H")
                out.flush()
                return accounts[index].get("id")
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
        except Exception:
            pass
