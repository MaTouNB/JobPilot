from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from jobpilot import cli
from jobpilot.config import load_settings
from jobpilot.drivers.safari import is_company_scale_allowed, is_micro_company


class CliAndConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_settings_precedence(self):
        cfg = self.root / "config.json"
        cfg.write_text(
            json.dumps(
                {
                    "driver": "chrome",
                    "daily_cap": 120,
                    "wave_limit": 25,
                    "excluded_cities": ["测试城"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        old = os.environ.get("JOBPILOT_DRIVER")
        os.environ["JOBPILOT_DRIVER"] = "safari"
        try:
            s1 = load_settings(config_path=cfg)
            self.assertEqual(s1.driver, "safari")
            self.assertEqual(s1.daily_cap, 120)
            self.assertEqual(s1.wave_limit, 25)
            self.assertEqual(s1.excluded_cities, ("测试城",))

            s2 = load_settings(config_path=cfg, driver_override="chrome")
            self.assertEqual(s2.driver, "chrome")
        finally:
            if old is None:
                os.environ.pop("JOBPILOT_DRIVER", None)
            else:
                os.environ["JOBPILOT_DRIVER"] = old

    def test_cli_init_and_stats(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["init", "--dir", str(self.root)])
        init_res = json.loads(buf.getvalue())
        self.assertTrue(init_res["initialized"])
        self.assertTrue((self.root / "data" / "jobpilot.sqlite3").is_file())
        self.assertTrue((self.root / "config.json").is_file())
        self.assertTrue((self.root / "local" / "candidate_profile.md").is_file())

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            cli.main(["--database", str(self.root / "data" / "jobpilot.sqlite3"), "stats"])
        stats = json.loads(buf2.getvalue())
        self.assertEqual(stats["confirmed_outreach"], 0)

    def test_micro_company_detection(self):
        self.assertTrue(is_micro_company("0-20人"))
        self.assertTrue(is_micro_company("20人以下"))
        self.assertTrue(is_micro_company("<20人"))
        self.assertFalse(is_micro_company("20-99人"))
        self.assertFalse(is_micro_company("100-499人"))

    def test_company_scale_range(self):
        self.assertFalse(is_company_scale_allowed("0-20人", min_scale=20, max_scale=999))
        self.assertFalse(is_company_scale_allowed("20人以下", min_scale=20, max_scale=999))
        self.assertTrue(is_company_scale_allowed("20-99人", min_scale=20, max_scale=999))
        self.assertTrue(is_company_scale_allowed("100-499人", min_scale=20, max_scale=999))
        self.assertTrue(is_company_scale_allowed("500-999人", min_scale=20, max_scale=999))
        self.assertFalse(is_company_scale_allowed("1000-9999人", min_scale=20, max_scale=999))
        self.assertFalse(is_company_scale_allowed("10000人以上", min_scale=20, max_scale=999))
        # 未标明规模时默认保留
        self.assertTrue(is_company_scale_allowed("", min_scale=20, max_scale=999))

        cfg = self.root / "scale_config.json"
        cfg.write_text(json.dumps({"company_scale_min": 20, "company_scale_max": 999}), encoding="utf-8")
        s = load_settings(config_path=cfg)
        self.assertEqual(s.company_scale_min, 20)
        self.assertEqual(s.company_scale_max, 999)


if __name__ == "__main__":
    unittest.main()
