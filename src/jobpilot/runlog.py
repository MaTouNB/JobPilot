from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jobpilot.common import now, shanghai_date_time


def append_boss_event(event: dict[str, Any], output_root: str | Path = "output") -> Path:
    """Append a structured JSONL event to output/boss/YYYY-MM-DD.jsonl."""
    base = Path(output_root)
    boss_dir = base / "boss"
    boss_dir.mkdir(parents=True, exist_ok=True)
    day, hm = shanghai_date_time()
    entry = {
        "date": event.get("date") or day,
        "time": event.get("time") or hm,
        "recorded_at": event.get("recorded_at") or now(),
        "operator": event.get("operator") or "JobPilot",
        "platform": event.get("platform") or "BOSS",
        **{
            k: v
            for k, v in event.items()
            if k not in {"date", "time", "recorded_at", "operator", "platform"}
        },
    }
    target = boss_dir / f"{entry['date']}.jsonl"
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return target


def append_human_log(summary: dict[str, Any], output_root: str | Path = "output") -> Path:
    """Append a human-readable Markdown summary to output/logs/YYYY-MM-DD.md."""
    base = Path(output_root)
    logs_dir = base / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    day, hm = shanghai_date_time()
    date_key = summary.get("date") or day
    target = logs_dir / f"{date_key}.md"

    is_new = not target.exists() or target.stat().st_size == 0
    lines: list[str] = []
    if is_new:
        lines.append(f"# JobPilot 运行日志 · {date_key}\n")

    period = summary.get("period") or hm
    session_state = summary.get("session_state") or "unknown"
    stats = summary.get("stats") or {}
    lines.append(f"## {period} 本轮执行摘要\n")
    lines.append(f"- **浏览器状态**：`{session_state}`")
    lines.append(
        f"- **今日首联进度**：已完成 **{stats.get('confirmed_outreach', 0)}** / {stats.get('target', 150)}"
        f"（距目标差 {stats.get('remaining', 150)}；待补介绍 {stats.get('pending_intro', 0)}）"
    )
    lines.append(
        f"- **队列统计**：已回复 {stats.get('replies_confirmed', 0)}，"
        f"待核验 {stats.get('unknown', 0)}，待写草稿 {stats.get('needs_draft', 0)}，"
        f"待本人审批 {stats.get('awaiting_approval', 0)}\n"
    )

    outreach_items = summary.get("outreach_items") or []
    lines.append("### 1. 本轮首联（默认招呼 + 自我介绍）")
    if outreach_items:
        for item in outreach_items:
            snippet = (item.get("intro") or "").replace("\n", " ")[:70]
            lines.append(
                f"- **{item.get('company', '未知公司')}** · {item.get('role', '未知岗位')}"
                f"（`{item.get('status', 'unknown')}`）：{snippet}"
            )
    else:
        lines.append("- 无新增首联")

    reply_items = summary.get("reply_items") or []
    lines.append("\n### 2. 回复与沟通进展")
    if reply_items:
        for item in reply_items:
            lines.append(
                f"- **{item.get('company', '未知公司')}**（{item.get('recruiter', '招聘方')}，"
                f"`{item.get('status', 'unknown')}`）：{item.get('summary', '')}"
            )
    else:
        lines.append("- 本轮无已发送回复")

    pending_items = summary.get("pending_items") or []
    lines.append("\n### 3. 待核验与阻塞")
    if pending_items:
        for note in pending_items:
            lines.append(f"- {note}")
    else:
        lines.append("- 无")

    approvals = summary.get("approvals") or []
    lines.append("\n### 4. 待本人拍板事项")
    if approvals:
        for note in approvals:
            lines.append(f"- {note}")
    else:
        lines.append("- 无")

    lines.append("\n---\n")
    with open(target, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return target
