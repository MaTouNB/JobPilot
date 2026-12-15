from __future__ import annotations

import argparse
import json
import shutil
from contextlib import closing
from pathlib import Path
from typing import Any

from jobpilot import browser, filters, monitor, scheduler, state_machine, store, ui, watcher, wave
from jobpilot import db as jdb
from jobpilot.config import load_settings
from jobpilot.drivers import run_browser


def _print(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _cmd_init(target_dir: Path) -> dict[str, Any]:
    created: list[str] = []
    for sub in ("data", "output/boss", "output/logs", "output/scans", "local"):
        p = target_dir / sub
        p.mkdir(parents=True, exist_ok=True)
        created.append(str(p))

    repo = _repo_root()
    copies = [
        (repo / "config.example.json", target_dir / "config.json"),
        (repo / "templates" / "candidate_profile.example.md", target_dir / "local" / "candidate_profile.md"),
        (repo / "templates" / "agent_protocol.example.md", target_dir / "local" / "agent_protocol.md"),
    ]
    copied: list[str] = []
    for src, dst in copies:
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(str(dst))

    db_file = target_dir / "data" / "jobpilot.sqlite3"
    jdb.migrate(db_file)
    return {
        "initialized": True,
        "database": str(db_file),
        "directories": created,
        "templates_copied": copied,
        "next_steps": [
            "编辑 local/candidate_profile.md 填写你的真实经历事实库",
            "编辑 local/agent_protocol.md 和 config.json 设定城市/赛道/节奏",
            "在 Safari（或专用 Chrome CDP）打开并手动登录 BOSS 直聘，然后运行 `jobpilot status`",
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobpilot",
        description="JobPilot — Agent-native 本地求职 Runtime、静默浏览器驱动与分波调度 CLI",
    )
    parser.add_argument("--config", type=Path, default=None, help="配置文件路径（默认 ./config.json）")
    parser.add_argument("--database", type=Path, default=None, help="SQLite 数据库路径（默认 ./data/jobpilot.sqlite3）")
    parser.add_argument("--output-dir", type=Path, default=None, help="日志与扫描输出目录（默认 ./output）")
    parser.add_argument("--driver", choices=["safari", "chrome"], default=None, help="浏览器驱动（safari / chrome）")

    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="初始化本地目录、SQLite 数据库与个人配置模板")
    p_init.add_argument("--dir", type=Path, default=Path("."), help="工作目录（默认当前目录）")

    sub.add_parser("status", help="检查浏览器登录态与今日进度")
    sub.add_parser("inspect", help="只读查看当前浏览器标签页状态")

    p_poll = sub.add_parser("poll", help="执行零 LLM 未读消息轮询（单次或循环）")
    p_poll.add_argument("--loop", action="store_true")
    p_poll.add_argument("--interval", type=float, default=45.0)
    p_poll.add_argument("--max-ticks", type=int, default=None)

    p_scan = sub.add_parser("scan", help="执行单次或分城多词扫描，自动入库并输出去重摘要")
    p_scan.add_argument("--plan", type=Path, default=None, help="扫描计划 JSON 文件路径")
    p_scan.add_argument("--cities", default="", help="逗号分隔城市列表（无 --plan 时使用）")
    p_scan.add_argument("--keywords", default="", help="逗号分隔关键词列表（无 --plan 时使用）")
    p_scan.add_argument("--limit", type=int, default=15, help="每城上限")
    p_scan.add_argument("--scale", default="", help="公司规模筛选（如 100-499人,500-999人 或 303,304）")
    p_scan.add_argument("--stage", default="", help="融资阶段筛选（如 A轮,B轮,已上市 或 803,804,807）")
    p_scan.add_argument("--degree", default="", help="学历筛选（如 大专,本科）")
    p_scan.add_argument("--experience", default="", help="经验筛选（如 经验不限,1年以内,1-3年）")
    p_scan.add_argument("--no-filter-company", action="store_true", help="关闭扫描期二维质量/垃圾过滤")
    p_scan.add_argument("--allow-micro", action="store_true", help="允许 0-20 人微型公司")
    p_scan.add_argument("--allow-unfunded-small", action="store_true", help="允许 20-99 人未融资/不需要融资公司")
    p_scan.add_argument("--allow-angel-small", action="store_true", help="允许 20-99 人天使轮公司")
    p_scan.add_argument("--allow-junk", action="store_true", help="跳过本地垃圾名单与水岗关键词拦截")
    p_scan.add_argument("--tag", default="", help="本次扫描输出文件前缀标签")

    p_wave = sub.add_parser("wave-outreach", help="按节流与熔断策略执行一波定制首联")
    p_wave.add_argument("--file", type=Path, required=True, help="候选列表 JSON 文件路径")
    p_wave.add_argument("--wave-limit", type=int, default=None, help="本波成功上限")
    p_wave.add_argument("--daily-cap", type=int, default=None, help="当日总首联上限")
    p_wave.add_argument("--allow-micro", action="store_true", help="允许 0-20 人微型公司")
    p_wave.add_argument("--allow-unfunded-small", action="store_true", help="允许 20-99 人未融资/不需要融资公司")
    p_wave.add_argument("--allow-angel-small", action="store_true", help="允许 20-99 人天使轮公司")
    p_wave.add_argument("--allow-junk", action="store_true", help="跳过本地垃圾名单与水岗关键词拦截")
    p_wave.add_argument("--dry-run", action="store_true", help="仅做去重与护栏预检，不操作浏览器")

    p_jobs = sub.add_parser("jobs", help="查看 SQLite 岗位池（附带去重状态）")
    p_jobs.add_argument("--limit", type=int, default=30)
    p_jobs.add_argument("--city", default="")
    p_jobs.add_argument("--only-new", action="store_true", help="仅显示尚未命中去重的新岗位")

    p_jd = sub.add_parser("job-detail", help="读取单个 BOSS 岗位完整 JD 与公司规模")
    p_jd.add_argument("--url", required=True)
    p_jd.add_argument("--fetch-company", action="store_true", help="顺带打开公司主页抓取简介")

    p_rc = sub.add_parser("read-chat", help="只读查看已有会话最近 N 条消息")
    p_rc.add_argument("--company", default="")
    p_rc.add_argument("--recruiter", default="")
    p_rc.add_argument("--role", default="")
    p_rc.add_argument("--limit", type=int, default=12)

    p_out = sub.add_parser("enqueue-outreach", help="将岗位加入直发首联队列（无需逐条审批）")
    p_out.add_argument("--job-id", type=int, default=None)
    p_out.add_argument("--url", default="")
    p_out.add_argument("--company", default="")
    p_out.add_argument("--role", default="")
    p_out.add_argument("--city", default="")
    p_out.add_argument("--recruiter", default="")
    p_out.add_argument("--intro", default="")
    p_out.add_argument("--default-greeting", default=None)

    p_search = sub.add_parser("enqueue-search", help="将岗位搜索任务加入优先级队列")
    p_search.add_argument("--cities", required=True, help="逗号分隔城市列表")
    p_search.add_argument("--keywords", required=True, help="逗号分隔关键词列表")
    p_search.add_argument("--limit", type=int, default=20)

    p_draft = sub.add_parser("next-draft-task", help="领取下一条待 LLM 写草稿的任务")
    p_draft.add_argument("--fetch-chat", action="store_true", help="若是回复任务，同时只读拉取原会话")

    p_sub = sub.add_parser("submit-draft", help="LLM 回写草稿文本（不碰浏览器）")
    p_sub.add_argument("--task-id", type=int, required=True)
    p_sub.add_argument("--text", required=True)
    p_sub.add_argument("--approval-gate", default=None)
    p_sub.add_argument("--notes", default="")

    p_list = sub.add_parser("list-tasks", help="查看任务队列")
    p_list.add_argument("--status", default=None)
    p_list.add_argument("--kind", default=None)
    p_list.add_argument("--limit", type=int, default=50)

    p_app = sub.add_parser("approve", help="批准待审批任务")
    p_app.add_argument("--task-id", type=int, required=True)
    p_app.add_argument("--note", default="")

    p_rej = sub.add_parser("reject", help="取消或拒绝任务")
    p_rej.add_argument("--task-id", type=int, required=True)
    p_rej.add_argument("--reason", default="本人取消")

    sub.add_parser("run-once", help="按优先级执行单条队列任务")

    p_drain = sub.add_parser("drain", help="按优先级批量执行队列任务并写运行日志")
    p_drain.add_argument("--max-tasks", type=int, default=10)
    p_drain.add_argument("--no-log", action="store_true")

    sub.add_parser("stats", help="查看今日统计")
    sub.add_parser("pipeline", help="查看岗位业务状态机漏斗与最近流转记录")

    p_stage = sub.add_parser("stage", help="推进或更新单个岗位的业务状态机阶段")
    p_stage.add_argument("--job-id", type=int, required=True)
    p_stage.add_argument("--to", required=True, choices=list(state_machine.JOB_STAGES))
    p_stage.add_argument("--reason", default="")
    p_stage.add_argument("--evidence", default="")
    p_stage.add_argument("--force", action="store_true", help="跳过合法流转校验强制修正阶段")

    p_watch = sub.add_parser("watch", help="终端实时只读监控面板（每 2 秒自动刷新，不抢锁）")
    p_watch.add_argument("--interval", type=float, default=2.0, help="刷新间隔秒数（默认 2.0）")
    p_watch.add_argument("--rows", type=int, default=10, help="今日明细展示条数（默认 10）")
    p_watch.add_argument("--once", action="store_true", help="仅渲染单帧快照后退出")

    p_ui = sub.add_parser("ui", help="启动本地实时监控网页（SSE 实时推送 + 一键审批，零依赖）")
    p_ui.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    p_ui.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    p_ui.add_argument("--open", action="store_true", help="启动后自动用默认浏览器打开")

    p_dup = sub.add_parser("check-dedup", help="按多源只读台账检查岗位是否已联系")
    p_dup.add_argument("--url", default="")
    p_dup.add_argument("--company", default="")
    p_dup.add_argument("--role", default="")
    p_dup.add_argument("--city", default="")
    p_dup.add_argument("--recruiter", default="")

    p_ni = sub.add_parser("not-interested", help="将已有会话或新招呼标记为「不感兴趣」（绝不触碰屏蔽公司）")
    p_ni.add_argument("--company", default="", help="目标公司名")
    p_ni.add_argument("--recruiter", default="", help="目标招聘者姓名")
    p_ni.add_argument("--preview-hint", default="", help="最新消息摘要片段（可选，用于精确匹配）")
    p_ni.add_argument("--tab-scope", choices=["all", "new_greeting"], default="all", help="会话列表范围")
    p_ni.add_argument("--record-junk", action="store_true", help="标记成功后顺带写入本地垃圾公司拦截名单")
    p_ni.add_argument("--junk-reason", default="", help="写入垃圾名单的备注原因")

    p_junk = sub.add_parser("junk", help="管理本地垃圾公司拦截名单与测试过滤规则")
    junk_sub = p_junk.add_subparsers(dest="junk_cmd", required=True)
    junk_sub.add_parser("list", help="列出本地垃圾公司拦截名单")
    p_jadd = junk_sub.add_parser("add", help="添加公司到本地垃圾拦截名单")
    p_jadd.add_argument("--company", required=True)
    p_jadd.add_argument("--reason", default="")
    p_jchk = junk_sub.add_parser("check", help="测试某公司/岗位/规模/融资是否会被过滤拦截")
    p_jchk.add_argument("--company", default="")
    p_jchk.add_argument("--role", default="")
    p_jchk.add_argument("--scale", default="")
    p_jchk.add_argument("--stage", default="")

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "init":
        _print(_cmd_init(args.dir.resolve()))
        return

    settings = load_settings(
        config_path=args.config,
        db_override=args.database,
        output_override=args.output_dir,
        driver_override=args.driver,
    )
    jdb.migrate(settings.db_path)

    def _runner(task: dict[str, Any]) -> dict[str, Any]:
        return run_browser(task, driver=settings.driver)

    if args.command == "watch":
        monitor.watch_loop(
            settings.db_path,
            daily_cap=settings.daily_cap,
            driver=settings.driver,
            interval=args.interval,
            rows_limit=args.rows,
            once=args.once,
        )
        return

    if args.command == "ui":
        ui.serve_ui(
            settings.db_path,
            host=args.host,
            port=args.port,
            daily_cap=settings.daily_cap,
            driver=settings.driver,
            open_browser=args.open,
        )
        return

    if args.command == "poll" and args.loop:
        _print(
            watcher.run_loop(
                settings.db_path,
                interval=args.interval,
                max_ticks=args.max_ticks,
                runner=_runner,
                lock_file=settings.lock_path,
            )
        )
        return

    with closing(jdb.connect(settings.db_path)) as db:
        if args.command == "status":
            browser_state = browser.handle(db, {"kind": "status"}, runner=_runner, lock_file=settings.lock_path)
            _print(
                {
                    "driver": settings.driver,
                    "browser": browser_state,
                    "stats": store.daily_stats(db, target=settings.daily_cap),
                    "watcher": store.get_watcher_state(db),
                }
            )
        elif args.command == "inspect":
            _print(browser.handle(db, {"kind": "inspect_dom"}, runner=_runner, lock_file=settings.lock_path))
        elif args.command == "poll":
            _print(watcher.poll_once(db, runner=_runner, lock_file=settings.lock_path))
        elif args.command == "scan":
            if args.plan:
                plan = json.loads(args.plan.read_text(encoding="utf-8"))
                if not isinstance(plan, list):
                    raise SystemExit("扫描计划 JSON 必须为数组")
            else:
                cities = [c.strip() for c in args.cities.split(",") if c.strip()]
                keywords = [k.strip() for k in args.keywords.split(",") if k.strip()]
                if not cities or not keywords:
                    raise SystemExit("请提供 --plan 或同时提供 --cities 和 --keywords")
                plan = [{"city": c, "keywords": keywords, "limit": args.limit} for c in cities]
                for opt_key in ("scale", "stage", "degree", "experience"):
                    val = getattr(args, opt_key, "")
                    if val:
                        for item in plan:
                            item[opt_key] = val
            _print(
                wave.run_scan_plan(
                    db,
                    plan,
                    output_root=settings.output_dir,
                    tag=args.tag,
                    runner=_runner,
                    lock_file=settings.lock_path,
                    ledger_paths=settings.readonly_ledgers,
                    jsonl_dirs=settings.readonly_jsonl_dirs,
                    city_pause_seconds=settings.pacing.scan_city_pause_seconds,
                    filter_company=not args.no_filter_company,
                    allow_micro=(True if args.allow_micro else not settings.skip_micro_company),
                    allow_unfunded_small=(True if args.allow_unfunded_small else settings.allow_unfunded_small),
                    allow_angel_small=(True if args.allow_angel_small else settings.allow_angel_small),
                    allow_junk=(True if args.allow_junk else settings.allow_junk),
                    junk_path=settings.junk_companies_path,
                )
            )
        elif args.command == "wave-outreach":
            raw_candidates = json.loads(args.file.read_text(encoding="utf-8"))
            candidates = raw_candidates.get("candidates") if isinstance(raw_candidates, dict) else raw_candidates
            if not isinstance(candidates, list):
                raise SystemExit("候选 JSON 应为数组或包含 candidates 字段的对象")
            _print(
                wave.run_wave_outreach(
                    db,
                    candidates,
                    wave_limit=args.wave_limit or settings.wave_limit,
                    daily_cap=args.daily_cap or settings.daily_cap,
                    default_greeting=settings.default_greeting,
                    require_greeting=settings.require_greeting,
                    skip_micro_company=(False if args.allow_micro else settings.skip_micro_company),
                    allow_unfunded_small=(True if args.allow_unfunded_small else settings.allow_unfunded_small),
                    allow_angel_small=(True if args.allow_angel_small else settings.allow_angel_small),
                    allow_junk=(True if args.allow_junk else settings.allow_junk),
                    junk_path=settings.junk_companies_path,
                    excluded_cities=settings.excluded_cities,
                    pacing=settings.pacing,
                    output_root=settings.output_dir,
                    runner=_runner,
                    lock_file=settings.lock_path,
                    ledger_paths=settings.readonly_ledgers,
                    jsonl_dirs=settings.readonly_jsonl_dirs,
                    dry_run=args.dry_run,
                )
            )
        elif args.command == "jobs":
            items = jdb.list_jobs(db, limit=args.limit, city=args.city)
            dedup = store.build_dedup_index(
                db,
                ledger_paths=settings.readonly_ledgers,
                jsonl_dirs=settings.readonly_jsonl_dirs,
            )
            enriched = []
            for item in items:
                dup = store.check_duplicate(dedup, item["record"])
                if args.only_new and dup["duplicate"]:
                    continue
                item["dedup"] = dup
                enriched.append(item)
            _print({"count": len(enriched), "jobs": enriched})
        elif args.command == "job-detail":
            _print(
                browser.handle(
                    db,
                    {
                        "kind": "job_detail",
                        "url": args.url,
                        "fetch_company_page": args.fetch_company,
                        "junk_path": str(settings.junk_companies_path),
                    },
                    runner=_runner,
                    lock_file=settings.lock_path,
                )
            )
        elif args.command == "read-chat":
            _print(
                browser.handle(
                    db,
                    {
                        "kind": "read_chat",
                        "company": args.company,
                        "recruiter": args.recruiter,
                        "role": args.role,
                        "limit": args.limit,
                    },
                    runner=_runner,
                    lock_file=settings.lock_path,
                )
            )
        elif args.command == "enqueue-outreach":
            payload = {
                "url": args.url,
                "company": args.company,
                "role": args.role,
                "city": args.city,
                "recruiter": args.recruiter,
                "default_greeting": args.default_greeting if args.default_greeting is not None else settings.default_greeting,
                "require_greeting": settings.require_greeting,
            }
            with db:
                task = store.enqueue_task(
                    db, kind="outreach", payload=payload, job_id=args.job_id, draft_text=args.intro
                )
            _print(task)
        elif args.command == "enqueue-search":
            cities = [c.strip() for c in args.cities.split(",") if c.strip()]
            keywords = [k.strip() for k in args.keywords.split(",") if k.strip()]
            with db:
                task = store.enqueue_task(
                    db, kind="search", payload={"cities": cities, "keywords": keywords, "limit": args.limit}
                )
            _print(task)
        elif args.command == "next-draft-task":
            task = store.next_draft_task(db)
            if task and args.fetch_chat and task["kind"] == "reply":
                task["chat_history"] = browser.handle(
                    db,
                    {
                        "kind": "read_chat",
                        "url": task["payload"].get("url"),
                        "company": task["payload"].get("company"),
                        "role": task["payload"].get("role"),
                        "recruiter": task["payload"].get("recruiter"),
                        "limit": 10,
                    },
                    runner=_runner,
                    lock_file=settings.lock_path,
                )
            _print(task)
        elif args.command == "submit-draft":
            with db:
                task = store.submit_draft(
                    db, args.task_id, args.text, approval_gate=args.approval_gate, notes=args.notes
                )
            _print(task)
        elif args.command == "list-tasks":
            _print(store.list_tasks(db, status=args.status, kind=args.kind, limit=args.limit))
        elif args.command == "approve":
            with db:
                _print(store.approve_task(db, args.task_id, note=args.note))
        elif args.command == "reject":
            with db:
                _print(store.reject_task(db, args.task_id, reason=args.reason))
        elif args.command == "run-once":
            dedup = store.build_dedup_index(
                db,
                ledger_paths=settings.readonly_ledgers,
                jsonl_dirs=settings.readonly_jsonl_dirs,
            )
            _print(
                scheduler.run_once(
                    db,
                    runner=_runner,
                    output_root=settings.output_dir,
                    lock_file=settings.lock_path,
                    dedup_index=dedup,
                    allow_micro=not settings.skip_micro_company,
                )
            )
        elif args.command == "drain":
            dedup = store.build_dedup_index(
                db,
                ledger_paths=settings.readonly_ledgers,
                jsonl_dirs=settings.readonly_jsonl_dirs,
            )
            _print(
                scheduler.drain(
                    db,
                    max_tasks=args.max_tasks,
                    runner=_runner,
                    output_root=settings.output_dir,
                    write_human_log=not args.no_log,
                    dedup_index=dedup,
                    lock_file=settings.lock_path,
                    daily_target=settings.daily_cap,
                    allow_micro=not settings.skip_micro_company,
                )
            )
        elif args.command == "stats":
            _print(store.daily_stats(db, target=settings.daily_cap))
        elif args.command == "pipeline":
            _print(state_machine.pipeline_summary(db))
        elif args.command == "stage":
            with db:
                _print(
                    state_machine.transition_job_stage(
                        db,
                        args.job_id,
                        args.to,
                        reason=args.reason,
                        evidence=args.evidence,
                        force=args.force,
                    )
                )
        elif args.command == "check-dedup":
            dedup = store.build_dedup_index(
                db,
                ledger_paths=settings.readonly_ledgers,
                jsonl_dirs=settings.readonly_jsonl_dirs,
            )
            _print(
                store.check_duplicate(
                    dedup,
                    {
                        "url": args.url,
                        "company": args.company,
                        "role": args.role,
                        "city": args.city,
                        "recruiter": args.recruiter,
                    },
                )
            )
        elif args.command == "not-interested":
            _print(
                browser.handle(
                    db,
                    {
                        "kind": "mark_not_interested",
                        "company": args.company,
                        "recruiter": args.recruiter,
                        "preview_hint": args.preview_hint,
                        "tab_scope": args.tab_scope,
                        "record_junk_company": args.record_junk,
                        "junk_reason": args.junk_reason,
                        "junk_path": str(settings.junk_companies_path),
                    },
                    runner=_runner,
                    lock_file=settings.lock_path,
                )
            )
        elif args.command == "junk":
            if args.junk_cmd == "list":
                entries = filters.load_junk_companies(settings.junk_companies_path)
                _print({"path": str(settings.junk_companies_path), "count": len(entries), "companies": entries})
            elif args.junk_cmd == "add":
                added = filters.save_junk_company(
                    args.company, args.reason, path=settings.junk_companies_path
                )
                _print(
                    {
                        "added": added,
                        "company": args.company,
                        "reason": args.reason,
                        "path": str(settings.junk_companies_path),
                    }
                )
            elif args.junk_cmd == "check":
                blocked, stage, reason = filters.evaluate_junk_filter(
                    company=args.company,
                    role=args.role,
                    scale_text=args.scale,
                    stage_text=args.stage,
                    junk_path=settings.junk_companies_path,
                    allow_micro=not settings.skip_micro_company,
                    allow_unfunded_small=settings.allow_unfunded_small,
                    allow_angel_small=settings.allow_angel_small,
                    allow_junk=settings.allow_junk,
                )
                _print({"blocked": blocked, "stage": stage, "reason": reason})
