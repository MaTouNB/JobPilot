from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from jobpilot import cli, monitor, state_machine
from jobpilot import db as jdb
from jobpilot.state_machine import InvalidTransitionError


class StateMachineAndMonitorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "jobpilot.sqlite3"
        jdb.migrate(self.db_path)
        self.db = jdb.connect(self.db_path)
        self.addCleanup(self.db.close)

    def test_task_transition_validation(self):
        state_machine.validate_task_transition("needs_draft", "planned")
        state_machine.validate_task_transition("awaiting_approval", "approved")
        state_machine.validate_task_transition("running", "unknown")
        with self.assertRaises(InvalidTransitionError):
            state_machine.validate_task_transition("confirmed", "running")
        with self.assertRaises(InvalidTransitionError):
            state_machine.validate_task_transition("needs_draft", "confirmed")

    def test_job_lifecycle_state_machine_and_audit_history(self):
        with self.db:
            jdb.import_records(
                self.db,
                [
                    {
                        "platform": "BOSS",
                        "platform_job_id": "smjob00001",
                        "url": "https://www.zhipin.com/job_detail/smjob00001.html",
                        "company": "示例明镜科技",
                        "role": "AI应用工程师",
                        "city": "杭州",
                        "jd_snapshot": "负责 Agent 开发。",
                    }
                ],
                save=True,
            )

        with self.db:
            r1 = state_machine.transition_job_stage(self.db, 1, "shortlisted", reason="JD 高度匹配")
            r2 = state_machine.transition_job_stage(self.db, 1, "contacted", reason="两步首联核验通过")
            r3 = state_machine.transition_job_stage(self.db, 1, "chatting", reason="HR 回复索要简历")
            r4 = state_machine.transition_job_stage(self.db, 1, "resume_requested", reason="已发起附件请求")
            r5 = state_machine.transition_job_stage(self.db, 1, "resume_sent", reason="对方已同意并接收")
            r6 = state_machine.transition_job_stage(self.db, 1, "interview", reason="约好周四一面")
        self.assertTrue(all(r["changed"] for r in (r1, r2, r3, r4, r5, r6)))

        with self.assertRaises(InvalidTransitionError):
            state_machine.transition_job_stage(self.db, 1, "discovered")

        summary = state_machine.pipeline_summary(self.db)
        self.assertEqual(summary["total_jobs"], 1)
        self.assertEqual(summary["funnel"]["interview"], 1)
        self.assertEqual(len(summary["recent_transitions"]), 6)

    def test_live_monitor_once_and_cli_pipeline(self):
        with self.db:
            jdb.import_records(
                self.db,
                [
                    {
                        "platform": "BOSS",
                        "platform_job_id": "monjob0001",
                        "url": "https://www.zhipin.com/job_detail/monjob0001.html",
                        "company": "示例云帆科技",
                        "role": "后端开发",
                        "city": "上海",
                        "jd_snapshot": "Python / SQLite",
                    }
                ],
                save=True,
            )
            state_machine.transition_job_stage(self.db, 1, "contacted", reason="已首联")

        buf = io.StringIO()
        with redirect_stdout(buf):
            frame = monitor.watch_loop(self.db_path, daily_cap=100, driver="safari", once=True)
        self.assertIn("JobPilot 实时监控看板", frame)
        self.assertIn("首联:1", frame)
        self.assertIn("示例云帆科技", frame)
        self.assertIn("今日首联进度", frame)

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            cli.main(["--database", str(self.db_path), "pipeline"])
        pipe = json.loads(buf2.getvalue())
        self.assertEqual(pipe["funnel"]["contacted"], 1)


if __name__ == "__main__":
    unittest.main()
