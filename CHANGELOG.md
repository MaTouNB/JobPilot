# Changelog

All notable changes to **JobPilot** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **`jobpilot favorites` command (Safari driver)**: Reads the current page of the BOSS Zhipin 「感兴趣」 favorites list (`/web/geek/recommend`), imports jobs that are not stored yet or are missing a JD (opening each detail page to read the full JD and company scale), marks them as `shortlisted` while keeping already-contacted/closed jobs in their existing stage, and generates the candidate wave file (`local/wave_favorites.json`, overridable with `--wave-file`) containing only shortlisted jobs that have not been contacted yet.
- **Auto-unfavorite after confirmed outreach (`jobpilot wave-outreach`)**: After a first-contact message is verified as confirmed, `wave-outreach` opens the job detail page, clicks 「取消感兴趣」 to remove the job from favorites, and re-reads the button state (「取消感兴趣」 with `active` → 「感兴趣」) to confirm. Jobs that are not favorited are skipped; unfavorite failures never affect the already-sent outreach and are only recorded in the result and logs; security verification or access restriction during unfavorite stops the wave immediately. This only removes the bookmark and is unrelated to the 「不感兴趣」 negative feedback (no extra approval gate); outreach queued via `jobpilot drain` does not unfavorite.
- **Company scale range filter**: New `company_scale_min` / `company_scale_max` options in `config.json` (headcount, `null` means unbounded on that side); jobs whose company scale falls outside the configured range are skipped during outreach.
- **Access-restriction page detection**: The Safari driver recognizes the `/web/passport/zp/403.html` 「访问受限」 page as a dedicated `restricted` state, stops immediately, and surfaces the recovery time stated on the page.
- **Favorites-driven outreach flow**: Agents read JD, company scale, and salary from the `jobpilot favorites` output, fill in `intro` for every candidate in `local/wave_favorites.json`, preview with `--dry-run`, and run `jobpilot wave-outreach` after user confirmation.

### Changed
- **Two job sources**: Jobs can come from both manual BOSS 「感兴趣」 favorites sync (`jobpilot favorites`) and automated city/keyword scans (`jobpilot scan`, `jobpilot enqueue-search`, `search` tasks); the five-level scheduler priority `verify_unknown > reply > approved_action > outreach > search` and `pacing.scan_city_pause_seconds` remain in place, and `jobpilot jobs --only-new` stays available for inspecting stored jobs.
- **Docs and agent guides** updated for the favorites workflow, the auto-unfavorite behavior, and the company scale range filter.

## [0.2.0] - 2026-12-08

### Added
- **Direct-to-point outreach mode（直发首联）**: Supports disabling BOSS Zhipin's default auto-greeting so the first message immediately delivers a tailored 1–2 sentence opener (`default_greeting=""`, `require_greeting=false` by default). Legacy two-step greeting + intro verification remains fully supported via config.
- **Safari automatic tab-leak cleanup (`prune_extra_chat_tabs`)**: Automatically closes duplicate `/web/geek/chat` tabs and restores the `job` tab to `/web/geek/jobs` after outreach redirects, preventing tab buildup during long waves.
- **Direct-chat-tab detection**: When clicking `立即沟通` navigates the active job tab directly into the matched chat conversation, `safari.py` sends immediately in place without redundant tab switching.
- **Search-time salary & company-scale extraction**: `do_search()` now captures `salary_display` and `company_scale` (`0-20人`, `100-499人`, etc.) directly from search cards, allowing `wave-outreach` to pre-skip micro companies before opening detail pages.
- **De-AI communication & layered vetting methodology**: Upgraded `AGENTS.md`, `SKILL.md`, and `templates/agent_protocol.example.md` with human-style short-message rules, track-grouped batching, anti-blocking safeguards, and raw-contact-info guards.
- **Unit test coverage**: Added tests for snapshot-level micro-company pre-skipping and direct-outreach `pending_intro` recovery.

### Changed
- `drivers/chrome/boss.mjs` updated for full parity with direct-to-point outreach (`default_greeting=""` / `require_greeting=false`).
- `scheduler.py` `verify_unknown` now supports recovery for both direct outreach and legacy two-step outreach.
- `wave.py` scan summary output now includes salary range and company scale columns.

## [0.1.0] - 2026-12-03

### Added
- Initial public release of **JobPilot** (MIT License, pure Python 3.10+ standard library core).
- **Dual-layer explicit state machine** (`src/jobpilot/state_machine.py`): Task Execution State Machine + Job Lifecycle Business State Machine with `job_stage_history` audit trail.
- **Dual browser drivers**: macOS background silent Safari AppleScript driver (`safari.py`, 56 cities) + cross-platform Chrome CDP fallback driver (`drivers/chrome/boss.mjs`, with macOS/Linux/Windows launchers).
- **Single-writer cross-process lock** (`lock.py`), UUID action idempotency, multi-source readonly deduplication, priority scheduler (`verify_unknown > reply > approved_action > outreach > search`), and zero-LLM unread watcher (`watcher.py`).
- **Wave Scan & Wave Outreach CLI** (`wave.py`) with human-like pacing, breather pauses, micro-company/city guards, and immediate halt on security check or platform limit.
- **Dual real-time monitoring**: zero-dependency terminal live dashboard (`jobpilot watch`) and single-file offline local SSE Web UI (`jobpilot ui`) with inline-editable approval drafts.
- **Agent-native scaffolding**: `AGENTS.md`, `SKILL.md`, reusable templates, customization guide, and GitHub Actions CI.
