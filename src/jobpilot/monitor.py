from __future__ import annotations

import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from jobpilot import db as jdb
from jobpilot import state_machine, store
from jobpilot.common import now, shanghai_today

STATUS_BADGE = {
    "confirmed": "[OK] 已核验",
    "running": "[>>] 执行中",
    "unknown": "[??] 待核验",
    "failed": "[--] 已跳过/失败",
    "awaiting_approval": "[!!] 待审批",
    "approved": "[++] 已批准",
    "planned": "[..] 待执行",
    "needs_draft": "[~~] 待写草稿",
}


def _short_time(ts: str) -> str:
    raw = str(ts or "")
    if len(raw) >= 19 and raw[10] in ("T", " "):
        return raw[11:19]
    return raw[-8:] if len(raw) >= 8 else raw


def _progress_bar(done: int, total: int, width: int = 24) -> str:
    safe_total = max(1, total)
    ratio = min(1.0, max(0.0, done / safe_total))
    filled = int(round(ratio * width))
    return f"[{'#' * filled}{'-' * (width - filled)}] {done}/{total} ({ratio * 100:.1f}%)"


def collect_snapshot(
    db: sqlite3.Connection,
    daily_cap: int = 150,
    driver: str = "safari",
    rows_limit: int = 10,
) -> dict[str, Any]:
    day = shanghai_today()
    stats = store.daily_stats(db, date_str=day, target=daily_cap)
    watcher_state = store.get_watcher_state(db)
    pipeline = state_machine.pipeline_summary(db, recent_limit=max(6, rows_limit))

    queue_counts: dict[str, int] = {}
    for row in db.execute("SELECT status, COUNT(*) AS c FROM task_queue GROUP BY status"):
        queue_counts[str(row["status"])] = int(row["c"])

    running_tasks = store.list_tasks(db, status="running", limit=3)
    approvals = store.list_tasks(db, status="awaiting_approval", limit=5)
    unknowns = store.list_tasks(db, status="unknown", limit=5)

    today_activity = []
    for row in db.execute(
        """SELECT id, kind, status, stage, payload, draft_text, evidence, updated_at
           FROM task_queue
           WHERE substr(updated_at, 1, 10) = ?
             AND kind IN ('outreach', 'reply', 'verify_unknown', 'approved_action')
           ORDER BY updated_at DESC, id DESC
           LIMIT ?""",
        (day, max(1, int(rows_limit))),
    ).fetchall():
        try:
            payload = json.loads(row["payload"] or "{}")
        except ValueError:
            payload = {}
        today_activity.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "status": row["status"],
                "stage": row["stage"],
                "company": str(payload.get("company") or ""),
                "role": str(payload.get("role") or ""),
                "city": str(payload.get("city") or ""),
                "recruiter": str(payload.get("recruiter") or ""),
                "draft_text": str(row["draft_text"] or ""),
                "evidence": str(row["evidence"] or ""),
                "updated_at": str(row["updated_at"] or ""),
            }
        )

    return {
        "captured_at": now(),
        "date": day,
        "driver": driver,
        "stats": stats,
        "watcher": watcher_state,
        "pipeline": pipeline,
        "queue_counts": queue_counts,
        "running_tasks": running_tasks,
        "approvals": approvals,
        "unknowns": unknowns,
        "today_activity": today_activity,
    }


def render_dashboard(snapshot: dict[str, Any]) -> str:
    stats = snapshot["stats"]
    watcher_state = snapshot["watcher"]
    pipeline = snapshot["pipeline"]
    funnel = pipeline["funnel"]
    qc = snapshot["queue_counts"]

    lines: list[str] = []
    lines.append("=" * 78)
    lines.append(
        f" JobPilot 实时监控看板  |  {snapshot['captured_at']}  |  driver={snapshot['driver']}"
    )
    lines.append("=" * 78)

    sess = watcher_state.get("last_session_state") or "unknown"
    checked = watcher_state.get("last_checked_at") or "尚未轮询"
    blocked = watcher_state.get("blocked_reason") or ""
    lines.append(f" 浏览器状态: {sess:<12}  上次未读轮询: {checked}")
    if blocked:
        lines.append(f" [!] 阻塞提示: {blocked}")

    lines.append("")
    lines.append(f" 今日首联进度: {_progress_bar(stats['confirmed_outreach'], stats['target'])}")
    lines.append(
        f"   已回复: {stats['replies_confirmed']}  |  待补介绍: {stats['pending_intro']}  |  "
        f"待核验: {stats['unknown']}  |  待写草稿: {stats['needs_draft']}  |  待审批: {stats['awaiting_approval']}"
    )

    if snapshot["running_tasks"]:
        lines.append("")
        lines.append(" >>> 正在执行中:")
        for t in snapshot["running_tasks"]:
            p = t["payload"]
            city = f" ({p.get('city')})" if p.get("city") else ""
            lines.append(
                f"   #{t['id']} [{t['kind']}] {p.get('company', '未知公司')} · {p.get('role', '未知岗位')}{city}"
            )

    lines.append("")
    lines.append(f" 岗位状态机漏斗 (总岗位池: {pipeline['total_jobs']})")
    lines.append(
        "   "
        + " -> ".join(
            [
                f"发现:{funnel['discovered']}",
                f"入选:{funnel['shortlisted']}",
                f"首联:{funnel['contacted']}",
                f"沟通:{funnel['chatting']}",
                f"简历请求:{funnel['resume_requested']}",
                f"已送达:{funnel['resume_sent']}",
                f"面试:{funnel['interview']}",
                f"Offer:{funnel['offer']}",
            ]
        )
    )
    lines.append(
        f"   (已跳过:{funnel['skipped']} | 已结束:{funnel['rejected']})   "
        f"队列: draft={qc.get('needs_draft', 0)} planned={qc.get('planned', 0)} "
        f"approval={qc.get('awaiting_approval', 0)} running={qc.get('running', 0)} unknown={qc.get('unknown', 0)}"
    )

    lines.append("")
    lines.append(f" 今日实时投递与沟通明细 ({snapshot['date']}):")
    if snapshot["today_activity"]:
        for item in snapshot["today_activity"]:
            badge = STATUS_BADGE.get(item["status"], item["status"])
            ts = _short_time(item["updated_at"])
            city_part = f"[{item['city']}] " if item["city"] else ""
            recruiter_part = f" ({item['recruiter']})" if item["recruiter"] else ""
            stage_part = f" <{item['stage']}>" if item["stage"] and item["status"] != "confirmed" else ""
            lines.append(
                f"   {ts} {badge:<11} {city_part}{item['company'] or '未知公司'} · {item['role'] or item['kind']}"
                f"{recruiter_part}{stage_part}"
            )
            preview = (item["draft_text"] or item["evidence"]).replace("\n", " ").strip()
            if preview:
                lines.append(f"            └─ {preview[:64]}")
    else:
        lines.append("   (今日暂无投递或回复记录)")

    transitions = pipeline.get("recent_transitions") or []
    if transitions:
        lines.append("")
        lines.append(" 最近状态机流转轨迹:")
        for tr in transitions[:5]:
            ts = _short_time(str(tr.get("changed_at") or ""))
            comp = tr.get("company") or f"job#{tr['job_id']}"
            role = f" · {tr['role']}" if tr.get("role") else ""
            reason = f" ({tr['reason']})" if tr.get("reason") else ""
            lines.append(f"   {ts} {comp}{role}: {tr['from_stage']} -> {tr['to_stage']}{reason}")

    if snapshot["approvals"]:
        lines.append("")
        lines.append(" [!] 待人工审批:")
        for t in snapshot["approvals"]:
            p = t["payload"]
            draft_snippet = (t.get("draft_text") or "").replace("\n", " ").strip()[:50]
            lines.append(
                f"   #{t['id']} [{t['approval_reason']}] {p.get('company', '')} · {p.get('role', '')} -> `jobpilot approve --task-id {t['id']}`"
            )
            if draft_snippet:
                lines.append(f"            └─ 草稿: {draft_snippet}")

    if snapshot["unknowns"]:
        lines.append("")
        lines.append(" [?] 待回查核验:")
        for t in snapshot["unknowns"]:
            p = t["payload"]
            lines.append(f"   #{t['id']} ({t['stage'] or 'unknown'}) {p.get('company', '')} · {p.get('role', '')}")

    lines.append("=" * 78)
    lines.append(" 按 Ctrl+C 退出实时监控（只读模式，不抢占浏览器全局锁）")
    return "\n".join(lines)


def watch_loop(
    db_path: str | Path,
    *,
    daily_cap: int = 150,
    driver: str = "safari",
    interval: float = 2.0,
    rows_limit: int = 10,
    once: bool = False,
) -> str:
    """Render live terminal monitor; with once=True returns a single frame string."""
    jdb.migrate(db_path)
    if once:
        with closing(jdb.connect(db_path)) as db:
            snap = collect_snapshot(db, daily_cap=daily_cap, driver=driver, rows_limit=rows_limit)
        frame = render_dashboard(snap)
        print(frame)
        return frame

    try:
        while True:
            with closing(jdb.connect(db_path)) as db:
                snap = collect_snapshot(db, daily_cap=daily_cap, driver=driver, rows_limit=rows_limit)
            frame = render_dashboard(snap)
            if sys.stdout.isatty():
                sys.stdout.write("\033[2J\033[H")
            sys.stdout.write(frame + "\n")
            sys.stdout.flush()
            time.sleep(max(0.5, float(interval)))
    except KeyboardInterrupt:
        return ""
