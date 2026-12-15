# JobPilot

> **Agent-Native 本地求职工作流引擎与静默浏览器驱动（BOSS 直聘）**
>
> 把「**大脑（LLM 读 JD & 写定制草稿）**」「**骨架（SQLite 状态机 / 队列 / 去重 / 审批闸门）**」「**手（macOS Safari 后台静默驱动 / Chrome CDP）**」彻底解耦，让 Claude Code / Codex / Cursor / Antigravity / Gemini CLI 变成靠谱、可控、不编造履历的求职搭子。

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Release](https://img.shields.io/badge/Version-v0.3.0-orange.svg)](CHANGELOG.md)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)
[![Zero Dependencies](https://img.shields.io/badge/Core_Deps-Zero_(Stdlib)-brightgreen.svg)](pyproject.toml)

---

## 为什么做 JobPilot？

市面上的求职自动化脚本通常有两个极端：
- **纯 RPA 群发插件**：千篇一律的模板海投，回复率极低，高频操作还容易触发风控；
- **直接让 AI 接管浏览器**：AI 既读页面、又记状态、又点发送，上下文一长就会失忆、重复发消息、串会话，甚至把“发了简历请求”误判成“对方已收到 PDF”。

**JobPilot 用工程化的 Runtime 解决这些问题**：
1. **想和做彻底分离**：LLM 只对照你的「[个人真实能力事实库](templates/candidate_profile.example.md)」读 JD、写 1–3 句定制自我介绍，**绝不编造经历**；浏览器执行层只负责拿锁、点击、发送并**回读气泡核验**。
2. **后台静默接入 BOSS 直聘**：
   - **macOS 主力方案（`safari`）**：通过 AppleScript + `do JavaScript` 复用你日常已登录的 Safari 标签页，**全程不抢前台焦点、零第三方 Python 依赖**，避开 Chrome CDP 容易触发防刷新的问题。
   - **跨平台回退方案（`chrome`）**：支持 Windows / Linux / macOS，通过独立 Chrome Profile + 固定本地 CDP 端口 `9333` 稳定复用会话。
3. **单写者锁 + 幂等 + 双层显式状态机**：
   - 跨进程文件锁防并发串会话；UUID `token` 防重试重发；
   - **任务执行状态机**（`needs_draft -> planned / awaiting_approval -> running -> confirmed / unknown`）+ **岗位生命周期状态机**（`discovered -> shortlisted -> contacted -> chatting -> resume_requested -> resume_sent -> interview -> offer`），代码级强校验合法流转并记录完整审计历史；
   - 两步首联如果只发出默认招呼，自动记 `pending_intro` 并在下一轮以最高优先级补发。
4. **智能二维过滤 + 推荐流净化 + 双模实时监控（终端 & 极简本地网页）**：
   - 内置「规模 × 融资轮次」二维过滤（默认拦截 `0-20人` 微企及未融资 `20-99人` 小厂、放行机构背书 A/B/C/D/上市小厂及 `100人+` 中大厂）、本地垃圾公司名单与水岗拦截（`src/jobpilot/filters.py`），以及安全的 `jobpilot not-interested` 推荐流净化（绝不误点「屏蔽公司」）；
   - 内置随机抖动（8–14s/条、每 10 条休息 18–25s）、排除城市护栏；遇安全验证/登录失效/日上限**立即停机交人处理**；
   - **终端党**：`jobpilot watch` 每 2 秒只读刷新进度条、实时投递公司明细与状态机漏斗；
   - **图形界面党**：`jobpilot ui --open` 一键启动零依赖单文件本地监控台（`127.0.0.1:8765`，SSE 实时推送），支持 3 个极简 Tab：**投递动态**（左列公司、右看话术与时间线、一键标面试）、**待我拍板**（直接改字批准审批草稿）、**整体进度**（转化漏斗），均不抢占浏览器全局锁。
5. **开箱即用的 AI Agent 规范**：仓库内置 [AGENTS.md](AGENTS.md) 和 [SKILL.md](SKILL.md)，用任意主流 AI Coding Agent 打开项目即可按协议直接协作。

---

## 系统架构

```mermaid
flowchart TD
    W["Watcher 值守器（每 45 秒读未读，零 LLM 消耗）"] -->|"未读快照变化"| Q["SQLite 任务队列与状态库"]
    S["Wave Scan 分城多词扫岗"] -->|"入库与多源去重"| Q
    Q --> R["Scheduler 优先级调度器"]
    R -->|"读 JD / 写草稿"| L["LLM Agent（只写草稿，不碰浏览器）"]
    L -->|"submit-draft / wave.json"| Q
    R -->|"命中高风险闸门"| H["Human-in-the-loop 人工审批"]
    H -->|"jobpilot approve"| Q
    R -->|"抢占跨进程全局锁"| B["唯一浏览器执行者（Safari 后台 / Chrome CDP）"]
    B -->|"回读气泡核验 & 写 JSONL/MD 日志"| Q
```

调度优先级：`verify_unknown（回查待核验）> reply（回复新消息）> approved_action（已批准动作）> outreach（两步首联）> search（扫新岗）`

---

## 3 分钟快速上手

### 1. 安装（纯 Python 3.10+ 标准库，零依赖）

```bash
git clone https://github.com/MaTouNB/JobPilot.git
cd JobPilot
pip install -e .
jobpilot init
```

`jobpilot init` 会自动创建本地数据库和被 `.gitignore` 忽略的个人工作目录：
- `config.json`：驱动类型、日上限、节流节奏、排除城市、历史台账路径
- `local/candidate_profile.md`：**填写你的真实履历与项目事实库**（防 AI 编造）
- `local/agent_protocol.md`：定制你的求职赛道、硬过滤条件和权限边界

### 2. 配置浏览器会话（二选一）

#### 方案 A：macOS Safari 后台静默驱动（推荐，零依赖）
1. 打开 Safari -> **设置 -> 高级** -> 勾选「显示网页开发者功能」。
2. 菜单栏 **开发 -> 开发者设置** -> 勾选「**允许来自 Apple 事件的 JavaScript**」。
3. 在 Safari 打开并手动登录 [https://www.zhipin.com/web/geek/chat](https://www.zhipin.com/web/geek/chat)（放后台即可，无需前置）。
4. 验证状态：
   ```bash
   jobpilot status
   ```

#### 方案 B：Chrome 固定 CDP 端口（Windows / Linux / Chrome 用户）
1. 安装可选 Node 连接器依赖：`cd drivers/chrome && npm install`
2. 启动专用 Chrome 窗口并手动登录 BOSS：
   - macOS / Linux：`./scripts/boss-browser.sh start`
   - Windows PowerShell：`.\scripts\boss-browser.ps1 -Action start`
3. 切换驱动并验证：
   ```bash
   export JOBPILOT_DRIVER=chrome
   jobpilot status
   ```

> 详细配置与排错见 [docs/02-browser-drivers.md](docs/02-browser-drivers.md)。

---

## 核心 CLI 命令速查

```bash
# 1. 状态检查与未读轮询（零 LLM 消耗）
jobpilot status
jobpilot poll                                 # 单次检查未读并入队 reply 任务
jobpilot poll --loop --interval 45            # 后台 45 秒轮询值守

# 2. 分城多词扫描（支持规模/融资/学历/经验原生筛选 + 自动入库与过滤）
jobpilot scan --cities 杭州,深圳 --keywords AI应用开发,Agent --scale 100-499人,500-999人 --limit 15
jobpilot scan --plan templates/scan_plan.example.json --tag w1

# 3. 查看未联系新岗位 & 拉取完整 JD
jobpilot jobs --only-new --limit 30
jobpilot job-detail --url "https://www.zhipin.com/job_detail/<id>.html"

# 4. 预览并执行一波节流两步首联（推荐先 --dry-run）
jobpilot wave-outreach --file local/wave_1.json --dry-run
jobpilot wave-outreach --file local/wave_1.json --wave-limit 30

# 5. LLM 草稿协作 + 人工审批闸门
jobpilot next-draft-task --fetch-chat
jobpilot submit-draft --task-id 1 --text "回复正文" --approval-gate salary_quote
jobpilot list-tasks --status awaiting_approval
jobpilot approve --task-id 1
jobpilot drain --max-tasks 10

# 6. 双层状态机与实时监控（终端 / 本地 SSE 网页二选一）
jobpilot ui --open                            # 启动极简本地实时监控台 (http://127.0.0.1:8765)
jobpilot watch                                # 实时终端监控面板（每 2 秒刷新，只读不抢锁）
jobpilot watch --once                         # 输出单帧快照
jobpilot pipeline                             # 查看岗位生命周期漏斗与流转历史
jobpilot stage --job-id 1 --to interview --reason "周四一面"

# 7. 推荐流净化与本地垃圾拦截名单管理
jobpilot junk list                            # 查看本地垃圾公司拦截名单
jobpilot junk add --company "示例垃圾公司" --reason "纯水岗/坑外包"
jobpilot junk check --company "示例科技" --role "IT运维" --scale 20-99人 --stage 未融资
jobpilot not-interested --company "示例广告公司" --tab-scope new_greeting --record-junk

# 8. 今日进度与多源去重查询
jobpilot stats
jobpilot check-dedup --company "示例科技" --role "AI工程师"
```

---

## 什么可以定制？（开箱改配置，不用改代码）

所有个人策略都放在 `.gitignore` 忽略的 `config.json` 与 `local/` 目录中：

| 定制项 | 配置文件 | 典型用法示例 |
| --- | --- | --- |
| **个人经历事实库** | `local/candidate_profile.md` | 写清真实技术栈、项目量化结果与禁止 AI 编造的红线 |
| **求职赛道与过滤** | `local/agent_protocol.md` | 设定探索方向、排除外包/夜班、放宽或收紧审批规则 |
| **节流与风控护栏** | `config.json` | 调整 `daily_cap`、`wave_limit`、随机间隔秒数、`excluded_cities`、`skip_micro_company` |
| **扫描城市与关键词** | `local/scan_plan.json` | 支持内置 56 座城市中文名或任意 9 位 BOSS 城市码 |
| **历史台账防重** | `config.json` -> `readonly_ledgers` | 挂载你以往整理的投递 JSON，自动跳过已联系岗位 |
| **驱动切换** | `JOBPILOT_DRIVER` / `--driver` | macOS 默认 `safari` 后台静默，Win/Linux 切 `chrome` CDP |

详细配置范例（含前后对比）见 **[04 · 可定制化配置指南（含具体示例）](docs/04-customization-guide.md)**。

---

## 搭配 AI Agent 使用（最爽的打开方式）

把 `JobPilot` 目录直接交给 **Claude Code / Codex / Cursor / Antigravity / Gemini CLI**：
- Agent 会自动读取根目录的 [AGENTS.md](AGENTS.md) / [SKILL.md](SKILL.md) 以及你的 `local/candidate_profile.md`；
- 你可以直接说：
  - *“帮我查一下未读 HR 消息，对照我的事实库起草回复，涉及薪资和约面试的打上审批闸门”*
  - *“按我的扫描计划扫一波杭州和深圳岗位，筛掉不合适的，给高匹配岗位写定制自我介绍并先 `--dry-run` 给我看”*
  - *“核对没问题，跑这一波首联，跑完按五段式给我汇报”*

完整人机协作流见 [docs/03-agent-workflow.md](docs/03-agent-workflow.md)。

---

## 目录结构

```text
JobPilot/
├── AGENTS.md / SKILL.md           # 主流 AI Coding Agent 开箱即用协议与 Skill
├── pyproject.toml                 # 纯标准库 Python 包与 jobpilot CLI 入口
├── config.example.json            # 运行参数、节流与多源去重配置模板
├── src/jobpilot/
│   ├── config.py                  # 配置加载（CLI 参数 > 环境变量 > config.json）
│   ├── filters.py                 # 二维规模×融资过滤、本地垃圾公司名单、水岗正则与 URL 筛选编码
│   ├── db.py                      # SQLite 模式迁移与岗位快照入库
│   ├── lock.py                    # 跨进程单写者文件锁（Unix fcntl / Windows msvcrt）
│   ├── state_machine.py           # 双层显式状态机（任务执行状态机 + 岗位业务漏斗状态机）
│   ├── store.py                   # 优先级队列、审批闸门、多源去重索引
│   ├── monitor.py                 # 零依赖终端实时只读监控面板（jobpilot watch）
│   ├── ui.py                      # 零依赖本地 SSE 实时监控网页（jobpilot ui）
│   ├── browser.py                 # 带锁 + UUID 幂等的浏览器动作路由
│   ├── watcher.py                 # 零 LLM 未读快照轮询器
│   ├── scheduler.py               # 优先级队列执行器（含 pending_intro 自动补发）
│   ├── wave.py                    # 分城多词扫描 & 节流熔断波次首联引擎
│   ├── runlog.py                  # 每日 JSONL 流水 & 人类可读 Markdown 日志
│   ├── cli.py                     # 统一 CLI 入口
│   └── drivers/
│       ├── safari.py              # macOS Safari AppleScript 后台静默驱动（56 城）
│       └── chrome.py              # Chrome CDP 子进程封装
├── drivers/chrome/                # 可选 Node.js + Playwright CDP 回退驱动
├── scripts/                       # macOS/Linux/Windows 专用 Chrome 启动脚本
├── templates/                     # 个人事实库、Agent 协议、扫描与首联样例模板
├── docs/                          # 架构设计、双驱动指南、Agent 工作流、可定制化指南、BOSS DOM 避坑手册
└── tests/                         # 单元测试（零浏览器依赖，可直接跑）
```

---

## 延伸阅读

- [01 · 架构设计与双层状态机](docs/01-architecture.md)
- [02 · 浏览器驱动方案：Safari 后台静默 vs Chrome CDP](docs/02-browser-drivers.md)
- [03 · 搭配 AI Agent 实战工作流](docs/03-agent-workflow.md)
- [04 · 可定制化配置指南（含具体示例）](docs/04-customization-guide.md)
- [05 · BOSS 直聘求职端页面 DOM、URI 与交互避坑手册](docs/05-boss-dom-handbook.md)
- [CHANGELOG · 版本更新日志](CHANGELOG.md)

---

## 测试

```bash
python -B -m unittest discover -s tests -v
```

---

## 合规与安全免责声明（Disclaimer）

1. 本项目仅用于**个人求职信息整理、沟通辅助与效率提升**，基于 MIT 协议开源。
2. 本项目**不包含**任何破解、逆向加密签名、自动登录、验证码/滑块绕过或恶意爬取功能；遇到登录失效或平台安全验证时会强制熔断停机，交由用户本人在浏览器手动处理。
3. 使用者应严格遵守目标招聘平台的服务条款与社区规范，合理控制请求频率与单日沟通量，不得用于批量骚扰、商业爬取或任何违规用途。因滥用本项目导致的账号限制或法律风险由使用者自行承担。

---

## 欢迎贡献（PR Welcome）

非常欢迎社区一起完善：
- Windows / Linux 下 Chrome / Edge 驱动的进一步优化
- 适配更多招聘平台（如拉勾、猎聘、脉脉、LinkedIn 等）的统一 Driver 接口
- 更多 AI Agent 平台的 Skill / MCP 封装
