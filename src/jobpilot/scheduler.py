from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Callable, Iterable

from jobpilot import browser, runlog, state_machine, store
from jobpilot import db as jdb
from jobpilot.common import field
from jobpilot.drivers import run_browser
from jobpilot.lock import browser_lock

Runner = Callable[[dict[str, Any]], dict[str, Any]]


def _ensure_job_record(db: sqlite3.Connection, task: dict[str, Any]) -> int | None:
    payload = task["payload"]
    if task["job_id"]:
        return int(task["job_id"])
    if payload.get("url") and payload.get("company") and payload.get("role"):
        record = {
            "platform": "BOSS",
            "url": payload["url"],
            "company": payload["company"],
            "role": payload["role"],
            "city": payload.get("city", ""),
            "recruiter": payload.get("recruiter", ""),
            "jd_snapshot": payload.get("jd_snapshot", ""),
        }
        jdb.import_records(db, [record], True, "JobPilot 队列入库")
        row = db.execute("SELECT id FROM jobs ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            db.execute("UPDATE task_queue SET job_id=? WHERE id=?", (row["id"], task["id"]))
            return int(row["id"])
    return None


def _execute_verify_unknown(
    db: sqlite3.Connection,
    task: dict[str, Any],
    runner: Runner,
    lock_wait: float,
    lock_file: str | Path | None = None,
) -> tuple[str, str, str]:
    payload = task["payload"]
    parent_id = payload.get("parent_task_id")
    parent_kind = payload.get("parent_kind") or ""
    intro_or_text = (task["draft_text"] or "").strip()

    try:
        with browser_lock(wait_seconds=lock_wait, lock_file=lock_file):
            chat_data = runner(
                {
                    "kind": "read_chat",
                    "company": payload.get("company"),
                    "role": payload.get("role"),
                    "recruiter": payload.get("recruiter"),
                    "limit": 12,
                }
            )
    except ValueError as error:
        return "unknown", str(error), payload.get("pending_stage") or "unknown"

    if chat_data.get("error"):
        return "unknown", chat_data["error"], payload.get("pending_stage") or "unknown"

    my_texts = [m.get("text", "") for m in chat_data.get("messages") or [] if m.get("sender") == "me"]
    if intro_or_text and any(intro_or_text in text for text in my_texts):
        evidence = f"回查原会话确认本人消息已存在：「{intro_or_text[:50]}」"
        if parent_id:
            store.complete_task(db, parent_id, "confirmed", evidence, stage="completed", enqueue_followup=False)
        return "confirmed", evidence, "completed"

    if parent_kind == "outreach" and intro_or_text:
        default_greeting = (payload.get("default_greeting") or "").strip()
        greeting_seen = (
            not default_greeting
            or any(default_greeting in text for text in my_texts)
            or payload.get("pending_stage") in {"pending_intro", "already_chatting"}
        )
        if greeting_seen:
            try:
                with browser_lock(wait_seconds=lock_wait, lock_file=lock_file):
                    send_res = runner(
                        {
                            "kind": "text",
                            "company": payload.get("company"),
                            "role": payload.get("role"),
                            "recruiter": payload.get("recruiter"),
                            "message": intro_or_text,
                        }
                    )
            except ValueError as error:
                return "unknown", str(error), "pending_intro"
            if send_res.get("error") or not send_res.get("evidence"):
                err = send_res.get("error") or "补发自我介绍未获得回执"
                return "unknown", err, "pending_intro"
            evidence = f"回查后已补发自我介绍并核验：{send_res['evidence']}"
            if parent_id:
                store.complete_task(db, parent_id, "confirmed", evidence, stage="completed", enqueue_followup=False)
            return "confirmed", evidence, "completed"

    return "unknown", "回查原会话未发现目标消息，需人工或下轮继续核对", payload.get("pending_stage") or "unknown"


def _execute_reply(
    task: dict[str, Any],
    runner: Runner,
    lock_wait: float,
    lock_file: str | Path | None = None,
) -> tuple[str, str, str]:
    payload = task["payload"]
    message = (task["draft_text"] or "").strip()
    if not message:
        return "failed", "回复正文为空", ""
    req: dict[str, Any] = {
        "kind": "text",
        "message": message,
        "company": payload.get("company"),
        "role": payload.get("role"),
        "recruiter": payload.get("recruiter"),
    }
    if payload.get("url"):
        req["url"] = payload["url"]
    try:
        with browser_lock(wait_seconds=lock_wait, lock_file=lock_file):
            res = runner(req)
    except ValueError as error:
        return "unknown", str(error), "unknown"
    if res.get("error") or not res.get("evidence"):
        return "unknown", res.get("error") or "回复发送结果未知", "unknown"
    return "confirmed", res["evidence"], "replied"


def run_once(
    db: sqlite3.Connection,
    runner: Runner = run_browser,
    output_root: str | Path = "output",
    lock_wait: float = 5.0,
    lock_file: str | Path | None = None,
    exclude_ids: Iterable[int] | None = None,
    dedup_index: dict[str, dict[Any, set[str]]] | None = None,
    allow_micro: bool = False,
) -> dict[str, Any] | None:
    """Claim and execute the highest-priority runnable task from the queue."""
    with db:
        task = store.claim_next_executable_task(db, exclude_ids=exclude_ids)
    if task is None:
        return None

    kind = task["kind"]
    payload = task["payload"]
    status = "unknown"
    evidence = ""
    stage = ""

    try:
        if kind == "verify_unknown":
            with db:
                status, evidence, stage = _execute_verify_unknown(db, task, runner, lock_wait, lock_file=lock_file)
        elif kind == "reply":
            status, evidence, stage = _execute_reply(task, runner, lock_wait, lock_file=lock_file)
        elif kind == "outreach":
            if dedup_index is not None:
                dup = store.check_duplicate(dedup_index, payload)
                if dup["duplicate"]:
                    status = "failed"
                    evidence = "命中跨源只读去重，跳过重复首联：" + ", ".join(dup["sources"])
                    stage = "dedup_skipped"
            if not evidence:
                with db:
                    job_id = _ensure_job_record(db, task)
                if not job_id:
                    status, evidence, stage = "failed", "缺少有效的岗位记录（job_id 或 url/company/role）", ""
                else:
                    res = browser.handle(
                        db,
                        {
                            "kind": "outreach",
                            "job_id": job_id,
                            "token": task["token"],
                            "intro": task["draft_text"],
                            "default_greeting": payload.get("default_greeting") or "",
                            "require_greeting": bool(payload.get("require_greeting", False)),
                            "allow_micro": allow_micro,
                        },
                        runner=runner,
                        lock_wait=lock_wait,
                        lock_file=lock_file,
                    )
                    status = res["status"]
                    evidence = res["evidence"]
                    stage = res.get("stage") or ""
        elif kind == "approved_action":
            action_kind = field(payload, "action_kind")
            req: dict[str, Any] = {
                "kind": action_kind,
                "job_id": task["job_id"],
                "token": task["token"],
                "confirmed": True,
            }
            if action_kind == "text":
                req["message"] = task["draft_text"] or payload.get("message", "")
            res = browser.handle(db, req, runner=runner, lock_wait=lock_wait, lock_file=lock_file)
            status = res["status"]
            evidence = res["evidence"]
            stage = action_kind
        elif kind == "search":
            res = browser.handle(
                db,
                {
                    "kind": "search",
                    "cities": payload.get("cities", []),
                    "keywords": payload.get("keywords", []),
                    "limit": payload.get("limit"),
                },
                runner=runner,
                lock_wait=lock_wait,
                lock_file=lock_file,
            )
            rep = res.get("report") or {}
            status = "confirmed"
            evidence = (
                f"搜索完成：新增 {rep.get('added', 0)}，重复 {rep.get('duplicate', 0)}，"
                f"问题 {len(res.get('problems') or [])}"
            )
            stage = "searched"
    except ValueError as error:
        status = "unknown" if kind in {"outreach", "reply", "approved_action"} else "failed"
        evidence = str(error)
        stage = stage or "error"

    with db:
        updated = store.complete_task(
            db,
            task["id"],
            status=status,
            evidence=evidence,
            stage=stage,
            enqueue_followup=(status == "unknown" and kind != "verify_unknown"),
        )
        if status == "confirmed":
            if kind == "outreach" or (kind == "verify_unknown" and payload.get("parent_kind") == "outreach"):
                state_machine.try_auto_transition(
                    db, updated.get("job_id"), "contacted", reason="两步首联核验通过", evidence=evidence
                )
            elif kind == "reply":
                state_machine.try_auto_transition(
                    db, updated.get("job_id"), "chatting", reason="已回复对方消息", evidence=evidence
                )

    if kind in {"outreach", "reply", "approved_action", "verify_unknown"}:
        runlog.append_boss_event(
            {
                "action_id": task["token"],
                "task_id": task["id"],
                "kind": kind,
                "status": status,
                "stage": stage,
                "company": payload.get("company", ""),
                "role": payload.get("role", ""),
                "recruiter": payload.get("recruiter", ""),
                "city": payload.get("city", ""),
                "job_url": payload.get("url", ""),
                "message": task["draft_text"],
                "evidence": evidence,
            },
            output_root=output_root,
        )

    return updated


def drain(
    db: sqlite3.Connection,
    max_tasks: int = 10,
    runner: Runner = run_browser,
    output_root: str | Path = "output",
    write_human_log: bool = True,
    dedup_index: dict[str, dict[Any, set[str]]] | None = None,
    session_state: str = "signed_in",
    lock_file: str | Path | None = None,
    daily_target: int = 150,
    allow_micro: bool = False,
) -> dict[str, Any]:
    """Execute up to max_tasks in priority order and optionally append a Markdown run log."""
    if dedup_index is None:
        dedup_index = store.build_dedup_index(db, jsonl_dirs=[Path(output_root) / "boss"])

    executed = []
    exclude_ids: set[int] = set()
    for _ in range(max_tasks):
        before_ids = {row["id"] for row in db.execute("SELECT id FROM task_queue WHERE kind='verify_unknown'")}
        result = run_once(
            db,
            runner=runner,
            output_root=output_root,
            lock_file=lock_file,
            exclude_ids=exclude_ids,
            dedup_index=dedup_index,
            allow_micro=allow_micro,
        )
        if result is None:
            break
        executed.append(result)
        after_ids = {row["id"] for row in db.execute("SELECT id FROM task_queue WHERE kind='verify_unknown'")}
        exclude_ids |= after_ids - before_ids

    log_path = None
    if write_human_log:
        outreach_items = []
        reply_items = []
        pending_items = []
        for item in executed:
            payload = item["payload"]
            if item["kind"] == "outreach" or (
                item["kind"] == "verify_unknown" and payload.get("parent_kind") == "outreach"
            ):
                outreach_items.append(
                    {
                        "company": payload.get("company", ""),
                        "role": payload.get("role", ""),
                        "status": item["status"],
                        "intro": item["draft_text"],
                    }
                )
            elif item["kind"] == "reply":
                reply_items.append(
                    {
                        "company": payload.get("company", ""),
                        "recruiter": payload.get("recruiter", ""),
                        "status": item["status"],
                        "summary": item["evidence"],
                    }
                )
            if item["status"] == "unknown":
                pending_items.append(
                    f"任务 #{item['id']}（{payload.get('company', '')} · {payload.get('role', '')}）：{item['evidence']}"
                )

        approvals = [
            f"任务 #{t['id']}（{t['kind']} / {t['approval_reason']}）：{t['payload'].get('company', '')} · {t['payload'].get('role', '')}"
            for t in store.list_tasks(db, status="awaiting_approval")
        ]
        stats = store.daily_stats(db, target=daily_target)
        log_path = runlog.append_human_log(
            {
                "session_state": session_state,
                "stats": stats,
                "outreach_items": outreach_items,
                "reply_items": reply_items,
                "pending_items": pending_items,
                "approvals": approvals,
            },
            output_root=output_root,
        )

    return {"executed": executed, "log_path": str(log_path) if log_path else None}
