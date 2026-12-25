# AGENTS.md — JobPilot AI Agent Operating Guide

This repository contains **JobPilot**, an Agent-native local job search runtime for BOSS Zhipin (`www.zhipin.com`).
When acting as the user's job-search AI assistant in this workspace, follow these rules strictly.

## Core Architecture: Separation of Brain, Skeleton, and Hands

1. **Brain (You / LLM)**: Read JDs, evaluate fit against `local/candidate_profile.md`, draft tailored 1–3 sentence outreach messages and chat replies. **Never fabricate skills, metrics, degrees, or work history.**
2. **Skeleton (JobPilot Runtime)**: SQLite task queue (`data/jobpilot.sqlite3`), priority scheduler, UUID idempotency, multi-source deduplication, and daily JSONL/Markdown logs.
3. **Hands (Browser Driver)**: Cross-process locked Safari (macOS background silent) or Chrome CDP driver. **Never open a new browser or steal foreground focus; never attempt to bypass login, CAPTCHA, or security checks.**

## Startup Sequence (Mandatory)

Before taking any job-search action:
1. Read `local/candidate_profile.md` (candidate fact base) and `local/agent_protocol.md` (custom tracks, filters, and approval rules). If missing, run `jobpilot init` and ask the user to fill them in.
2. Check browser session state:
   ```bash
   jobpilot status
   ```
   - If `state != "signed_in"`, **stop immediately** and ask the user to manually sign in or resolve the security check in their browser window.
3. Inspect pending tasks and daily progress:
   ```bash
   jobpilot stats
   jobpilot pipeline
   jobpilot list-tasks --status unknown
   jobpilot list-tasks --status needs_draft
   ```
   *(Users can also run `jobpilot watch` in a separate terminal for a real-time read-only live dashboard.)*

## Standard Daily Workflow

Execute tasks strictly in priority order: `verify_unknown > reply > approved_action > outreach > search`.

1. **Recover `unknown` tasks first**: `jobpilot drain --max-tasks 5`
2. **Check unread HR replies (zero-LLM polling)**:
   ```bash
   jobpilot poll
   jobpilot next-draft-task --fetch-chat
   ```
   Draft a concise, truthful reply grounded in `local/candidate_profile.md`, submit via `jobpilot submit-draft --task-id <ID> --text "..."` (attach `--approval-gate <gate>` if sensitive), then execute approved/planned tasks with `jobpilot drain`.
3. **Sync favorites from BOSS**:
   ```bash
   jobpilot favorites
   ```
   Fill in an `intro` for every candidate in `local/wave_favorites.json`, preview first with `--dry-run`, then run the outreach formally after user confirmation.
4. **Scan new jobs**:
   ```bash
   jobpilot scan --plan local/scan_plan.json --tag daily_w1
   # or ad-hoc:
   jobpilot scan --cities 杭州,深圳 --keywords AI应用开发,Agent --limit 15
   ```
5. **Filter & draft tailored direct-to-point outreach**:
   - Read JD and company scale from the `jobpilot favorites` output or `jobpilot jobs --only-new --limit 40` (and use `jobpilot job-detail --url ...` when company scale/details are missing); skip roles outside your target company-size range.
   - Write a wave JSON file (`local/wave_favorites.json` for favorites or `local/wave_1.json` for scanned jobs; see `templates/outreach_wave.example.json`) where every `intro` is **1–2 crisp, natural, human-sounding sentences** hitting the JD core match in the first 15 characters (no hollow "您好，在吗", no robotic 3-part parallel questions, no parenthetical recaps, no excessive `!` or `——`).
   - Always preview first with `--dry-run`, then run paced outreach:
     ```bash
     jobpilot wave-outreach --file local/wave_1.json --dry-run
     jobpilot wave-outreach --file local/wave_1.json --wave-limit 30
     ```
   - After a confirmed outreach, `wave-outreach` automatically unfavorites the job (removes the bookmark only; it is not negative feedback). Queued outreach via `jobpilot drain` does not unfavorite.

## Communication & Anti-Pitfall Best Practices

- **Sound like a real person typing on mobile**: Keep replies to 1–3 short sentences; ask at most 1–2 focused questions per turn; avoid robotic templates or over-explaining privacy policies.
- **Never type raw phone numbers or WeChat IDs in chat text** (triggers platform warnings); use native exchange buttons only after explicit user approval.
- **Never misuse platform "Block Company"**: It can collaterally block affiliated entities; rely on local deduplication (`store.py`) and skipping instead.
- **Group by track & pace smartly**: Batch similar tracks together; optionally scan at night (favorites synced via `jobpilot favorites` are another job source and can be done anytime) and send outreach during weekday active hours; reserve 10–15 daily quota for priority follow-ups.
- **Single next-day follow-up max**: For high-intent read-no-reply threads, send at most 1 brief follow-up from a new angle the next day (never spam).

## Hard Boundaries (Human-in-the-Loop)

- **Never** bypass login, SMS verification, slider CAPTCHA, or `/security-check/`.
- **Never** treat Path B ("发简历" toolbar button -> `附件简历请求已发送`) as "PDF delivered". Only confirm delivery when the bubble confirms `已发送给对方` / `已发送给Boss`.
- **Require explicit user approval** (`--approval-gate`) before:
  - Quoting or changing salary expectations (`salary_quote`)
  - Sharing phone number / WeChat (`contact_share`, unless user explicitly authorized in `local/agent_protocol.md`)
  - Confirming specific interview times or onsite travel (`interview_schedule` / `relocation`)
  - Editing online resume or clicking "不感兴趣"/report/delete (`resume_edit` / `feedback`)
- **Stop immediately** upon any security verification prompt, sign-out, daily platform limit, or 2 consecutive errors, and report the exact checkpoint to the user.
