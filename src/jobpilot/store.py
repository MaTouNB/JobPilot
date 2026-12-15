from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from jobpilot.common import field, now, shanghai_today
from jobpilot.state_machine import validate_task_transition

PRIORITIES: dict[str, int] = {
    "verify_unknown": 1,
    "reply": 2,
    "approved_action": 3,
    "outreach": 4,
    "search": 5,
}

APPROVAL_GATES: set[str] = {
    "attachment",
    "salary_quote",
    "contact_share",
    "interview_schedule",
    "relocation",
    "resume_edit",
    "feedback",
}


def _norm_text(value: str) -> str:
    return re.sub(r"\s+", "", (value or "").casefold()).removesuffix("市")


def normalize_url(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return raw
        query = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith("utm_")
        ]
        return urlunsplit(
            (parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip("/") or "/", urlencode(sorted(query)), "")
        )
    except ValueError:
        return raw


def extract_boss_job_id(url_or_id: str) -> str:
    raw = (url_or_id or "").strip()
    if not raw:
        return ""
    match = re.search(r"/job_detail/([\w-]+)\.html", raw)
    if match:
        return match.group(1)
    if re.fullmatch(r"[\w-]{10,}", raw):
        return raw
    return ""


def _add_record_to_index(index: dict[str, dict[Any, set[str]]], record: Any, source_label: str) -> None:
    if not isinstance(record, dict):
        return
    url = normalize_url(field(record, "url") or field(record, "job_url"))
    job_id = (
        extract_boss_job_id(field(record, "platform_job_id"))
        or extract_boss_job_id(field(record, "job_id"))
        or extract_boss_job_id(url)
        or extract_boss_job_id(field(record, "id"))
    )
    if job_id:
        index["job_ids"].setdefault(job_id, set()).add(source_label)
    if url:
        index["urls"].setdefault(url, set()).add(source_label)
    company = _norm_text(field(record, "company"))
    role = _norm_text(field(record, "role"))
    city = _norm_text(field(record, "city"))
    recruiter = _norm_text(field(record, "recruiter"))
    if company and role:
        index["signatures"].setdefault((company, role, city), set()).add(source_label)
    if company and recruiter:
        index["recruiters"].setdefault((company, recruiter), set()).add(source_label)


def build_dedup_index(
    db: sqlite3.Connection | None = None,
    ledger_paths: Iterable[str | Path] = (),
    jsonl_dirs: Iterable[str | Path] = (),
) -> dict[str, dict[Any, set[str]]]:
    """Build multi-source deduplication index across SQLite, JSONL logs, and optional readonly ledgers."""
    index: dict[str, dict[Any, set[str]]] = {
        "job_ids": {},
        "urls": {},
        "signatures": {},
        "recruiters": {},
    }

    for path in ledger_paths:
        p = Path(path)
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = data.get("records") if isinstance(data, dict) else data
        if isinstance(rows, list):
            for rec in rows:
                _add_record_to_index(index, rec, f"ledger:{p.name}")

    for directory in jsonl_dirs:
        d = Path(directory)
        if not d.is_dir():
            continue
        for file in sorted(d.glob("*.jsonl")):
            try:
                lines = file.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if (
                    rec.get("kind") in {"outreach_blocked"}
                    or rec.get("status") == "failed"
                    or rec.get("stage")
                    in {
                        "error",
                        "dedup_skipped",
                        "micro_company_skipped",
                        "small_unfunded_skipped",
                        "small_angel_skipped",
                        "junk_company_skipped",
                        "junk_role_skipped",
                    }
                ):
                    continue
                _add_record_to_index(index, rec, f"jsonl:{d.name}/{file.name}")

    if db is not None:
        for row in db.execute(
            """SELECT j.external_key, s.raw FROM jobs j
               JOIN snapshots s ON s.id=(SELECT MAX(id) FROM snapshots WHERE job_id=j.id)
               WHERE EXISTS(
                   SELECT 1 FROM platform_actions pa WHERE pa.job_id=j.id AND pa.status IN ('confirmed','unknown')
               ) OR EXISTS(
                   SELECT 1 FROM task_queue tq WHERE tq.job_id=j.id AND tq.kind='outreach'
                     AND tq.status IN ('running','confirmed','unknown')
               )"""
        ):
            try:
                rec = json.loads(row["raw"])
            except ValueError:
                rec = {}
            _add_record_to_index(index, rec, "sqlite:active")
            ext = row["external_key"] or ""
            if ext.startswith("job:"):
                index["job_ids"].setdefault(ext[4:], set()).add("sqlite:active")

        for row in db.execute(
            """SELECT payload FROM task_queue
               WHERE kind='outreach' AND status IN ('running','confirmed','unknown')"""
        ):
            try:
                rec = json.loads(row["payload"])
            except ValueError:
                continue
            _add_record_to_index(index, rec, "sqlite:queue")

    return index


def check_duplicate(index: dict[str, dict[Any, set[str]]], record: dict[str, Any]) -> dict[str, Any]:
    url = normalize_url(field(record, "url") or field(record, "job_url"))
    job_id = (
        extract_boss_job_id(field(record, "platform_job_id"))
        or extract_boss_job_id(field(record, "job_id"))
        or extract_boss_job_id(url)
        or extract_boss_job_id(field(record, "id"))
    )
    strong_sources: set[str] = set()
    if job_id and job_id in index["job_ids"]:
        strong_sources |= index["job_ids"][job_id]
    if url and url in index["urls"]:
        strong_sources |= index["urls"][url]
    if strong_sources:
        return {"duplicate": True, "match_kind": "strong", "sources": sorted(strong_sources)}

    company = _norm_text(field(record, "company"))
    role = _norm_text(field(record, "role"))
    city = _norm_text(field(record, "city"))
    recruiter = _norm_text(field(record, "recruiter"))
    suspected: set[str] = set()
    if company and role and (company, role, city) in index["signatures"]:
        suspected |= index["signatures"][(company, role, city)]
    if company and recruiter and (company, recruiter) in index["recruiters"]:
        suspected |= index["recruiters"][(company, recruiter)]
    if suspected:
        return {"duplicate": False, "match_kind": "suspected", "sources": sorted(suspected)}

    return {"duplicate": False, "match_kind": "none", "sources": []}


def _decode_task(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    try:
        item["payload"] = json.loads(item["payload"] or "{}")
    except ValueError:
        item["payload"] = {}
    return item


def enqueue_task(
    db: sqlite3.Connection,
    kind: str,
    payload: dict[str, Any],
    job_id: int | None = None,
    token: str | None = None,
    draft_text: str = "",
    approval_gate: str | None = None,
    force_approval: bool = False,
) -> dict[str, Any]:
    if kind not in PRIORITIES:
        raise ValueError(f"不支持的任务类型：{kind}")
    token = token or str(uuid4())
    existing = db.execute("SELECT * FROM task_queue WHERE token=?", (token,)).fetchone()
    if existing:
        decoded = _decode_task(existing)
        assert decoded is not None
        return decoded

    needs_approval = bool(force_approval or kind == "approved_action" or (approval_gate in APPROVAL_GATES))
    if kind == "outreach" and not force_approval and not approval_gate:
        needs_approval = False

    draft_clean = (draft_text or "").strip()
    if kind in {"outreach", "reply"} and not draft_clean:
        status = "needs_draft"
    elif needs_approval:
        status = "awaiting_approval"
    else:
        status = "planned"

    ts = now()
    reason = approval_gate or ("敏感操作需本人确认" if needs_approval else "")
    cursor = db.execute(
        """INSERT INTO task_queue(
               kind, priority, status, job_id, token, requires_approval, approval_reason,
               payload, draft_text, evidence, stage, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?)""",
        (
            kind,
            PRIORITIES[kind],
            status,
            job_id,
            token,
            int(needs_approval),
            reason,
            json.dumps(payload or {}, ensure_ascii=False),
            draft_clean,
            ts,
            ts,
        ),
    )
    task = get_task(db, cursor.lastrowid)
    assert task is not None
    return task


def get_task(db: sqlite3.Connection, task_id: int | None) -> dict[str, Any] | None:
    if task_id is None:
        return None
    return _decode_task(db.execute("SELECT * FROM task_queue WHERE id=?", (task_id,)).fetchone())


def list_tasks(
    db: sqlite3.Connection,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    args: list[Any] = []
    if status:
        clauses.append("status=?")
        args.append(status)
    if kind:
        clauses.append("kind=?")
        args.append(kind)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    args.append(limit)
    rows = db.execute(
        f"SELECT * FROM task_queue{where} ORDER BY priority ASC, id ASC LIMIT ?",
        args,
    ).fetchall()
    return [t for r in rows if (t := _decode_task(r)) is not None]


def next_draft_task(db: sqlite3.Connection) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM task_queue WHERE status='needs_draft' ORDER BY priority ASC, id ASC LIMIT 1"
    ).fetchone()
    return _decode_task(row)


def submit_draft(
    db: sqlite3.Connection,
    task_id: int,
    draft_text: str,
    approval_gate: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    task = get_task(db, task_id)
    if not task:
        raise ValueError(f"任务 #{task_id} 不存在")
    if task["status"] not in {"needs_draft", "planned", "awaiting_approval"}:
        raise ValueError(f"任务 #{task_id} 当前状态为 {task['status']}，不可提交草稿")
    text = (draft_text or "").strip()
    if not text:
        raise ValueError("草稿正文不能为空")

    needs_approval = bool(task["requires_approval"] or (approval_gate in APPROVAL_GATES))
    if task["kind"] == "outreach" and not approval_gate:
        needs_approval = False
    new_status = "awaiting_approval" if needs_approval else "planned"
    validate_task_transition(task["status"], new_status)
    reason = approval_gate or task["approval_reason"] or ("敏感操作需本人确认" if needs_approval else "")
    payload = dict(task["payload"])
    if notes:
        payload["draft_notes"] = notes
    db.execute(
        """UPDATE task_queue
           SET draft_text=?, requires_approval=?, approval_reason=?, status=?, payload=?, updated_at=?
           WHERE id=?""",
        (text, int(needs_approval), reason, new_status, json.dumps(payload, ensure_ascii=False), now(), task_id),
    )
    updated = get_task(db, task_id)
    assert updated is not None
    return updated


def approve_task(db: sqlite3.Connection, task_id: int, note: str = "") -> dict[str, Any]:
    task = get_task(db, task_id)
    if not task:
        raise ValueError(f"任务 #{task_id} 不存在")
    if task["status"] != "awaiting_approval":
        raise ValueError(f"任务 #{task_id} 当前状态为 {task['status']}，不在待审批状态")
    validate_task_transition(task["status"], "approved")
    payload = dict(task["payload"])
    if note:
        payload["approval_note"] = note
    db.execute(
        "UPDATE task_queue SET status='approved', payload=?, updated_at=? WHERE id=?",
        (json.dumps(payload, ensure_ascii=False), now(), task_id),
    )
    updated = get_task(db, task_id)
    assert updated is not None
    return updated


def reject_task(db: sqlite3.Connection, task_id: int, reason: str = "本人取消") -> dict[str, Any]:
    task = get_task(db, task_id)
    if not task:
        raise ValueError(f"任务 #{task_id} 不存在")
    if task["status"] not in {"awaiting_approval", "needs_draft", "planned"}:
        raise ValueError(f"任务 #{task_id} 当前状态为 {task['status']}，不可取消")
    validate_task_transition(task["status"], "failed")
    db.execute(
        "UPDATE task_queue SET status='failed', evidence=?, updated_at=? WHERE id=?",
        (reason, now(), task_id),
    )
    updated = get_task(db, task_id)
    assert updated is not None
    return updated


def claim_next_executable_task(
    db: sqlite3.Connection,
    exclude_ids: Iterable[int] | None = None,
) -> dict[str, Any] | None:
    excluded = set(exclude_ids or ())
    rows = db.execute(
        "SELECT * FROM task_queue WHERE status IN ('planned', 'approved') ORDER BY priority ASC, id ASC"
    ).fetchall()
    for row in rows:
        if row["id"] in excluded:
            continue
        if row["requires_approval"] and row["status"] != "approved":
            continue
        validate_task_transition(row["status"], "running")
        db.execute(
            "UPDATE task_queue SET status='running', updated_at=? WHERE id=?",
            (now(), row["id"]),
        )
        return get_task(db, row["id"])
    return None


def complete_task(
    db: sqlite3.Connection,
    task_id: int,
    status: str,
    evidence: str,
    stage: str = "",
    enqueue_followup: bool = True,
) -> dict[str, Any]:
    if status not in {"confirmed", "failed", "unknown"}:
        raise ValueError(f"无效的终态：{status}")
    task = get_task(db, task_id)
    if not task:
        raise ValueError(f"任务 #{task_id} 不存在")
    validate_task_transition(task["status"], status)
    db.execute(
        "UPDATE task_queue SET status=?, evidence=?, stage=?, updated_at=? WHERE id=?",
        (status, evidence or "", stage or "", now(), task_id),
    )
    updated = get_task(db, task_id)
    assert updated is not None

    if enqueue_followup and status == "unknown" and task["kind"] != "verify_unknown":
        followup_token = f"verify-{task['token']}"
        payload = dict(task["payload"])
        payload.update(
            parent_task_id=task_id,
            parent_kind=task["kind"],
            pending_stage=stage or "unknown",
        )
        enqueue_task(
            db,
            kind="verify_unknown",
            payload=payload,
            job_id=task["job_id"],
            token=followup_token,
            draft_text=task["draft_text"],
        )
    return updated


def get_watcher_state(db: sqlite3.Connection) -> dict[str, Any]:
    row = db.execute("SELECT * FROM watcher_state WHERE id=1").fetchone()
    if row is None:
        return {
            "last_fingerprint": "",
            "last_snapshot": [],
            "last_checked_at": "",
            "last_session_state": "unknown",
            "blocked_reason": "",
        }
    data = dict(row)
    try:
        data["last_snapshot"] = json.loads(data["last_snapshot"] or "[]")
    except ValueError:
        data["last_snapshot"] = []
    return data


def save_watcher_state(
    db: sqlite3.Connection,
    fingerprint: str,
    snapshot: list[dict[str, Any]],
    session_state: str,
    blocked_reason: str = "",
) -> None:
    db.execute(
        """INSERT INTO watcher_state(id, last_fingerprint, last_snapshot, last_checked_at, last_session_state, blocked_reason)
           VALUES (1, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
               last_fingerprint=excluded.last_fingerprint,
               last_snapshot=excluded.last_snapshot,
               last_checked_at=excluded.last_checked_at,
               last_session_state=excluded.last_session_state,
               blocked_reason=excluded.blocked_reason""",
        (
            fingerprint,
            json.dumps(snapshot or [], ensure_ascii=False),
            now(),
            session_state,
            blocked_reason or "",
        ),
    )


def daily_stats(db: sqlite3.Connection, date_str: str | None = None, target: int = 150) -> dict[str, Any]:
    day = date_str or shanghai_today()
    rows = db.execute(
        "SELECT * FROM task_queue WHERE substr(updated_at, 1, 10)=? OR substr(created_at, 1, 10)=?",
        (day, day),
    ).fetchall()
    outreach_confirmed_keys: set[str] = set()
    pending_intro = 0
    unknown_count = 0
    replies_confirmed = 0
    awaiting_approval = 0
    needs_draft = 0
    for row in rows:
        task = _decode_task(row)
        if not task:
            continue
        payload = task["payload"]
        key = payload.get("url") or f"job:{task['job_id']}" or f"task:{task['id']}"
        is_completed_outreach = (task["kind"] == "outreach" and task["status"] == "confirmed") or (
            task["kind"] == "verify_unknown"
            and payload.get("parent_kind") == "outreach"
            and task["status"] == "confirmed"
        )
        if is_completed_outreach and task["updated_at"].startswith(day):
            outreach_confirmed_keys.add(key)
        if task["stage"] == "pending_intro" and task["status"] == "unknown":
            pending_intro += 1
        if task["status"] == "unknown":
            unknown_count += 1
        if task["kind"] == "reply" and task["status"] == "confirmed" and task["updated_at"].startswith(day):
            replies_confirmed += 1
        if task["status"] == "awaiting_approval":
            awaiting_approval += 1
        if task["status"] == "needs_draft":
            needs_draft += 1
    confirmed_outreach = len(outreach_confirmed_keys)
    return {
        "date": day,
        "target": target,
        "confirmed_outreach": confirmed_outreach,
        "remaining": max(0, target - confirmed_outreach),
        "pending_intro": pending_intro,
        "unknown": unknown_count,
        "replies_confirmed": replies_confirmed,
        "awaiting_approval": awaiting_approval,
        "needs_draft": needs_draft,
    }
