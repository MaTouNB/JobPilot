from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

from jobpilot import db as jdb
from jobpilot import store
from jobpilot.drivers import run_browser
from jobpilot.lock import browser_lock

Runner = Callable[[dict[str, Any]], dict[str, Any]]


def _canonical_items(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    cleaned = []
    for item in items or []:
        cleaned.append(
            {
                "chat_id": str(item.get("chat_id") or ""),
                "recruiter": str(item.get("recruiter") or "").strip(),
                "company": str(item.get("company") or "").strip(),
                "role": str(item.get("role") or "").strip(),
                "preview": str(item.get("preview") or "").strip(),
                "time_text": str(item.get("time_text") or "").strip(),
                "unread_count": int(item.get("unread_count") or 0),
                "job_url": str(item.get("job_url") or "").strip(),
            }
        )
    cleaned.sort(key=lambda x: (x["chat_id"], x["company"], x["recruiter"]))
    return cleaned


def snapshot_fingerprint(items: list[dict[str, Any]] | None) -> str:
    encoded = json.dumps(_canonical_items(items), ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def poll_once(
    db: sqlite3.Connection,
    runner: Runner = run_browser,
    lock_wait: float = 2.0,
    lock_file: str | Path | None = None,
) -> dict[str, Any]:
    """Read unread BOSS chats without invoking any LLM; enqueue reply tasks only on changes."""
    prev = store.get_watcher_state(db)
    try:
        with browser_lock(wait_seconds=lock_wait, lock_file=lock_file):
            result = runner({"kind": "unread"})
    except ValueError as error:
        reason = str(error)
        with db:
            store.save_watcher_state(
                db, prev["last_fingerprint"], prev["last_snapshot"], "busy", blocked_reason=reason
            )
        return {"state": "busy", "changed": False, "enqueued": [], "blocked": False, "reason": reason}

    state = result.get("state") or ("disconnected" if result.get("error") else "unknown")
    if state != "signed_in" or result.get("error"):
        reason = result.get("error") or f"BOSS 会话状态异常：{state}"
        with db:
            store.save_watcher_state(
                db, prev["last_fingerprint"], prev["last_snapshot"], state, blocked_reason=reason
            )
        return {"state": state, "changed": False, "enqueued": [], "blocked": True, "reason": reason}

    items = _canonical_items(result.get("items") or [])
    fp = snapshot_fingerprint(items)
    if fp == prev["last_fingerprint"]:
        with db:
            store.save_watcher_state(db, fp, items, "signed_in", blocked_reason="")
        return {"state": "signed_in", "changed": False, "enqueued": [], "blocked": False}

    prev_map = {
        item.get("chat_id"): (
            int(item.get("unread_count") or 0),
            str(item.get("preview") or ""),
            str(item.get("time_text") or ""),
        )
        for item in prev.get("last_snapshot") or []
    }
    enqueued = []
    with db:
        for item in items:
            sig = (item["unread_count"], item["preview"], item["time_text"])
            if prev_map.get(item["chat_id"]) == sig:
                continue
            token_src = f"{item['chat_id']}|{item['unread_count']}|{item['preview']}|{item['time_text']}"
            token = "unread-" + hashlib.sha256(token_src.encode("utf-8")).hexdigest()[:24]
            task = store.enqueue_task(
                db,
                kind="reply",
                payload=item,
                token=token,
                draft_text="",
            )
            enqueued.append(task)
        store.save_watcher_state(db, fp, items, "signed_in", blocked_reason="")
    return {"state": "signed_in", "changed": True, "enqueued": enqueued, "blocked": False}


def run_loop(
    db_path: str | Path,
    interval: float = 45.0,
    max_ticks: int | None = None,
    runner: Runner = run_browser,
    lock_file: str | Path | None = None,
) -> list[dict[str, Any]]:
    jdb.migrate(db_path)
    ticks = 0
    results = []
    while max_ticks is None or ticks < max_ticks:
        with closing(jdb.connect(db_path)) as db:
            outcome = poll_once(db, runner=runner, lock_file=lock_file)
        results.append(outcome)
        ticks += 1
        if outcome.get("blocked"):
            break
        if max_ticks is not None and ticks >= max_ticks:
            break
        time.sleep(interval)
    return results
