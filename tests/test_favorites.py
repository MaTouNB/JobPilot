from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jobpilot import db as jdb
from jobpilot import favorites


def _detail(job_id: str, company: str) -> dict:
    return {
        "platform": "BOSS",
        "platform_job_id": job_id,
        "url": f"https://www.zhipin.com/job_detail/{job_id}.html",
        "company": company,
        "role": "AI应用开发工程师",
        "city": "杭州",
        "salary_display": "15-25K",
        "company_scale": "100-499人",
        "recruiter": "林女士",
        "jd_snapshot": "负责 Agent 工作流编排与 Python 后端服务落地。",
    }


class FavoritesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "jobpilot.sqlite3"
        jdb.migrate(self.db_path)
        self.db = jdb.connect(self.db_path)
        self.addCleanup(self.db.close)
        self.lock_file = self.root / "browser.lock"
        self.wave_file = self.root / "local" / "wave_favorites.json"

    def _sync(self, runner):
        return favorites.sync_favorites(
            self.db,
            wave_file=self.wave_file,
            runner=runner,
            lock_file=self.lock_file,
            sleep_fn=lambda _: None,
        )

    def test_sync_imports_new_favorites_and_keeps_contacted_stage(self):
        contacted = _detail("contacted01", "已首联示例公司")
        with self.db:
            jdb.import_records(self.db, [contacted], save=True)
            jdb_job_id = favorites._find_job(self.db, contacted)
            self.db.execute("UPDATE job_states SET stage='contacted' WHERE job_id=?", (jdb_job_id,))

        cards = [
            {"url": contacted["url"], "platform_job_id": "contacted01", "company": "已首联示例公司", "role": "旧岗位名"},
            {"url": "https://www.zhipin.com/job_detail/newfav00001.html", "platform_job_id": "newfav00001", "company": "收藏示例公司", "role": "AI应用开发工程师"},
        ]
        calls: list[str] = []

        def mock_runner(task):
            calls.append(task["kind"])
            if task["kind"] == "favorites":
                return {"items": cards}
            if task["kind"] == "job_detail":
                return _detail("newfav00001", "收藏示例公司")
            raise AssertionError(task)

        res = self._sync(mock_runner)

        self.assertEqual(res["favorites"], 2)
        self.assertEqual(res["new"], 1)
        self.assertEqual(res["ready_for_outreach"], 1)
        self.assertEqual(res["stop_reason"], "")
        # 已入库且带 JD 的岗位不再打开详情页
        self.assertEqual(calls, ["favorites", "job_detail"])

        stages = {row["stage"] for row in self.db.execute("SELECT stage FROM job_states")}
        self.assertEqual(stages, {"contacted", "shortlisted"})
        new_item = next(i for i in res["items"] if i["is_new"])
        self.assertEqual(new_item["company_scale"], "100-499人")
        self.assertIn("Agent", new_item["jd_snapshot"])

        wave = json.loads(self.wave_file.read_text(encoding="utf-8"))
        self.assertEqual(wave, {"candidates": [{"job_id": new_item["job_id"], "intro": ""}]})

    def test_sync_stops_when_restricted_while_fetching_details(self):
        cards = [
            {"url": f"https://www.zhipin.com/job_detail/fav0000{i}.html", "platform_job_id": f"fav0000{i}", "company": f"收藏示例公司{i}"}
            for i in (1, 2)
        ]

        def mock_runner(task):
            if task["kind"] == "favorites":
                return {"items": cards}
            if task["kind"] == "job_detail" and "fav00001" in task["url"]:
                return _detail("fav00001", "收藏示例公司1")
            raise ValueError("BOSS 账户访问受限（平台判定账户存在异常行为），已立即停止")

        res = self._sync(mock_runner)

        self.assertIn("访问受限", res["stop_reason"])
        self.assertEqual([i["job_id"] for i in res["items"]], [1])
        self.assertEqual(self.db.execute("SELECT COUNT(*) AS c FROM jobs").fetchone()["c"], 1)


if __name__ == "__main__":
    unittest.main()
