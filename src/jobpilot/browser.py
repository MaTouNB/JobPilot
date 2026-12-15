from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import UUID

from jobpilot import db as jdb
from jobpilot.common import field, now
from jobpilot.drivers import run_browser
from jobpilot.lock import browser_lock

Runner = Callable[[dict[str, Any]], dict[str, Any]]


def _selection(data: dict[str, Any], name: str) -> list[str]:
    values = data.get(name)
    if not isinstance(values, list) or not values or not all(isinstance(v, str) and v.strip() for v in values):
        raise ValueError("请选择关键词和城市")
    return list(dict.fromkeys(v.strip() for v in values))


def _positive_id(data: dict[str, Any], key: str) -> int:
    raw = data.get(key)
    try:
        val = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"缺少有效的 {key}") from exc
    if val <= 0:
        raise ValueError(f"{key} 必须为正整数")
    return val


def _required(data: dict[str, Any], key: str, label: str) -> str:
    val = field(data, key)
    if not val:
        raise ValueError(f"缺少必填项：{label}")
    return val


def _validated_job_url(record: dict[str, Any]) -> str:
    url = urlsplit(field(record, "url"))
    if (
        url.scheme != "https"
        or url.netloc != "www.zhipin.com"
        or not re.fullmatch(r"/job_detail/[\w-]+\.html", url.path)
    ):
        raise ValueError("该记录缺少可核对的 BOSS 原始岗位网址")
    return url.geturl()


def handle(
    db: sqlite3.Connection,
    data: dict[str, Any],
    runner: Runner = run_browser,
    lock_wait: float = 0.0,
    lock_file: str | Path | None = None,
) -> dict[str, Any]:
    """Execute a locked, idempotent browser action against BOSS Zhipin."""
    with browser_lock(wait_seconds=lock_wait, lock_file=lock_file):
        kind = field(data, "kind")
        if kind in {"search", "login", "status", "unread", "read_chat", "job_detail", "inspect_dom", "mark_not_interested"}:
            task: dict[str, Any] = {"kind": kind}
            if kind == "search":
                task.update(keywords=_selection(data, "keywords"), cities=_selection(data, "cities"))
                for key in (
                    "limit",
                    "scale",
                    "stage",
                    "degree",
                    "experience",
                    "filter_company",
                    "allow_micro",
                    "allow_unfunded_small",
                    "allow_angel_small",
                    "allow_junk",
                    "junk_path",
                ):
                    if data.get(key) is not None:
                        task[key] = data[key]
            elif kind == "job_detail":
                task["url"] = _validated_job_url(data)
                if data.get("fetch_company_page"):
                    task["fetch_company_page"] = True
                if data.get("junk_path"):
                    task["junk_path"] = str(data["junk_path"])
            elif kind == "read_chat":
                for key in ("url", "company", "role", "recruiter", "limit"):
                    if data.get(key) is not None:
                        task[key] = data[key]
            elif kind == "mark_not_interested":
                for key in (
                    "company",
                    "recruiter",
                    "preview_hint",
                    "tab_scope",
                    "preferred_reasons",
                    "record_junk_company",
                    "junk_reason",
                    "junk_path",
                    "load_scrolls",
                ):
                    if data.get(key) is not None:
                        task[key] = data[key]
            result = runner(task)
            if result.get("error"):
                raise ValueError(result["error"])
            if kind == "search":
                with db:
                    result["report"] = jdb.import_records(db, result.pop("records"), True, "BOSS 岗位搜索")
            return result

        if kind == "greet":
            raise ValueError("已停用单独默认招呼，请使用两步首联 outreach（立即沟通 + 补发自我介绍）")

        if kind == "outreach":
            job_id = _positive_id(data, "job_id")
            record = json.loads(jdb.latest_snapshot(db, job_id)["raw"])
            intro = _required(data, "intro", "自我介绍正文")
            task = {
                "kind": "outreach",
                "url": _validated_job_url(record),
                "company": field(record, "company"),
                "role": field(record, "role"),
                "recruiter": field(record, "recruiter"),
                "intro": intro,
                "default_greeting": field(data, "default_greeting"),
                "require_greeting": bool(data.get("require_greeting", False)),
                "allow_micro": bool(data.get("allow_micro", False)),
                "allow_unfunded_small": bool(data.get("allow_unfunded_small", False)),
                "allow_angel_small": bool(data.get("allow_angel_small", False)),
                "allow_junk": bool(data.get("allow_junk", False)),
                "junk_path": str(data["junk_path"]) if data.get("junk_path") else None,
            }
        elif kind in {"text", "feedback"}:
            if data.get("confirmed") is not True:
                raise ValueError("请明确确认该高风险操作（confirmed=True）")
            job_id = _positive_id(data, "job_id")
            record = json.loads(jdb.latest_snapshot(db, job_id)["raw"])
            task = {
                "kind": kind,
                "url": _validated_job_url(record),
                "company": field(record, "company"),
                "role": field(record, "role"),
                "recruiter": field(record, "recruiter"),
            }
            if kind == "text":
                task["message"] = _required(data, "message", "待发送正文")
        else:
            raise ValueError(f"不支持的操作类型：{kind}")

        token = str(UUID(field(data, "token")))
        with db:
            existing = db.execute("SELECT status, evidence FROM platform_actions WHERE token=?", (token,)).fetchone()
            if existing:
                return dict(existing)
            db.execute(
                "INSERT INTO platform_actions(token, job_id, kind, status, evidence, started_at) VALUES (?, ?, ?, ?, ?, ?)",
                (token, job_id, kind, "unknown", "已开始执行，结果待核对", now()),
            )
        try:
            result = runner(task)
        except ValueError as error:
            result = {"error": str(error)}

        if kind == "outreach":
            is_confirmed = (
                result.get("status") == "confirmed"
                and bool(result.get("evidence"))
                and not result.get("error")
            )
            status = "confirmed" if is_confirmed else "unknown"
            stage = result.get("stage") or ("completed" if is_confirmed else "unknown")
        else:
            status = "unknown" if result.get("error") or not result.get("evidence") else "confirmed"
            stage = None

        evidence = result.get("error") or result.get("evidence") or "结果待核实"
        with db:
            db.execute("UPDATE platform_actions SET status=?, evidence=? WHERE token=?", (status, evidence, token))
        payload: dict[str, Any] = {"status": status, "evidence": evidence}
        if stage:
            payload["stage"] = stage
        return payload
