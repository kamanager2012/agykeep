#!/usr/bin/env python3
"""live 凭据轮询不能抹掉「需重新登录」标记。

`/api/state` 每几秒调用一次 capture_live → upsert_live。如果 upsert_live 看到
同一份 live 凭据就把 requires_reauth 清掉，那么刚被额度刷新标成失效的账号，
下一次页面轮询就会恢复成「正常」，切号与推荐都会继续选中它。只有 live 凭据
真的换新（用户重新登录或 agy 自己刷新了 token）时才允许解除标记。
"""
import base64
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agykeep as agy  # noqa: E402


def token_with(payload: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return "eyJhbGciOiJub25lIn0." + body + "."


def cred(access: str = "ya29.a", email: str = "a@example.com", sub: str = "user-1") -> dict:
    return {"id_token": token_with({"sub": sub, "email": email}),
            "token": {"access_token": access, "refresh_token": "1//r"}}


class LivePollingKeepsReauthFlagTest(unittest.TestCase):
    def _seed(self):
        store = agy.empty_store()
        aid = agy.upsert_live(store, cred())
        acct = store["accounts"][aid]
        acct["requires_reauth"] = True
        acct["reauth_reason"] = "invalid_grant"
        store["active"] = aid
        return store, aid, acct

    def test_same_live_poll_keeps_marker(self):
        store, aid, acct = self._seed()
        self.assertEqual(agy.upsert_live(store, cred()), aid)
        self.assertTrue(acct.get("requires_reauth"))
        self.assertEqual(acct.get("reauth_reason"), "invalid_grant")

    def test_same_live_poll_keeps_marker_without_touching_active(self):
        store, aid, acct = self._seed()
        store["active"] = None
        self.assertEqual(agy.upsert_live(store, cred(), touch_active=False), aid)
        self.assertTrue(acct.get("requires_reauth"))
        self.assertEqual(acct.get("reauth_reason"), "invalid_grant")

    def test_same_live_poll_while_inactive_keeps_marker(self):
        store, aid, acct = self._seed()
        store["active"] = None
        self.assertEqual(agy.upsert_live(store, cred()), aid)
        self.assertEqual(store["active"], aid)
        self.assertTrue(acct.get("requires_reauth"))

    def test_rotated_token_clears_marker(self):
        store, aid, acct = self._seed()
        self.assertEqual(agy.upsert_live(store, cred(access="ya29.b")), aid)
        self.assertFalse(acct.get("requires_reauth"))
        self.assertNotIn("reauth_reason", acct)

    def test_relogin_clears_marker(self):
        store, aid, acct = self._seed()
        acct["credential"] = {"token": {"access_token": "old", "refresh_token": "old"}}
        self.assertEqual(agy.upsert_live(store, cred(access="fresh")), aid)
        self.assertFalse(acct.get("requires_reauth"))
        self.assertNotIn("reauth_reason", acct)


if __name__ == "__main__":
    unittest.main()
