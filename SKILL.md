---
name: jobpilot
description: Operate the JobPilot local job-search runtime and silent BOSS Zhipin browser driver for scanning JDs, polling unread recruiter replies, drafting fact-grounded tailored outreach, and executing paced two-step outreach with strict human-in-the-loop safety gates.
---

# JobPilot Agent Skill

Use this skill when the user wants AI assistance for job searching on BOSS Zhipin via the local `jobpilot` CLI.

## Prerequisites Check

1. Confirm `jobpilot` is installed (`jobpilot --help`). If not, run `pip install -e .` inside the JobPilot repo.
2. Confirm `local/candidate_profile.md` and `local/agent_protocol.md` exist. If not, run `jobpilot init` and ask the user to populate their real experience and target criteria.
3. Run `jobpilot status` to verify the browser driver (`safari` on macOS or `chrome` CDP) reports `signed_in`. If `disconnected`, `signed_out`, or `verification`, stop and ask the user to handle it manually in the browser.

## Core Commands

| Task | Command |
| --- | --- |
| Check browser & daily stats | `jobpilot status` |
| Poll unread HR messages (no LLM) | `jobpilot poll` |
| Claim next draft task with chat context | `jobpilot next-draft-task --fetch-chat` |
| Submit reply draft | `jobpilot submit-draft --task-id <id> --text "<reply>" [--approval-gate <gate>]` |
| Scan jobs by plan or city/keywords | `jobpilot scan --cities <c1,c2> --keywords <k1,k2> [--scale ...] [--stage ...] --limit 15` |
| List uncontacted jobs in SQLite | `jobpilot jobs --only-new --limit 30` |
| Inspect full JD & company size | `jobpilot job-detail --url <boss_job_url>` |
| Dry-run & execute paced outreach wave | `jobpilot wave-outreach --file <wave.json> [--dry-run]` |
| Mark spam chat as Not Interested | `jobpilot not-interested --company <name> [--tab-scope new_greeting] [--record-junk]` |
| Manage local junk blocklist | `jobpilot junk list \| add \| check` |
| Drain priority queue | `jobpilot drain --max-tasks 10` |
| Approve / reject gated task | `jobpilot approve --task-id <id>` / `jobpilot reject --task-id <id>` |

## Safety & Quality Rules

1. **Fact-grounded only**: Every outreach intro and reply must strictly match `local/candidate_profile.md`. Never invent projects, metrics, or credentials.
2. **Direct-to-point, human-sounding outreach**: Prefer disabling BOSS auto-greeting so the first message immediately lands a 1–2 sentence, de-AI-ified tailored opener (hitting JD match in the first 15 chars, zero robotic templates or parenthetical recaps). Still supports legacy two-step mode if `default_greeting` is set.
3. **No raw contact info in chat text**: Never type phone numbers or WeChat IDs in chat messages; use native platform exchange controls only with approval.
4. **Human-like pacing**: Keep default jitter (`8–14s` per outreach, `18–25s` breather every 10, `30–35` per wave). Never remove pacing or hammer endpoints.
5. **Never bypass anti-bot/login**: Halt immediately on `verification`, `signed_out`, or `platform_limit` and hand back to the user.
6. **Respect approval gates**: Always pause for user confirmation on salary quotes, interview scheduling, travel/onsite commitments, online resume edits, and negative platform feedback.
