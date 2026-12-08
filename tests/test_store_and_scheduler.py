from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jobpilot import db as jdb
from jobpilot import scheduler, store, watcher


class StoreAndSchedulerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "jobpilot.sqlite3"
        jdb.migrate(self.db_path)
        self.db = jdb.connect(self.db_path)
        self.addCleanup(self.db.close)
        self.lock_file = self.root / "browser.lock"
        self.record = {
            "platform": "BOSS",
            "platform_job_id": "demojob000001",
            "role": "AI应用开发工程师",
            "company": "示例星云科技",
            "city": "杭州",
            "recruiter": "林女士",
            "url": "https://www.zhipin.com/job_detail/demojob000001.html",
            "jd_snapshot": "负责 Agent 工作流编排与 Python 后端服务落地。",
        }

    def test_two_step_outreach_and_pending_intro_recovery(self):
        with self.db:
            jdb.import_records(self.db, [self.record], save=True)
            task = store.enqueue_task(
                self.db,
                kind="outreach",
                job_id=1,
                payload={
                    "url": self.record["url"],
                    "company": self.record["company"],
                    "role": self.record["role"],
                    "recruiter": self.record["recruiter"],
                    "city": self.record["city"],
                },
                draft_text="您好，我有 Python 与 Agent 工程落地经验，想了解下该岗位的技术方向？",
            )
        self.assertEqual(task["status"], "planned")
        self.assertEqual(task["requires_approval"], 0)

        calls = []

        def flaky_runner(payload):
            calls.append(payload["kind"])
            if payload["kind"] == "outreach":
                return {
                    "status": "unknown",
                    "stage": "pending_intro",
                    "greeting_evidence": "Boss，您好",
                    "error": "默认招呼已核验，自我介绍未核验，待补发",
                }
            if payload["kind"] == "read_chat":
                return {
                    "header": "示例星云科技 AI应用开发工程师",
                    "messages": [{"sender": "me", "text": "Boss，您好"}],
                }
            if payload["kind"] == "text":
                return {"evidence": "原会话气泡核验：" + payload["message"]}
            raise AssertionError(f"unexpected call: {payload}")

        empty_dedup = store.build_dedup_index(None)
        first_pass = scheduler.drain(
            self.db,
            max_tasks=5,
            runner=flaky_runner,
            output_root=self.root / "out",
            dedup_index=empty_dedup,
            lock_file=self.lock_file,
        )
        self.assertEqual(len(first_pass["executed"]), 1)
        self.assertEqual(first_pass["executed"][0]["status"], "unknown")
        self.assertEqual(first_pass["executed"][0]["stage"], "pending_intro")
        self.assertEqual(store.daily_stats(self.db)["confirmed_outreach"], 0)
        self.assertEqual(store.daily_stats(self.db)["pending_intro"], 1)

        second_pass = scheduler.drain(
            self.db,
            max_tasks=5,
            runner=flaky_runner,
            output_root=self.root / "out",
            dedup_index=empty_dedup,
            lock_file=self.lock_file,
        )
        self.assertEqual(len(second_pass["executed"]), 1)
        self.assertEqual(second_pass["executed"][0]["kind"], "verify_unknown")
        self.assertEqual(second_pass["executed"][0]["status"], "confirmed")
        self.assertEqual(calls, ["outreach", "read_chat", "text"])
        self.assertEqual(store.daily_stats(self.db)["confirmed_outreach"], 1)
        self.assertEqual(store.daily_stats(self.db)["pending_intro"], 0)
        self.assertTrue(Path(second_pass["log_path"]).is_file())

    def test_watcher_preempts_outreach_and_dedups_snapshot(self):
        with self.db:
            jdb.import_records(self.db, [self.record], save=True)
            store.enqueue_task(
                self.db,
                kind="outreach",
                job_id=1,
                payload={"url": self.record["url"], "company": self.record["company"], "role": self.record["role"]},
                draft_text="您好，想了解一下岗位的技术栈与团队规模。",
            )

        unread_items = [
            {
                "chat_id": "chat-demo-001",
                "recruiter": "周先生",
                "company": "示例云图软件",
                "role": "全栈开发工程师",
                "preview": "您好，方便发一份简历看看吗？",
                "time_text": "16:30",
                "unread_count": 1,
                "job_url": "",
            }
        ]

        def mock_runner(payload):
            if payload["kind"] == "unread":
                return {"state": "signed_in", "items": unread_items}
            if payload["kind"] == "text":
                return {"evidence": "回复已送达：" + payload["message"]}
            if payload["kind"] == "outreach":
                return {"status": "confirmed", "stage": "completed", "evidence": "双条核验通过"}
            raise AssertionError(payload)

        poll1 = watcher.poll_once(self.db, runner=mock_runner, lock_file=self.lock_file)
        self.assertTrue(poll1["changed"])
        self.assertEqual(len(poll1["enqueued"]), 1)
        reply_id = poll1["enqueued"][0]["id"]

        poll2 = watcher.poll_once(self.db, runner=mock_runner, lock_file=self.lock_file)
        self.assertFalse(poll2["changed"])
        self.assertEqual(len(poll2["enqueued"]), 0)

        draft_task = store.next_draft_task(self.db)
        self.assertEqual(draft_task["id"], reply_id)
        with self.db:
            store.submit_draft(self.db, reply_id, "好的，我已在 BOSS 发起附件简历发送请求，麻烦同意查看。")

        empty_dedup = store.build_dedup_index(None)
        first = scheduler.run_once(
            self.db, runner=mock_runner, output_root=self.root / "out", dedup_index=empty_dedup, lock_file=self.lock_file
        )
        second = scheduler.run_once(
            self.db, runner=mock_runner, output_root=self.root / "out", dedup_index=empty_dedup, lock_file=self.lock_file
        )
        self.assertEqual(first["kind"], "reply")
        self.assertEqual(first["status"], "confirmed")
        self.assertEqual(second["kind"], "outreach")
        self.assertEqual(second["status"], "confirmed")

    def test_approval_gate_and_readonly_ledger_dedup(self):
        ledger_file = self.root / "history_ledger.json"
        ledger_file.write_text(
            json.dumps(
                {
                    "records": [
                        {
                            "id": "demojob000001",
                            "url": self.record["url"],
                            "company": self.record["company"],
                            "role": self.record["role"],
                            "city": self.record["city"],
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        dedup = store.build_dedup_index(self.db, ledger_paths=[ledger_file])
        dup = store.check_duplicate(dedup, self.record)
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["match_kind"], "strong")
        self.assertIn("ledger:history_ledger.json", dup["sources"])

        with self.db:
            gated = store.enqueue_task(
                self.db,
                kind="reply",
                payload={"company": "示例科技", "recruiter": "陈女士"},
                draft_text="我的期望薪资范围在 XX-XXK。",
                approval_gate="salary_quote",
            )
        self.assertEqual(gated["status"], "awaiting_approval")
        self.assertIsNone(store.claim_next_executable_task(self.db))

        with self.db:
            approved = store.approve_task(self.db, gated["id"], note="本人确认")
        self.assertEqual(approved["status"], "approved")
        claimed = store.claim_next_executable_task(self.db)
        self.assertEqual(claimed["id"], gated["id"])

    def test_direct_outreach_recovery_without_default_greeting(self):
        with self.db:
            jdb.import_records(self.db, [self.record], save=True)
            store.enqueue_task(
                self.db,
                kind="outreach",
                job_id=1,
                payload={
                    "url": self.record["url"],
                    "company": self.record["company"],
                    "role": self.record["role"],
                    "recruiter": self.record["recruiter"],
                    "city": self.record["city"],
                    "default_greeting": "",
                },
                draft_text="看贵司招 Python Agent 开发，这块我平时落地挺熟，方便先线上聊下？",
            )

        def direct_flaky_runner(payload):
            if payload["kind"] == "outreach":
                return {"status": "unknown", "stage": "pending_intro", "error": "直发首联待核验"}
            if payload["kind"] == "read_chat":
                return {"header": "示例星云科技 AI应用开发工程师", "messages": []}
            if payload["kind"] == "text":
                return {"evidence": "原会话气泡核验：" + payload["message"]}
            raise AssertionError(payload)

        empty_dedup = store.build_dedup_index(None)
        scheduler.drain(
            self.db, max_tasks=5, runner=direct_flaky_runner, output_root=self.root / "out", dedup_index=empty_dedup, lock_file=self.lock_file
        )
        second = scheduler.drain(
            self.db, max_tasks=5, runner=direct_flaky_runner, output_root=self.root / "out", dedup_index=empty_dedup, lock_file=self.lock_file
        )
        self.assertEqual(second["executed"][0]["kind"], "verify_unknown")
        self.assertEqual(second["executed"][0]["status"], "confirmed")
        self.assertEqual(store.daily_stats(self.db)["confirmed_outreach"], 1)


if __name__ == "__main__":
    unittest.main()
