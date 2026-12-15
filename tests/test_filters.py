from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from jobpilot import cli, filters, wave
from jobpilot import db as jdb
from jobpilot.config import PacingConfig


class FiltersAndBlocklistTest(unittest.TestCase):
    def test_micro_companies_blocked_unless_overridden(self):
        for stage in ("", "未融资", "天使轮", "A轮", "已上市", "不需要融资"):
            blocked, skip_stage, _ = filters.evaluate_company_filter("0-20人", stage)
            self.assertTrue(blocked, msg=f"0-20人 with {stage!r} should be blocked")
            self.assertEqual(skip_stage, "micro_company_skipped")

        blocked, _, _ = filters.evaluate_company_filter("0-20人", "A轮", allow_micro=True)
        self.assertFalse(blocked)

    def test_small_companies_require_institutional_funding(self):
        for stage in ("", "未融资", "不需要融资"):
            blocked, skip_stage, _ = filters.evaluate_company_filter("20-99人", stage)
            self.assertTrue(blocked, msg=f"20-99人 with {stage!r} should be blocked")
            self.assertEqual(skip_stage, "small_unfunded_skipped")

        blocked, skip_stage, _ = filters.evaluate_company_filter("20-99人", "天使轮")
        self.assertTrue(blocked)
        self.assertEqual(skip_stage, "small_angel_skipped")

        self.assertFalse(filters.evaluate_company_filter("20-99人", "天使轮", allow_angel_small=True)[0])
        self.assertFalse(filters.evaluate_company_filter("20-99人", "未融资", allow_unfunded_small=True)[0])

        for stage in ("A轮", "B轮", "C轮", "D轮及以上", "已上市"):
            blocked, skip_stage, _ = filters.evaluate_company_filter("20-99人", stage)
            self.assertFalse(blocked, msg=f"20-99人 with {stage} should be allowed")
            self.assertEqual(skip_stage, "")

    def test_mid_and_large_companies_allowed_across_stages(self):
        for scale in ("100-499人", "500-999人", "1000-9999人", "10000人以上"):
            for stage in ("", "未融资", "不需要融资", "天使轮", "A轮", "B轮", "已上市"):
                blocked, skip_stage, _ = filters.evaluate_company_filter(scale, stage)
                self.assertFalse(blocked, msg=f"{scale} with {stage} should be allowed")
                self.assertEqual(skip_stage, "")

    def test_encode_filter_param(self):
        self.assertEqual(filters.encode_filter_param(["100-499人", "500-999人"], filters.SCALE_CODES), "303,304")
        self.assertEqual(filters.encode_filter_param("A轮,B轮,已上市", filters.STAGE_CODES), "803,804,807")
        self.assertEqual(filters.encode_filter_param("大专,本科", filters.DEGREE_CODES), "202,203")
        self.assertEqual(filters.encode_filter_param("303", filters.SCALE_CODES), "303")
        self.assertEqual(filters.encode_filter_param("", filters.SCALE_CODES), "")
        with self.assertRaises(ValueError):
            filters.encode_filter_param("未知规模", filters.SCALE_CODES)

    def test_junk_company_blocklist_and_role_patterns(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            block_path = Path(tmpdir) / "junk_companies.json"
            self.assertEqual(filters.load_junk_companies(block_path), [])
            self.assertTrue(filters.save_junk_company("示例劣质外包", "低底薪拆薪外包", path=block_path))
            self.assertFalse(filters.save_junk_company("示例劣质外包", "重复添加", path=block_path))
            self.assertTrue(filters.save_junk_company("星河配送站点", "骑手配送账号", path=block_path))

            loaded = filters.load_junk_companies(block_path)
            self.assertEqual(len(loaded), 2)

            # Blocks >=4-char prefix match without false-blocking shorter parent brand
            blocked, stage, _ = filters.evaluate_junk_filter(
                company="示例劣质外包科技有限公司",
                role="运维工程师",
                scale_text="500-999人",
                stage_text="已上市",
                junk_companies=loaded,
            )
            self.assertTrue(blocked)
            self.assertEqual(stage, "junk_company_skipped")

            blocked_parent, _, _ = filters.evaluate_junk_filter(
                company="星河",
                role="AI应用工程师",
                scale_text="10000人以上",
                stage_text="已上市",
                junk_companies=loaded,
            )
            self.assertFalse(blocked_parent)

            for bad_role in ("网约车司机", "带货主播", "外卖送餐员", "录入员", "大模型AI标注", "设备销售学徒"):
                b, st, _ = filters.evaluate_junk_filter(
                    company="示例科技",
                    role=bad_role,
                    scale_text="500-999人",
                    stage_text="B轮",
                    junk_companies=loaded,
                )
                self.assertTrue(b, msg=f"{bad_role} should be blocked")
                self.assertEqual(st, "junk_role_skipped")

            for good_role in (
                "售前技术支持",
                "售后技术支持",
                "AI应用工程师",
                "IT运维工程师",
                "软件实施工程师",
                "测试开发工程师",
                "跨境SaaS技术支持",
            ):
                b, st, _ = filters.evaluate_junk_filter(
                    company="示例科技",
                    role=good_role,
                    scale_text="500-999人",
                    stage_text="B轮",
                    junk_companies=loaded,
                )
                self.assertFalse(b, msg=f"{good_role} should NOT be blocked (got {st})")

    def test_wave_treats_all_filter_skips_as_normal_and_cli_junk(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            db_path = root / "test.sqlite3"
            junk_path = root / "junk_companies.json"
            lock_file = root / "browser.lock"
            jdb.migrate(db_path)
            filters.save_junk_company("示例黑名单公司", "测试拦截", path=junk_path)

            db = jdb.connect(db_path)
            self.addCleanup(db.close)
            records = [
                {
                    "platform": "BOSS",
                    "platform_job_id": "flt001",
                    "url": "https://www.zhipin.com/job_detail/flt001.html",
                    "company": "示例黑名单公司",
                    "role": "IT运维",
                    "city": "杭州",
                    "company_scale": "500-999人",
                    "funding_stage": "B轮",
                    "jd_snapshot": "运维",
                },
                {
                    "platform": "BOSS",
                    "platform_job_id": "flt002",
                    "url": "https://www.zhipin.com/job_detail/flt002.html",
                    "company": "示例小厂",
                    "role": "IT运维",
                    "city": "杭州",
                    "company_scale": "20-99人",
                    "funding_stage": "未融资",
                    "jd_snapshot": "运维",
                },
                {
                    "platform": "BOSS",
                    "platform_job_id": "flt003",
                    "url": "https://www.zhipin.com/job_detail/flt003.html",
                    "company": "示例优质A轮小厂",
                    "role": "AI应用工程师",
                    "city": "杭州",
                    "company_scale": "20-99人",
                    "funding_stage": "A轮",
                    "jd_snapshot": "AI Agent",
                },
            ]
            with db:
                jdb.import_records(db, records, save=True)

            def mock_runner(task):
                if task["company"] != "示例优质A轮小厂":
                    raise AssertionError(f"Should have pre-skipped {task['company']}")
                return {"status": "confirmed", "stage": "completed", "evidence": "直发首联核验通过"}

            res = wave.run_wave_outreach(
                db,
                [
                    {"job_id": 1, "intro": "会被垃圾公司名单跳过"},
                    {"job_id": 2, "intro": "会被20-99人未融资跳过"},
                    {"job_id": 3, "intro": "A轮优质小厂正常放行"},
                ],
                junk_path=junk_path,
                pacing=PacingConfig(outreach_min_seconds=0.0, outreach_max_seconds=0.0),
                output_root=root / "out",
                runner=mock_runner,
                lock_file=lock_file,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(res["confirmed"], 1)
            self.assertEqual(res["results"][0]["stage"], "junk_company_skipped")
            self.assertEqual(res["results"][1]["stage"], "small_unfunded_skipped")
            self.assertEqual(res["results"][2]["status"], "confirmed")

            # CLI junk add / list / check smoke test
            buf = io.StringIO()
            with redirect_stdout(buf):
                cli.main(
                    [
                        "--database",
                        str(db_path),
                        "junk",
                        "check",
                        "--company",
                        "示例黑名单公司",
                        "--role",
                        "运维工程师",
                    ]
                )
            chk = json.loads(buf.getvalue())
            self.assertTrue(chk["blocked"])
            self.assertEqual(chk["stage"], "junk_company_skipped")


if __name__ == "__main__":
    unittest.main()
