# Changelog

All notable changes to **JobPilot** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-15

### Added
- **Standalone cross-platform filtering engine (`src/jobpilot/filters.py`)**:
  - **2D `scale × funding_stage` company quality filter**: blocks `0-20人` micro companies across all rounds (`micro_company_skipped`), blocks unfunded/unknown (`small_unfunded_skipped`) and angel-round (`small_angel_skipped`, overridable) `20-99人` small companies while allowing VC-backed `A/B/C/D/已上市` teams, and allows `100人以上` mid/large companies across all stages.
  - **Local junk company blocklist (`data/junk_companies.json`)**: deterministic exact or `>=4`-character normalized substring matching (`junk_company_skipped`) to avoid collateral false-blocking of affiliated parent brands; ships with `templates/junk_companies.example.json`.
  - **Junk/bait role pattern filter (`junk_role_skipped`)**: blocks obvious spam/low-value roles (riders, telemarketing, bait training loans, pure manual labeling, etc.) with zero false positives on legitimate engineering/presales/implementation/QA/ops roles.
  - **Native BOSS URL filter encoding**: supports `scale`, `stage`, `degree`, and `experience` labels or numeric codes in `jobpilot scan` and scan plans (`SCALE_CODES`, `STAGE_CODES`, `DEGREE_CODES`, `EXP_CODES`).
- **Safe `mark_not_interested` action (`jobpilot not-interested`)**:
  - Marks existing spam chats or `新招呼` threads as `不感兴趣` in Safari with virtual-list `scrollToIndex`, safe reason-modal selection (strictly avoiding any `屏蔽公司` option), and `relationType === 5` / removal verification, with optional `--record-junk` persistence.
- **Local blocklist CLI (`jobpilot junk list | add | check`)**: inspect, append, and dry-check filtering rules from the command line.
- **Protocol & vetting upgrades**: documented 5-point first-round outsourcing vetting checklist, daily quota clarification (existing-chat follow-ups do not consume the daily new-outreach cap), and recommendation-feed hygiene rules.
- **Expanded unit test suite**: added `tests/test_filters.py` covering 2D scale × stage filtering, URL param encoding, junk blocklist matching, role regex precision, wave normal-skip handling, and `jobpilot junk` CLI.

### Changed
- `safari.py` now extracts `brandScaleName`, `brandStageName`, and `brandIndustry` from search card Vue data and skips blocked cards before clicking into detail panes.
- `wave.py` now pre-evaluates `evaluate_junk_filter` on snapshot metadata and classifies all 5 filter skip stages + `already_chatting` as `NORMAL_SKIP_STAGES` (never incrementing `consecutive_errors`).
- `config.py` and `config.example.json` expose `allow_unfunded_small`, `allow_angel_small`, `allow_junk`, and `junk_companies_path`.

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
