from __future__ import annotations

import unittest
from unittest import mock

from jobpilot.drivers import safari

RESTRICTED_URL = "https://www.zhipin.com/web/passport/zp/403.html?code=32"


class SafariDriverTest(unittest.TestCase):
    """Safari 驱动：限流页识别。"""

    def _observe(self, signature):
        with mock.patch.object(safari, "run_js", return_value=signature):
            return safari.observe_tab(1, 1)

    def test_403_page_is_restricted(self):
        state = self._observe({"url": RESTRICTED_URL, "account": False, "login": False, "restricted": True})
        self.assertEqual(state, "restricted")

    def test_normal_page_is_not_restricted(self):
        state = self._observe(
            {"url": "https://www.zhipin.com/web/geek/jobs", "account": True, "login": False, "restricted": False}
        )
        self.assertEqual(state, "signed_in")

    def test_check_signed_in_raises_with_recovery_time(self):
        replies = [
            {"url": RESTRICTED_URL, "account": False, "login": False, "restricted": True},
            "2026-12-24 16:45",
        ]
        with mock.patch.object(safari, "run_js", side_effect=replies):
            with self.assertRaises(ValueError) as ctx:
                safari._check_signed_in(1, 1)
        self.assertIn("访问受限", str(ctx.exception))
        self.assertIn("2026-12-24 16:45", str(ctx.exception))

    def test_favorites_reads_cards_under_interest_tab(self):
        cards = [
            {
                "url": "https://www.zhipin.com/job_detail/fav00001.html?securityId=abc",
                "role": "AI应用开发工程师",
                "company": "收藏示例公司",
                "recruiter": "林女士",
                "salary": "15-25K",
            }
        ]
        replies = ["ok", cards]

        with (
            mock.patch.object(safari, "_get_or_open_tab", return_value=(1, 8)),
            mock.patch.object(safari, "set_tab_url") as set_url,
            mock.patch.object(safari, "_check_signed_in"),
            mock.patch.object(safari, "_wait_js"),
            mock.patch.object(safari.time, "sleep"),
            mock.patch.object(safari, "run_js", side_effect=replies) as run_js,
        ):
            res = safari.do_favorites()

        set_url.assert_called_once_with(1, 8, "https://www.zhipin.com/web/geek/recommend")
        self.assertIn("personal_top_interest", run_js.call_args_list[0].args[2])
        self.assertEqual(res["items"][0]["platform_job_id"], "fav00001")

    def test_unfavorite_clicks_only_when_favorited(self):
        states = [
            {"found": True, "text": "取消感兴趣", "active": True},
            "ok",
            "ok",
        ]
        with (
            mock.patch.object(safari, "_get_or_open_tab", return_value=(1, 8)),
            mock.patch.object(safari, "set_tab_url"),
            mock.patch.object(safari, "_check_signed_in"),
            mock.patch.object(safari, "_wait_js", return_value="ok"),
            mock.patch.object(safari.time, "sleep"),
            mock.patch.object(safari, "run_js", side_effect=states) as run_js,
        ):
            res = safari.do_unfavorite({"url": "https://www.zhipin.com/job_detail/fav00001.html"})
        self.assertIn("已取消收藏", res["evidence"])
        self.assertIn(".click()", run_js.call_args_list[1].args[2])

    def test_unfavorite_skips_when_not_favorited(self):
        with (
            mock.patch.object(safari, "_get_or_open_tab", return_value=(1, 8)),
            mock.patch.object(safari, "set_tab_url"),
            mock.patch.object(safari, "_check_signed_in"),
            mock.patch.object(safari, "_wait_js", return_value="ok"),
            mock.patch.object(safari.time, "sleep"),
            mock.patch.object(safari, "run_js", return_value={"found": True, "text": "感兴趣", "active": False}) as run_js,
        ):
            res = safari.do_unfavorite({"url": "https://www.zhipin.com/job_detail/fav00001.html"})
        self.assertIn("无需取消", res["evidence"])
        run_js.assert_called_once()

    def test_unfavorite_requires_button_state_confirmation(self):
        states = [{"found": True, "text": "取消感兴趣", "active": True}, "ok"]
        with (
            mock.patch.object(safari, "_get_or_open_tab", return_value=(1, 8)),
            mock.patch.object(safari, "set_tab_url"),
            mock.patch.object(safari, "_check_signed_in"),
            mock.patch.object(safari, "_wait_js", side_effect=["ok", None]),
            mock.patch.object(safari.time, "sleep"),
            mock.patch.object(safari, "run_js", side_effect=states),
        ):
            with self.assertRaises(ValueError) as ctx:
                safari.do_unfavorite({"url": "https://www.zhipin.com/job_detail/fav00001.html"})
        self.assertIn("人工核对", str(ctx.exception))

    def test_favorites_raises_when_interest_tab_missing(self):
        with (
            mock.patch.object(safari, "_get_or_open_tab", return_value=(1, 8)),
            mock.patch.object(safari, "set_tab_url"),
            mock.patch.object(safari, "_check_signed_in"),
            mock.patch.object(safari, "run_js", return_value=""),
        ):
            with self.assertRaises(ValueError) as ctx:
                safari.do_favorites()
        self.assertIn("感兴趣", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
