from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jobpilot import db as jdb
from jobpilot import store, wave
from jobpilot.config import PacingConfig
from jobpilot.lock import browser_lock


class WaveAndLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "jobpilot.sqlite3"
        jdb.migrate(self.db_path)
        self.db = jdb.connect(self.db_path)
        self.addCleanup(self.db.close)
        self.lock_file = self.root / "browser.lock"

    def test_cross_process_lock_blocks_concurrent_writer(self):
        src_dir = str(Path(__file__).resolve().parents[1] / "src")
        with browser_lock(wait_seconds=0.0, lock_file=self.lock_file):
            code = (
                "import sys\n"
                "from jobpilot.lock import browser_lock\n"
                "try:\n"
                "    with browser_lock(wait_seconds=0.0, lock_file=sys.argv[1]):\n"
                "        pass\n"
                "    print('ACQUIRED')\n"
                "except ValueError as exc:\n"
                "    print('LOCKED:' + str(exc))\n"
            )
            env = dict(os.environ, PYTHONPATH=src_dir)
            proc = subprocess.run(
                [sys.executable, "-c", code, str(self.lock_file)],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertIn("LOCKED:另一个 BOSS 浏览器操作正在进行", proc.stdout)

    def test_scan_plan_imports_and_halts_on_security_check(self):
        plan = [
            {"city": "杭州", "keywords": ["AI应用开发"], "limit": 5},
            {"city": "深圳", "keywords": ["Agent"], "limit": 5},
            {"city": "上海", "keywords": ["Python"], "limit": 5},
        ]

        def mock_runner(task):
            city = task["cities"][0]
            if city == "杭州":
                return {
                    "records": [
                        {
                            "platform": "BOSS",
                            "platform_job_id": "scanjob00001",
                            "url": "https://www.zhipin.com/job_detail/scanjob00001.html",
                            "company": "示例启航科技",
                            "role": "AI应用开发",
                            "city": "杭州",
                            "recruiter": "王女士",
                            "jd_snapshot": "负责 Python FastAPI 与智能体开发。",
                        }
                    ],
                    "problems": [],
                }
            if city == "深圳":
                return {"error": "平台触发安全验证，请在 Safari 窗口手动处理"}
            raise AssertionError("Should have halted before reaching 上海")

        res = wave.run_scan_plan(
            self.db,
            plan,
            output_root=self.root / "out",
            tag="test_scan",
            runner=mock_runner,
            lock_file=self.lock_file,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(res["scanned"], 1)
        self.assertTrue(res["halted"])
        self.assertIn("安全验证", res["halt_reason"])
        self.assertEqual(res["import_report"]["added"], 1)
        self.assertTrue(Path(res["summary_file"]).is_file())

    def test_wave_outreach_stops_on_restricted(self):
        records = [
            {
                "platform": "BOSS",
                "platform_job_id": f"limitjob000{i}",
                "url": f"https://www.zhipin.com/job_detail/limitjob000{i}.html",
                "company": f"限流示例公司{i}",
                "role": "AI工程师",
                "city": "杭州",
                "recruiter": f"招聘者{i}",
                "jd_snapshot": "Python / Agent",
            }
            for i in range(1, 3)
        ]
        with self.db:
            jdb.import_records(self.db, records, save=True)

        def mock_runner(task):
            return {"status": "unknown", "stage": "error", "error": "BOSS 账户访问受限（平台判定账户存在异常行为），已立即停止"}

        res = wave.run_wave_outreach(
            self.db,
            [{"job_id": 1, "intro": "限流后不应继续首联"}, {"job_id": 2, "intro": "不应被执行"}],
            output_root=self.root / "out",
            runner=mock_runner,
            lock_file=self.lock_file,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(res["processed"], 1)
        self.assertTrue(res["stop_reason"].startswith("stop_signal"))
        self.assertIn("访问受限", res["stop_reason"])

    def test_wave_outreach_skips_company_scale_out_of_range(self):
        records = [
            {
                "platform": "BOSS",
                "platform_job_id": "scalejob0001",
                "url": "https://www.zhipin.com/job_detail/scalejob0001.html",
                "company": "规模过小示例公司",
                "role": "AI工程师",
                "city": "杭州",
                "recruiter": "招聘者",
                "jd_snapshot": "Python / Agent",
            }
        ]
        with self.db:
            jdb.import_records(self.db, records, save=True)

        def mock_runner(task):
            return {"status": "unknown", "stage": "scale_out_of_range_skipped", "error": "公司规模为「0-20人」，不在目标区间（20-999人）内，跳过"}

        res = wave.run_wave_outreach(
            self.db,
            [{"job_id": 1, "intro": "规模不在区间内应被跳过"}],
            company_scale_min=20,
            company_scale_max=999,
            output_root=self.root / "out",
            runner=mock_runner,
            lock_file=self.lock_file,
            sleep_fn=lambda _: None,
        )
        self.assertEqual(res["results"][0]["stage"], "scale_out_of_range_skipped")
        self.assertEqual(res["stop_reason"], "completed")
        stage = self.db.execute("SELECT stage FROM job_states WHERE job_id=1").fetchone()["stage"]
        self.assertEqual(stage, "skipped")
        # 被规模规则跳过的岗位不进入去重索引，之后仍可重新首联
        dedup = store.build_dedup_index(self.db, jsonl_dirs=[self.root / "out" / "boss"])
        self.assertEqual(dedup["job_ids"], {})

    def test_wave_outreach_stops_when_unfavorite_hits_restricted(self):
        records = [
            {
                "platform": "BOSS",
                "platform_job_id": f"unfavjob000{i}",
                "url": f"https://www.zhipin.com/job_detail/unfavjob000{i}.html",
                "company": f"取消收藏示例公司{i}",
                "role": "AI工程师",
                "city": "杭州",
                "recruiter": f"招聘者{i}",
                "jd_snapshot": "Python / Agent",
            }
            for i in range(1, 3)
        ]
        with self.db:
            jdb.import_records(self.db, records, save=True)

        def mock_runner(task):
            if task["kind"] == "unfavorite":
                return {"error": "BOSS 账户访问受限（平台判定账户存在异常行为），已立即停止"}
            return {"status": "confirmed", "stage": "completed", "evidence": "直发首联核验通过"}

        res = wave.run_wave_outreach(
            self.db,
            [{"job_id": 1, "intro": "首联成功但取消收藏被限流"}, {"job_id": 2, "intro": "不应被执行"}],
            output_root=self.root / "out",
            runner=mock_runner,
            lock_file=self.lock_file,
            sleep_fn=lambda _: None,
        )
        # 首联本身已确认，限流只影响后续岗位
        self.assertEqual(res["confirmed"], 1)
        self.assertTrue(res["stop_reason"].startswith("stop_signal (unfavorite)"))
        self.assertIn("访问受限", res["results"][0]["unfavorite"])

    def test_wave_outreach_guards_and_pacing(self):
        records = [
            {
                "platform": "BOSS",
                "platform_job_id": f"wavejob0000{i}",
                "url": f"https://www.zhipin.com/job_detail/wavejob0000{i}.html",
                "company": f"示例公司{i}",
                "role": "AI工程师",
                "city": "排除城" if i == 1 else "杭州",
                "company_scale": "0-20人" if i == 5 else "100-499人",
                "recruiter": f"招聘者{i}",
                "jd_snapshot": "Python / Agent",
            }
            for i in range(1, 6)
        ]
        with self.db:
            jdb.import_records(self.db, records, save=True)

        candidates = [
            {"job_id": 1, "intro": "会被城市规则跳过"},
            {"job_id": 5, "intro": "会被搜索快照里的 0-20人 前置跳过（不调浏览器）"},
            {"job_id": 2, "intro": "会被详情页微型公司规则跳过"},
            {"job_id": 3, "intro": "正常首联成功 1"},
            {"job_id": 4, "intro": "触发上限停机"},
        ]

        sleeps = []

        def mock_runner(task):
            if task["kind"] == "unfavorite":
                return {"evidence": "已取消收藏（按钮已变为「感兴趣」）"}
            if task["company"] == "示例公司5":
                raise AssertionError("Should have pre-skipped micro company from snapshot scale")
            if task["company"] == "示例公司2":
                return {"status": "unknown", "stage": "micro_company_skipped", "error": "0-20人跳过"}
            if task["company"] == "示例公司3":
                return {"status": "confirmed", "stage": "completed", "evidence": "直发首联核验通过"}
            if task["company"] == "示例公司4":
                return {"status": "unknown", "stage": "platform_limit", "error": "今日沟通次数已达上限"}
            raise AssertionError(task)

        res = wave.run_wave_outreach(
            self.db,
            candidates,
            wave_limit=10,
            daily_cap=150,
            excluded_cities=("排除城",),
            pacing=PacingConfig(outreach_min_seconds=1.0, outreach_max_seconds=1.0),
            output_root=self.root / "out",
            runner=mock_runner,
            lock_file=self.lock_file,
            sleep_fn=lambda s: sleeps.append(s),
        )
        self.assertEqual(res["confirmed"], 1)
        self.assertTrue(res["stop_reason"].startswith("stop_signal (platform_limit)"))
        self.assertEqual(res["results"][0]["reason"], "excluded_city")
        self.assertEqual(res["results"][1]["stage"], "micro_company_skipped")
        self.assertEqual(res["results"][2]["stage"], "micro_company_skipped")
        self.assertEqual(res["results"][3]["status"], "confirmed")
        self.assertIn("已取消收藏", res["results"][3]["unfavorite"])
        self.assertEqual(res["results"][4]["stage"], "platform_limit")
        self.assertTrue(Path(res["log_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
