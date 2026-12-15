from __future__ import annotations

import json
import random
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable

from jobpilot import db as jdb
from jobpilot import runlog, state_machine, store
from jobpilot.common import now, shanghai_today
from jobpilot.config import PacingConfig
from jobpilot.drivers import run_browser
from jobpilot.filters import NORMAL_SKIP_STAGES, evaluate_junk_filter
from jobpilot.lock import browser_lock

Runner = Callable[[dict[str, Any]], dict[str, Any]]
SleepFn = Callable[[float], None]

STOP_SIGNALS = ("安全验证", "_security_check", "登录已失效", "重新登录", "完成以下验证", "沟通次数已达上限")


def _has_stop_signal(message: str) -> bool:
    return any(token in (message or "") for token in STOP_SIGNALS)


def _norm_city(city: str) -> str:
    return (city or "").strip().removesuffix("市")


def run_scan_plan(
    db: sqlite3.Connection,
    plan: list[dict[str, Any]],
    *,
    output_root: str | Path = "output",
    tag: str = "",
    runner: Runner = run_browser,
    lock_wait: float = 25.0,
    lock_file: str | Path | None = None,
    ledger_paths: tuple[Path, ...] = (),
    jsonl_dirs: tuple[Path, ...] = (),
    city_pause_seconds: float = 2.5,
    filter_company: bool = True,
    allow_micro: bool = False,
    allow_unfunded_small: bool = False,
    allow_angel_small: bool = False,
    allow_junk: bool = False,
    junk_path: str | Path | None = None,
    sleep_fn: SleepFn = time.sleep,
) -> dict[str, Any]:
    """Execute a multi-city / multi-keyword scan plan with safety halt and SQLite import.

    Each plan item is: {"city": "杭州", "keywords": ["AI应用开发", "Agent"], "limit": 10}
    """
    out_dir = Path(output_root) / "scans"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = tag or f"scan_{shanghai_today().replace('-', '')}_{int(time.time())}"
    raw_file = out_dir / f"{stem}_raw.json"
    summary_file = out_dir / f"{stem}.txt"

    all_records: list[dict[str, Any]] = []
    all_problems: list[str] = []
    halted = False
    halt_reason = ""

    for idx, entry in enumerate(plan):
        city = str(entry.get("city") or "").strip()
        keywords = [str(k).strip() for k in (entry.get("keywords") or []) if str(k).strip()]
        limit = int(entry.get("limit") or 10)
        if not city or not keywords:
            continue

        search_task: dict[str, Any] = {
            "kind": "search",
            "cities": [city],
            "keywords": keywords,
            "limit": limit,
            "filter_company": entry.get("filter_company", filter_company),
            "allow_micro": entry.get("allow_micro", allow_micro),
            "allow_unfunded_small": entry.get("allow_unfunded_small", allow_unfunded_small),
            "allow_angel_small": entry.get("allow_angel_small", allow_angel_small),
            "allow_junk": entry.get("allow_junk", allow_junk),
        }
        if junk_path:
            search_task["junk_path"] = str(junk_path)
        for opt_key in ("scale", "stage", "degree", "experience"):
            if entry.get(opt_key):
                search_task[opt_key] = entry[opt_key]

        try:
            with browser_lock(wait_seconds=lock_wait, lock_file=lock_file):
                res = runner(search_task)
        except ValueError as err:
            msg = str(err)
            all_problems.append(f"{city}: {msg}")
            if _has_stop_signal(msg):
                halted = True
                halt_reason = msg
                break
            sleep_fn(city_pause_seconds)
            continue

        if res.get("error"):
            msg = str(res["error"])
            all_problems.append(f"{city}: {msg}")
            if _has_stop_signal(msg):
                halted = True
                halt_reason = msg
                break
            sleep_fn(city_pause_seconds)
            continue

        recs = res.get("records") or []
        probs = res.get("problems") or []
        all_records.extend(recs)
        all_problems.extend(probs)
        raw_file.write_text(json.dumps(all_records, ensure_ascii=False, indent=2), encoding="utf-8")
        if idx + 1 < len(plan):
            sleep_fn(city_pause_seconds)

    import_report: dict[str, Any] = {"total": 0, "added": 0, "duplicate": 0, "updated": 0}
    summary_lines: list[str] = []
    if all_records:
        with db:
            import_report = jdb.import_records(db, all_records, save=True, source=f"JobPilot 扫描 {stem}")
        effective_jsonl = list(jsonl_dirs) or [Path(output_root) / "boss"]
        dedup = store.build_dedup_index(db, ledger_paths=ledger_paths, jsonl_dirs=effective_jsonl)
        seen_ids: set[int] = set()
        for rec in all_records:
            key = rec.get("platform_job_id") or ""
            if not key:
                continue
            row = db.execute(
                "SELECT j.id, s.raw FROM jobs j JOIN snapshots s ON s.job_id=j.id WHERE j.external_key=? ORDER BY s.id DESC LIMIT 1",
                (f"job:{key}",),
            ).fetchone()
            if not row or row["id"] in seen_ids:
                continue
            seen_ids.add(row["id"])
            raw = json.loads(row["raw"])
            dup = store.check_duplicate(dedup, raw)
            jd = (raw.get("jd_snapshot") or "").replace("\n", " ").replace("\r", " ")[:260]
            summary_lines.append(
                f"[job#{row['id']}] dup={dup['duplicate']}({dup.get('match_kind') or 'none'}) "
                f"btn={raw.get('chat_button_text', '')} | {raw.get('city', '')} | "
                f"{raw.get('salary_display', '')} | {raw.get('company_scale', '')} | "
                f"{raw.get('funding_stage', '')} | "
                f"{raw.get('education_requirement', '')} | {raw.get('experience_requirement', '')} | "
                f"{raw.get('company', '')} | {raw.get('role', '')} | {raw.get('recruiter', '')}\n"
                f"        URL: {raw.get('url', '')}\n"
                f"        JD: {jd}"
            )
        summary_file.write_text("\n".join(summary_lines) + ("\n" if summary_lines else ""), encoding="utf-8")

    return {
        "scanned": len(all_records),
        "unique_summarized": len(summary_lines),
        "import_report": import_report,
        "problems": all_problems,
        "halted": halted,
        "halt_reason": halt_reason,
        "raw_file": str(raw_file) if all_records else None,
        "summary_file": str(summary_file) if summary_lines else None,
    }


def run_wave_outreach(
    db: sqlite3.Connection,
    candidates: list[dict[str, Any]],
    *,
    wave_limit: int = 35,
    daily_cap: int = 150,
    default_greeting: str = "",
    require_greeting: bool = False,
    skip_micro_company: bool = True,
    allow_unfunded_small: bool = False,
    allow_angel_small: bool = False,
    allow_junk: bool = False,
    junk_path: str | Path | None = None,
    excluded_cities: tuple[str, ...] = (),
    pacing: PacingConfig | None = None,
    output_root: str | Path = "output",
    runner: Runner = run_browser,
    lock_wait: float = 25.0,
    lock_file: str | Path | None = None,
    ledger_paths: tuple[Path, ...] = (),
    jsonl_dirs: tuple[Path, ...] = (),
    dry_run: bool = False,
    sleep_fn: SleepFn = time.sleep,
) -> dict[str, Any]:
    """Execute a paced, guarded wave of two-step outreach messages.

    Each candidate dict can provide either:
      - {"job_id": 123, "intro": "..."} (looks up latest snapshot in SQLite)
      - {"url": "...", "company": "...", "role": "...", "city": "...", "recruiter": "...", "intro": "..."}
    """
    pace = pacing or PacingConfig()
    excluded_norm = {_norm_city(c) for c in excluded_cities if c.strip()}
    effective_jsonl = list(jsonl_dirs) or [Path(output_root) / "boss"]
    dedup = store.build_dedup_index(db, ledger_paths=ledger_paths, jsonl_dirs=effective_jsonl)

    confirmed_count = 0
    consecutive_errors = 0
    stop_reason = ""
    results: list[dict[str, Any]] = []

    for item in candidates:
        if confirmed_count >= wave_limit:
            stop_reason = f"reached_wave_limit ({confirmed_count}/{wave_limit})"
            break

        stats = store.daily_stats(db, target=daily_cap)
        if stats["confirmed_outreach"] >= daily_cap:
            stop_reason = f"reached_daily_cap ({stats['confirmed_outreach']}/{daily_cap})"
            break

        intro = str(item.get("intro") or "").strip()
        if not intro:
            results.append({"status": "skipped", "reason": "empty_intro", "item": item})
            continue

        job_id = item.get("job_id")
        record: dict[str, Any]
        if job_id is not None:
            try:
                snap = jdb.latest_snapshot(db, int(job_id))
                record = json.loads(snap["raw"])
            except (ValueError, KeyError):
                results.append({"job_id": job_id, "status": "skipped", "reason": "job_not_found"})
                continue
        else:
            record = dict(item)

        company = str(record.get("company") or "")
        role = str(record.get("role") or "")
        recruiter = str(record.get("recruiter") or "")
        city = str(record.get("city") or "")
        url = str(record.get("url") or "")

        if excluded_norm and _norm_city(city) in excluded_norm:
            if job_id is not None:
                with db:
                    state_machine.try_auto_transition(db, int(job_id), "skipped", reason=f"排除城市：{city}")
            results.append({"job_id": job_id, "company": company, "city": city, "status": "skipped", "reason": "excluded_city"})
            continue

        scale = str(record.get("company_scale") or "")
        funding_stage = str(record.get("funding_stage") or "")
        pre_blocked, pre_stage, pre_reason = evaluate_junk_filter(
            company=company,
            role=role,
            scale_text=scale,
            stage_text=funding_stage,
            junk_path=junk_path,
            allow_micro=not skip_micro_company,
            allow_unfunded_small=allow_unfunded_small,
            allow_angel_small=allow_angel_small,
            allow_junk=allow_junk,
        )
        if pre_blocked:
            if job_id is not None:
                with db:
                    state_machine.try_auto_transition(db, int(job_id), "skipped", reason=pre_reason)
            results.append(
                {
                    "job_id": job_id,
                    "company": company,
                    "role": role,
                    "status": "skipped",
                    "stage": pre_stage,
                    "reason": pre_reason,
                }
            )
            continue

        dup = store.check_duplicate(dedup, record)
        if dup["duplicate"]:
            results.append(
                {
                    "job_id": job_id,
                    "company": company,
                    "role": role,
                    "status": "skipped",
                    "reason": "duplicate",
                    "sources": dup["sources"],
                }
            )
            continue

        if dry_run:
            results.append(
                {
                    "job_id": job_id,
                    "company": company,
                    "role": role,
                    "city": city,
                    "status": "dry_run_ready",
                    "intro_preview": intro[:80],
                }
            )
            confirmed_count += 1
            continue

        with db:
            if job_id is None and url and company and role:
                jdb.import_records(
                    db,
                    [{"platform": "BOSS", "url": url, "company": company, "role": role, "city": city, "recruiter": recruiter}],
                    save=True,
                    source="JobPilot Wave Outreach",
                )
                row = db.execute("SELECT id FROM jobs ORDER BY id DESC LIMIT 1").fetchone()
                job_id = int(row["id"]) if row else None
            task = store.enqueue_task(
                db,
                kind="outreach",
                payload={"company": company, "role": role, "recruiter": recruiter, "city": city, "url": url},
                job_id=int(job_id) if job_id is not None else None,
                draft_text=intro,
            )
            state_machine.validate_task_transition(task["status"], "running")
            db.execute("UPDATE task_queue SET status='running', updated_at=? WHERE id=?", (now(), task["id"]))
        tid = task["id"]

        try:
            with browser_lock(wait_seconds=lock_wait, lock_file=lock_file):
                res = runner(
                    {
                        "kind": "outreach",
                        "url": url,
                        "company": company,
                        "role": role,
                        "recruiter": recruiter,
                        "default_greeting": default_greeting,
                        "require_greeting": require_greeting,
                        "intro": intro,
                        "allow_micro": not skip_micro_company,
                        "allow_unfunded_small": allow_unfunded_small,
                        "allow_angel_small": allow_angel_small,
                        "allow_junk": allow_junk,
                        "junk_path": str(junk_path) if junk_path else None,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            res = {"status": "unknown", "stage": "exception", "error": str(exc)}

        ts = now()
        if res.get("status") == "confirmed" and not res.get("error"):
            consecutive_errors = 0
            with db:
                db.execute(
                    "UPDATE task_queue SET status='confirmed', stage='completed', evidence=?, updated_at=? WHERE id=?",
                    (json.dumps(res, ensure_ascii=False), ts, tid),
                )
                state_machine.try_auto_transition(
                    db, job_id, "contacted", reason="波次两步首联核验通过", evidence=res.get("evidence", "")
                )
            runlog.append_boss_event(
                {
                    "action": "outreach",
                    "task_id": tid,
                    "status": "confirmed",
                    "company": company,
                    "role": role,
                    "recruiter": recruiter,
                    "city": city,
                    "job_url": url,
                    "intro": intro,
                    "evidence": res.get("evidence", ""),
                },
                output_root=output_root,
            )
            dedup = store.build_dedup_index(db, ledger_paths=ledger_paths, jsonl_dirs=effective_jsonl)
            confirmed_count += 1
            results.append(
                {
                    "task_id": tid,
                    "job_id": job_id,
                    "company": company,
                    "role": role,
                    "status": "confirmed",
                    "evidence": res.get("evidence", ""),
                }
            )
            if confirmed_count >= wave_limit or (stats["confirmed_outreach"] + 1) >= daily_cap:
                stop_reason = f"reached_target (wave={confirmed_count}/{wave_limit}, today={stats['confirmed_outreach'] + 1}/{daily_cap})"
                break

            if pace.breather_every > 0 and confirmed_count % pace.breather_every == 0:
                sleep_fn(random.uniform(pace.breather_min_seconds, pace.breather_max_seconds))
            else:
                sleep_fn(random.uniform(pace.outreach_min_seconds, pace.outreach_max_seconds))
        else:
            stage = str(res.get("stage") or "error")
            err_msg = str(res.get("error") or "")
            if stage in NORMAL_SKIP_STAGES:
                with db:
                    db.execute(
                        "UPDATE task_queue SET status='failed', stage=?, evidence=?, updated_at=? WHERE id=?",
                        (stage, json.dumps(res, ensure_ascii=False), ts, tid),
                    )
                    if stage != "already_chatting":
                        state_machine.try_auto_transition(db, job_id, "skipped", reason=err_msg)
                consecutive_errors = 0
                results.append(
                    {
                        "task_id": tid,
                        "job_id": job_id,
                        "company": company,
                        "role": role,
                        "status": "skipped",
                        "stage": stage,
                        "reason": err_msg,
                    }
                )
                sleep_fn(random.uniform(3.0, 5.0))
                continue

            with db:
                store.complete_task(
                    db,
                    tid,
                    status="unknown",
                    evidence=err_msg or json.dumps(res, ensure_ascii=False),
                    stage=stage,
                    enqueue_followup=True,
                )
            results.append(
                {
                    "task_id": tid,
                    "job_id": job_id,
                    "company": company,
                    "role": role,
                    "status": "unknown",
                    "stage": stage,
                    "error": err_msg,
                }
            )
            if stage == "platform_limit" or _has_stop_signal(err_msg):
                stop_reason = f"stop_signal ({stage}): {err_msg}"
                break
            consecutive_errors += 1
            if consecutive_errors >= pace.max_consecutive_errors:
                stop_reason = f"consecutive_errors ({consecutive_errors})"
                break
            sleep_fn(random.uniform(6.0, 9.0))

    final_stats = store.daily_stats(db, target=daily_cap)
    log_path = None
    if not dry_run and results:
        outreach_summary = [
            {
                "company": r.get("company", ""),
                "role": r.get("role", ""),
                "status": r.get("status", "unknown"),
                "intro": r.get("evidence") or r.get("error") or r.get("reason") or "",
            }
            for r in results
            if r.get("status") in {"confirmed", "unknown"}
        ]
        log_path = str(
            runlog.append_human_log(
                {
                    "session_state": "signed_in" if not stop_reason.startswith("stop_signal") else "halted",
                    "stats": final_stats,
                    "outreach_items": outreach_summary,
                    "pending_items": [stop_reason] if stop_reason.startswith(("stop_signal", "consecutive_errors")) else [],
                },
                output_root=output_root,
            )
        )

    return {
        "confirmed": confirmed_count,
        "processed": len(results),
        "stop_reason": stop_reason or "completed",
        "stats": final_stats,
        "log_path": log_path,
        "results": results,
    }
