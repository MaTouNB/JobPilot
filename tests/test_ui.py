from __future__ import annotations

import json
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from urllib.request import Request, urlopen

from jobpilot import db as jdb
from jobpilot import store, ui


class LiveUiServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "ui_test.sqlite3"
        jdb.migrate(self.db_path)
        with closing(jdb.connect(self.db_path)) as db:
            with db:
                jdb.import_records(
                    db,
                    [
                        {
                            "platform": "BOSS",
                            "platform_job_id": "uijob00001",
                            "url": "https://www.zhipin.com/job_detail/uijob00001.html",
                            "company": "示例星云科技",
                            "role": "AI应用开发工程师",
                            "city": "杭州",
                            "recruiter": "林女士",
                            "jd_snapshot": "Python / Agent",
                        }
                    ],
                    save=True,
                )
                store.enqueue_task(
                    db,
                    kind="reply",
                    job_id=1,
                    payload={"company": "示例星云科技", "role": "AI应用开发工程师", "recruiter": "林女士"},
                    draft_text="原草稿薪资口径",
                    approval_gate="salary_quote",
                )
        self.server = ui.make_server(self.db_path, host="127.0.0.1", port=0, poll_interval=0.5)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _get(self, path: str) -> bytes:
        with urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as resp:
            return resp.read()

    def _post(self, path: str, body: dict) -> dict:
        req = Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_index_and_snapshot_and_sse_stream(self):
        html = self._get("/").decode("utf-8")
        self.assertIn("JobPilot", html)
        self.assertIn("待我拍板", html)

        snap = json.loads(self._get("/api/snapshot").decode("utf-8"))
        self.assertEqual(len(snap["jobs"]), 1)
        self.assertEqual(snap["jobs"][0]["company"], "示例星云科技")
        self.assertEqual(len(snap["approvals"]), 1)

        with urlopen(f"http://127.0.0.1:{self.port}/api/events", timeout=5) as resp:
            line = resp.readline().decode("utf-8")
            self.assertTrue(line.startswith("data: "))
            event_payload = json.loads(line[6:])
            self.assertEqual(event_payload["jobs"][0]["company"], "示例星云科技")

    def test_stage_update_and_inline_draft_approve(self):
        stage_res = self._post("/api/jobs/1/stage", {"to_stage": "interview", "reason": "周五一面"})
        self.assertEqual(stage_res["to_stage"], "interview")

        approve_res = self._post("/api/tasks/1/approve", {"text": "改后的薪资回复口径", "note": "UI 确认"})
        self.assertEqual(approve_res["status"], "approved")
        self.assertEqual(approve_res["draft_text"], "改后的薪资回复口径")

        snap = json.loads(self._get("/api/snapshot").decode("utf-8"))
        self.assertEqual(snap["jobs"][0]["stage"], "interview")
        self.assertEqual(len(snap["approvals"]), 0)
        self.assertEqual(snap["jobs"][0]["history"][0]["reason"], "周五一面")


if __name__ == "__main__":
    unittest.main()
