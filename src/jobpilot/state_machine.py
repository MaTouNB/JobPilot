from __future__ import annotations

import json
import sqlite3
from typing import Any

from jobpilot.common import now


class InvalidTransitionError(ValueError):
    """Raised when an illegal state machine transition is attempted."""


# ---------------------------------------------------------------------------
# Layer 1: Task Execution State Machine (task_queue.status)
# ---------------------------------------------------------------------------

TASK_STATUSES: tuple[str, ...] = (
    "needs_draft",
    "planned",
    "awaiting_approval",
    "approved",
    "running",
    "confirmed",
    "failed",
    "unknown",
)

TASK_TRANSITIONS: dict[str, set[str]] = {
    "needs_draft": {"planned", "awaiting_approval", "failed"},
    "planned": {"planned", "awaiting_approval", "running", "failed"},
    "awaiting_approval": {"awaiting_approval", "approved", "failed"},
    "approved": {"running", "failed"},
    "running": {"confirmed", "failed", "unknown"},
    "unknown": {"confirmed", "failed", "unknown"},
    "confirmed": set(),
    "failed": set(),
}


def validate_task_transition(current: str, target: str) -> None:
    if current not in TASK_TRANSITIONS:
        raise InvalidTransitionError(f"未知的当前任务状态：{current}")
    if target not in TASK_STATUSES:
        raise InvalidTransitionError(f"未知的目标任务状态：{target}")
    if target not in TASK_TRANSITIONS[current]:
        raise InvalidTransitionError(f"非法任务状态流转：{current} -> {target}")


# ---------------------------------------------------------------------------
# Layer 2: Job Lifecycle Business State Machine (job_states.stage)
# ---------------------------------------------------------------------------

JOB_STAGES: tuple[str, ...] = (
    "discovered",
    "shortlisted",
    "skipped",
    "contacted",
    "chatting",
    "resume_requested",
    "resume_sent",
    "interview",
    "offer",
    "rejected",
)

JOB_STAGE_LABELS: dict[str, str] = {
    "discovered": "已发现",
    "shortlisted": "已入选",
    "skipped": "已跳过",
    "contacted": "已首联",
    "chatting": "沟通中",
    "resume_requested": "已发简历请求",
    "resume_sent": "简历已送达",
    "interview": "面试中",
    "offer": "已获 Offer",
    "rejected": "已结束/婉拒",
}

JOB_STAGE_TRANSITIONS: dict[str, set[str]] = {
    "discovered": {"shortlisted", "skipped", "contacted", "chatting", "rejected"},
    "shortlisted": {"contacted", "skipped", "rejected"},
    "skipped": {"shortlisted", "contacted"},
    "contacted": {"chatting", "resume_requested", "resume_sent", "interview", "rejected"},
    "chatting": {"resume_requested", "resume_sent", "interview", "offer", "rejected"},
    "resume_requested": {"resume_sent", "chatting", "interview", "rejected"},
    "resume_sent": {"chatting", "interview", "offer", "rejected"},
    "interview": {"offer", "rejected"},
    "offer": {"rejected"},
    "rejected": {"chatting"},
}


def validate_job_stage_transition(current: str, target: str) -> None:
    if current not in JOB_STAGE_TRANSITIONS:
        raise InvalidTransitionError(f"未知的当前岗位阶段：{current}")
    if target not in JOB_STAGES:
        raise InvalidTransitionError(f"未知的目标岗位阶段：{target}（可选：{', '.join(JOB_STAGES)}）")
    if current == target:
        return
    if target not in JOB_STAGE_TRANSITIONS[current]:
        raise InvalidTransitionError(
            f"非法岗位阶段流转：{current} -> {target}（允许：{', '.join(sorted(JOB_STAGE_TRANSITIONS[current]))}）"
        )


def ensure_job_state(db: sqlite3.Connection, job_id: int, initial_stage: str = "discovered") -> str:
    row = db.execute("SELECT stage FROM job_states WHERE job_id=?", (job_id,)).fetchone()
    if row is not None:
        return str(row["stage"])
    if initial_stage not in JOB_STAGES:
        raise InvalidTransitionError(f"无效的初始阶段：{initial_stage}")
    ts = now()
    db.execute(
        "INSERT INTO job_states(job_id, stage, note, updated_at) VALUES (?, ?, '', ?)",
        (job_id, initial_stage, ts),
    )
    return initial_stage


def transition_job_stage(
    db: sqlite3.Connection,
    job_id: int,
    to_stage: str,
    *,
    reason: str = "",
    evidence: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """Transition a job's business lifecycle stage with validation and audit history."""
    exists = db.execute("SELECT id FROM jobs WHERE id=?", (job_id,)).fetchone()
    if exists is None:
        raise ValueError(f"岗位 #{job_id} 不存在")

    current = ensure_job_state(db, job_id)
    if to_stage not in JOB_STAGES:
        raise InvalidTransitionError(f"未知的目标岗位阶段：{to_stage}（可选：{', '.join(JOB_STAGES)}）")
    if not force:
        validate_job_stage_transition(current, to_stage)

    ts = now()
    changed = current != to_stage
    if changed:
        db.execute(
            "UPDATE job_states SET stage=?, note=?, updated_at=? WHERE job_id=?",
            (to_stage, reason or "", ts, job_id),
        )
        db.execute(
            """INSERT INTO job_stage_history(job_id, from_stage, to_stage, reason, evidence, changed_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (job_id, current, to_stage, reason or "", evidence or "", ts),
        )
    return {
        "job_id": job_id,
        "from_stage": current,
        "to_stage": to_stage,
        "label": JOB_STAGE_LABELS[to_stage],
        "changed": changed,
        "reason": reason,
        "updated_at": ts,
    }


def try_auto_transition(
    db: sqlite3.Connection,
    job_id: int | None,
    to_stage: str,
    *,
    reason: str = "",
    evidence: str = "",
) -> dict[str, Any] | None:
    """Best-effort lifecycle transition triggered by runtime events (never breaks execution)."""
    if not job_id:
        return None
    try:
        return transition_job_stage(db, int(job_id), to_stage, reason=reason, evidence=evidence, force=False)
    except (InvalidTransitionError, ValueError):
        return None


def pipeline_summary(db: sqlite3.Connection, recent_limit: int = 10) -> dict[str, Any]:
    """Return funnel counts across all JobStages plus recent transitions."""
    counts = {stage: 0 for stage in JOB_STAGES}
    # Backfill jobs without explicit job_states row as discovered
    total_jobs = db.execute("SELECT COUNT(*) AS c FROM jobs").fetchone()["c"]
    explicit_total = 0
    for row in db.execute("SELECT stage, COUNT(*) AS c FROM job_states GROUP BY stage"):
        stage = str(row["stage"])
        if stage in counts:
            counts[stage] = int(row["c"])
            explicit_total += int(row["c"])
    if total_jobs > explicit_total:
        counts["discovered"] += int(total_jobs - explicit_total)

    history = []
    for row in db.execute(
        """SELECT h.id, h.job_id, h.from_stage, h.to_stage, h.reason, h.changed_at,
                  (SELECT s.raw FROM snapshots s WHERE s.job_id = h.job_id ORDER BY s.id DESC LIMIT 1) AS raw
           FROM job_stage_history h
           ORDER BY h.id DESC
           LIMIT ?""",
        (max(1, int(recent_limit)),),
    ).fetchall():
        item = {
            "id": row["id"],
            "job_id": row["job_id"],
            "from_stage": row["from_stage"],
            "to_stage": row["to_stage"],
            "reason": row["reason"],
            "changed_at": row["changed_at"],
            "company": "",
            "role": "",
            "city": "",
        }
        if row["raw"]:
            try:
                rec = json.loads(row["raw"])
                item["company"] = str(rec.get("company") or "")
                item["role"] = str(rec.get("role") or "")
                item["city"] = str(rec.get("city") or "")
            except ValueError:
                pass
        history.append(item)
    return {
        "total_jobs": int(total_jobs),
        "funnel": counts,
        "labels": JOB_STAGE_LABELS,
        "recent_transitions": history,
    }
