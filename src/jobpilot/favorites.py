from __future__ import annotations

import json
import random
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable

from jobpilot import browser, state_machine
from jobpilot import db as jdb
from jobpilot.drivers import run_browser

Runner = Callable[[dict[str, Any]], dict[str, Any]]


def _find_job(db: sqlite3.Connection, record: dict[str, Any]) -> int | None:
    keys = jdb.import_keys(record)
    row = db.execute(
        f"SELECT id FROM jobs WHERE platform='BOSS' AND external_key IN ({','.join('?' * len(keys))})",
        keys,
    ).fetchone()
    return int(row["id"]) if row else None


def sync_favorites(
    db: sqlite3.Connection,
    *,
    wave_file: Path,
    runner: Runner = run_browser,
    lock_file: Path | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """读取 BOSS「感兴趣」收藏列表，入库并标为已入选，再生成待填写话术的首联文件。"""
    items = browser.handle(db, {"kind": "favorites"}, runner=runner, lock_file=lock_file)["items"]
    results: list[dict[str, Any]] = []
    stop_reason = ""
    for idx, item in enumerate(items):
        record = dict(item)
        job_id = _find_job(db, record)
        is_new = job_id is None
        if job_id is not None:
            raw = json.loads(jdb.latest_snapshot(db, job_id)["raw"])
            if raw.get("jd_snapshot"):
                record = raw
        if not record.get("jd_snapshot"):
            # 逐个打开详情页读取完整 JD 与公司规模，供 AI 写话术和规模护栏使用
            if idx:
                sleep_fn(random.uniform(2.0, 3.5))
            try:
                record = browser.handle(
                    db, {"kind": "job_detail", "url": item["url"]}, runner=runner, lock_file=lock_file
                )
            except ValueError as err:
                stop_reason = str(err)
                break
            with db:
                jdb.import_records(db, [record], save=True, source="BOSS 收藏")
            job_id = _find_job(db, record)
        with db:
            # 已首联或已结束的岗位保持原阶段，不会被收藏动作回退
            state_machine.ensure_job_state(db, job_id)
            state_machine.try_auto_transition(db, job_id, "shortlisted", reason="用户在 BOSS 收藏")
            stage = state_machine.ensure_job_state(db, job_id)
        results.append(
            {
                "job_id": job_id,
                "is_new": is_new,
                "stage": stage,
                "company": record.get("company") or "",
                "role": record.get("role") or "",
                "city": record.get("city") or "",
                "salary": record.get("salary_display") or item.get("salary") or "",
                "company_scale": record.get("company_scale") or "",
                "recruiter": record.get("recruiter") or "",
                "url": item["url"],
                "jd_snapshot": record.get("jd_snapshot") or "",
            }
        )

    ready = [r["job_id"] for r in results if r["stage"] == "shortlisted"]
    wave_file.parent.mkdir(parents=True, exist_ok=True)
    wave_file.write_text(
        json.dumps(
            {"candidates": [{"job_id": job_id, "intro": ""} for job_id in ready]},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return {
        "favorites": len(items),
        "synced": len(results),
        "new": sum(1 for r in results if r["is_new"]),
        "ready_for_outreach": len(ready),
        "stop_reason": stop_reason,
        "wave_file": str(wave_file),
        "items": results,
    }
