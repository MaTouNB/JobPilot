# Changelog

All notable changes to **JobPilot** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
