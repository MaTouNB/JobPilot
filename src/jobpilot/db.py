from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from jobpilot.common import field, now

SCHEMA_VERSION = 1

SCHEMA_SQL = """
BEGIN;

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    external_key TEXT NOT NULL,
    UNIQUE (platform, external_key)
);

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    fingerprint TEXT NOT NULL,
    raw TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'JSON 导入',
    UNIQUE (job_id, fingerprint)
);

CREATE TABLE IF NOT EXISTS platform_actions (
    token TEXT PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    evidence TEXT NOT NULL,
    started_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_queue (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('verify_unknown', 'reply', 'approved_action', 'outreach', 'search')),
    priority INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'needs_draft', 'planned', 'awaiting_approval', 'approved',
        'running', 'confirmed', 'failed', 'unknown'
    )),
    job_id INTEGER REFERENCES jobs(id),
    token TEXT NOT NULL UNIQUE,
    requires_approval INTEGER NOT NULL DEFAULT 0 CHECK (requires_approval IN (0, 1)),
    approval_reason TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    draft_text TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS task_queue_dispatch ON task_queue(status, priority, id);
CREATE INDEX IF NOT EXISTS task_queue_job ON task_queue(job_id, kind, status);

CREATE TABLE IF NOT EXISTS watcher_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_fingerprint TEXT NOT NULL DEFAULT '',
    last_snapshot TEXT NOT NULL DEFAULT '[]',
    last_checked_at TEXT NOT NULL DEFAULT '',
    last_session_state TEXT NOT NULL DEFAULT 'unknown',
    blocked_reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS job_states (
    job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    stage TEXT NOT NULL DEFAULT 'discovered' CHECK (stage IN (
        'discovered', 'shortlisted', 'skipped', 'contacted', 'chatting',
        'resume_requested', 'resume_sent', 'interview', 'offer', 'rejected'
    )),
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_stage_history (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    from_stage TEXT NOT NULL,
    to_stage TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '',
    changed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS job_stage_history_job ON job_stage_history(job_id, id);

PRAGMA user_version = 1;
COMMIT;
"""


def connect(path: str | Path) -> sqlite3.Connection:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def migrate(path: str | Path) -> None:
    with closing(connect(path)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version <= SCHEMA_VERSION:
            db.executescript(SCHEMA_SQL)
        else:
            # Allow existing compatible databases that already have all required tables
            tables = {
                row["name"]
                for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            required = {"jobs", "snapshots", "platform_actions", "task_queue", "watcher_state"}
            if not required.issubset(tables):
                raise RuntimeError(
                    f"数据库版本 ({version}) 高于当前程序支持版本 ({SCHEMA_VERSION}) 且缺少核心表"
                )


def normalized_url(value: str) -> str:
    url = urlsplit(value)
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
        raise ValueError("岗位网址需为有效的 HTTP 或 HTTPS 地址")
    query = [
        (key, val)
        for key, val in parse_qsl(url.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
    ]
    return urlunsplit((url.scheme, url.netloc.lower(), url.path.rstrip("/") or "/", urlencode(sorted(query)), ""))


def import_keys(record: dict[str, Any]) -> tuple[str, ...]:
    external_id = field(record, "platform_job_id")
    url = field(record, "url")
    if url:
        url = "url:" + normalized_url(url)
    if external_id:
        return ("job:" + external_id, url) if url else ("job:" + external_id,)
    if url:
        return (url,)
    source_id = field(record, "id")
    if source_id:
        return ("source:" + source_id,)
    raise ValueError("需要平台岗位 ID、网址或来源记录 ID")


def _import_index(db: sqlite3.Connection):
    identities: dict[tuple[str, str], set[int]] = defaultdict(set)
    strong_keys: dict[int, set[str]] = defaultdict(set)
    snapshots: set[tuple[int, str]] = set()
    for row in db.execute(
        """SELECT j.id, j.platform, j.external_key, s.fingerprint, s.raw
           FROM jobs j LEFT JOIN snapshots s ON s.job_id=j.id"""
    ):
        job_id, platform = row["id"], row["platform"]
        keys: tuple[str, ...] = (row["external_key"],)
        if row["fingerprint"]:
            snapshots.add((job_id, row["fingerprint"]))
            try:
                keys += import_keys(json.loads(row["raw"]))
            except ValueError:
                pass
        for key in keys:
            identities[(platform, key)].add(job_id)
            if key.startswith("job:"):
                strong_keys[job_id].add(key)
    return identities, strong_keys, snapshots


def import_records(
    db: sqlite3.Connection,
    payload: list[dict[str, Any]] | dict[str, Any],
    save: bool = True,
    source: str = "JSON 导入",
) -> dict[str, Any]:
    rows = payload.get("records") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("JSON 应为岗位数组，或包含 records 数组的对象")
    report: dict[str, Any] = {
        "total": len(rows),
        "added": 0,
        "duplicate": 0,
        "updated": 0,
        "review": 0,
        "invalid": 0,
        "errors": [],
        "warnings": [],
    }
    identities, strong_keys, seen_snapshots = _import_index(db)
    for index, record in enumerate(rows, 1):
        try:
            if not isinstance(record, dict) or not all(field(record, key) for key in ("company", "role")):
                raise ValueError("需要公司名和岗位名")
            platform = field(record, "platform").casefold()
            if not platform:
                raise ValueError("需要岗位来源平台")
            if platform in {"boss", "boss直聘"}:
                platform = "BOSS"
            keys = import_keys(record)
            raw = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
            fingerprint = hashlib.sha256(raw.encode()).hexdigest()
        except ValueError as error:
            report["invalid"] += 1
            report["errors"].append({"row": index, "message": str(error)})
            continue

        primary = (platform, keys[0])
        candidates = identities[primary]
        if not candidates and len(keys) == 2:
            candidates = {job for job in identities[(platform, keys[1])] if not strong_keys[job]}
        if len(candidates) > 1:
            report["review"] += 1
            report["warnings"].append({"row": index, "message": "网址对应多个岗位，请补充平台岗位 ID 后再导入"})
            continue
        job_id = next(iter(candidates), None)
        if (job_id, fingerprint) in seen_snapshots:
            report["duplicate"] += 1
        else:
            report["updated" if job_id is not None else "added"] += 1
            if job_id is None:
                job_id = (
                    db.execute("INSERT INTO jobs(platform, external_key) VALUES (?, ?)", primary).lastrowid
                    if save
                    else -index
                )
                if save and job_id is not None:
                    db.execute(
                        "INSERT OR IGNORE INTO job_states(job_id, stage, note, updated_at) VALUES (?, 'discovered', '', ?)",
                        (job_id, now()),
                    )
            if save:
                db.execute(
                    "INSERT INTO snapshots(job_id, fingerprint, raw, imported_at, source) VALUES (?, ?, ?, ?, ?)",
                    (job_id, fingerprint, raw, now(), source),
                )
        for key in keys:
            identities[(platform, key)].add(job_id)
            if key.startswith("job:"):
                strong_keys[job_id].add(key)
        seen_snapshots.add((job_id, fingerprint))
        if keys[0].startswith("source:") or not field(record, "jd_snapshot"):
            report["review"] += 1
    return report


def latest_snapshot(db: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    row = db.execute(
        "SELECT * FROM snapshots WHERE job_id=? ORDER BY id DESC LIMIT 1",
        (job_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"岗位 #{job_id} 不存在或缺少快照")
    return dict(row)


def list_jobs(db: sqlite3.Connection, limit: int = 50, city: str = "") -> list[dict[str, Any]]:
    rows = db.execute(
        """SELECT j.id, j.platform, j.external_key, s.raw, s.imported_at, s.source
           FROM jobs j
           JOIN snapshots s ON s.id = (SELECT MAX(id) FROM snapshots WHERE job_id = j.id)
           ORDER BY j.id DESC
           LIMIT ?""",
        (max(1, int(limit)) * 3 if city else max(1, int(limit)),),
    ).fetchall()
    city_clean = city.strip().removesuffix("市")
    items = []
    for row in rows:
        try:
            raw = json.loads(row["raw"])
        except ValueError:
            raw = {}
        if city_clean and city_clean not in str(raw.get("city") or ""):
            continue
        items.append(
            {
                "job_id": row["id"],
                "platform": row["platform"],
                "external_key": row["external_key"],
                "imported_at": row["imported_at"],
                "source": row["source"],
                "record": raw,
            }
        )
        if len(items) >= limit:
            break
    return items
