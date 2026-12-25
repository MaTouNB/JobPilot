# 04 · 可定制化配置指南（含具体示例）

JobPilot 把**引擎逻辑**（`src/jobpilot/`）与**个人求职策略**（`config.json`、`local/` 下的 Markdown 与 JSON）完全拆开。你不需要改一行 Python 代码，就能定制成完全贴合自己背景的求职助手。

所有个人配置默认放在已被 `.gitignore` 忽略的 `config.json` 与 `local/` 目录，永远不会被误提交到 Git。

---

## 一、可定制项总览

| 定制维度 | 对应文件 / 参数 | 你能改什么 |
| --- | --- | --- |
| **1. 个人能力事实库** | `local/candidate_profile.md` | 你的真实学历、技术栈、项目经历、附件简历分工、严禁 AI 编造的边界 |
| **2. 选岗与沟通协议** | `local/agent_protocol.md` | 探索赛道、硬过滤红线、首联话术结构、哪些操作免审批/必审批 |
| **3. 节奏、风控与去重** | `config.json` / `.env` | 驱动切换、日上限、波次上限、随机抖动秒数、排除城市、微型公司开关、公司规模区间、历史台账去重 |
| **4. 城市与关键词计划** | `local/scan_plan.json` | 每次扫哪些城市、搜哪些关键词、每城抓多少条 |
| **5. 定制首联波次文件** | `local/wave_*.json` | 每家公司逐条定制的 1–3 句自我介绍 |
| **6. 扩展新招聘平台 / 驱动** | `src/jobpilot/drivers/` | 新增自定义浏览器驱动（如 Edge、拉勾、猎聘、脉脉等） |

---

## 二、具体定制示例

### 示例 1：把节奏调慢（更保守）或切换驱动 — `config.json`

比如你刚起号想更保守，且想跳过特定城市和 0–20 人微型团队：

```json
{
  "driver": "safari",
  "daily_cap": 80,
  "wave_limit": 20,
  "default_greeting": "Boss，您好",
  "skip_micro_company": true,
  "excluded_cities": ["城市A", "城市B"],
  "pacing": {
    "outreach_min_seconds": 12.0,
    "outreach_max_seconds": 20.0,
    "breather_every": 8,
    "breather_min_seconds": 25.0,
    "breather_max_seconds": 40.0,
    "scan_city_pause_seconds": 4.0,
    "max_consecutive_errors": 2
  },
  "readonly_ledgers": [
    "./local/old_applications.json"
  ],
  "readonly_jsonl_dirs": []
}
```

- **Windows / Linux 用户**只需把 `"driver"` 改成 `"chrome"`（或设置 `export JOBPILOT_DRIVER=chrome`）。
- **接受早期创业团队（0–20 人）**：把 `"skip_micro_company"` 改为 `false`，或命令行临时加 `--allow-micro`。
- **接入历史投递记录去重**：把你以前整理的 JSON 台账路径填进 `"readonly_ledgers"`，系统以只读方式索引 `url` / `platform_job_id` / `company+role+city`，自动跳过已投过的岗位。

---

### 示例 2：定制你的「个人真实能力事实库」— `local/candidate_profile.md`

AI 写首联最怕说空话（如“我学习能力强、精通各种架构”）。把事实库写具体，AI 才能精准匹配每份 JD：

```markdown
## 1. 基本概况
- 学历：2024 届软件工程本科
- 状态：在职看机会，1 个月内到岗
- 目标城市：杭州、上海、深圳（可远程）

## 2. 核心技能（严禁夸大）
- 主力：Python (FastAPI)、TypeScript (Next.js)、PostgreSQL、Docker
- 熟悉：LLM API / RAG / Agent 工作流、Linux 运维排查
- 了解（勿写精通）：Kubernetes、Rust

## 3. 代表项目
### 项目 A：内部工单自动分类与问答助手
- 做了什么：用 FastAPI + 向量检索 + 结构化校验实现自动分流与知识库溯源
- 真实结果：将客服常见工单的首次响应耗时从 15 分钟降到 2 分钟以内
```

**效果对比**：
- 没事实库时 AI 写的首联：*“您好，我对贵司 AI 开发岗很感兴趣，我熟悉大模型和 Python，期待聊聊！”*（HR 基本不回）
- 有事实库后 AI 写的首联：*“您好，看到贵司在招负责企业知识库与工单自动化的 AI 开发工程师。我主导过基于 FastAPI + 向量检索的工单问答助手，把常见工单首响压缩到了 2 分钟内，想了解下这个岗位目前更偏内部提效还是面向客户交付？”*（精准、真实、有推进问题）

---

### 示例 3：按不同求职方向定制扫描计划 — `local/scan_plan.json`

比如你同时探索「前端全栈」和「AI 应用开发」，但不同城市想搜不同词：

```json
[
  {
    "city": "杭州",
    "keywords": ["AI应用开发", "Next.js全栈", "Agent工程师"],
    "limit": 12
  },
  {
    "city": "深圳",
    "keywords": ["大模型应用开发", "前端开发工程师"],
    "limit": 10
  },
  {
    "city": "101190400",
    "keywords": ["Python后端", "自动化测试"],
    "limit": 8
  }
]
```

> 提示：`city` 字段支持内置的 **56 座常用城市中文名**，也支持直接填写 BOSS 搜索 URL 里的 **9 位城市编码**（如苏州 `101190400`），未收录的城市无需改代码即可直接扫。

执行命令：
```bash
jobpilot scan --plan local/scan_plan.json --tag daily_w1
```

---

### 示例 4：限定公司规模区间 — `config.json`

比如你只想投 20–999 人的团队，跳过 1000 人以上的大厂：

```json
{
  "company_scale_min": 20,
  "company_scale_max": 999
}
```

**效果对比**：
- 未配置（`null` 表示该侧不限）时：公司规模为 `20-99人`、`10000人以上` 的岗位都会进入首联。
- 配置后：首联时公司规模不在 `20–999` 区间内的岗位直接跳过（如 `10000人以上`）；页面未标明规模的岗位默认保留。

> 提示：`company_scale_min` / `company_scale_max` 单位为人数，`null` 表示该侧不限；`jobpilot favorites` 生成候选文件后，首联时会自动跳过区间外岗位。

---

### 示例 5：定制你自己的审批闸门与权限边界 — `local/agent_protocol.md`

系统内置 7 种审批闸门标签（`attachment`、`salary_quote`、`contact_share`、`interview_schedule`、`relocation`、`resume_edit`、`feedback`）。你可以在 `local/agent_protocol.md` 里灵活放宽或收紧：

- **保守模式（默认推荐）**：所有回复草稿都走人工审批，只让 AI 自动扫岗、读取收藏和起草：
  - 在协议里写明：“所有 `reply` 任务的 `submit-draft` 均附加 `--approval-gate contact_share` 暂停等待我 `jobpilot approve`。”
- **半自动模式**：常规技术栈/工作内容问答直接回复，仅报薪资、约面试、换微信时挂闸门：
  - 示例命令：`jobpilot submit-draft --task-id 12 --text "目前看 XX-XXK，具体可结合岗位职责沟通" --approval-gate salary_quote`
  - 你在终端 `jobpilot watch` 看到待审批提醒后，核对无误敲一行 `jobpilot approve --task-id 12 && jobpilot drain --max-tasks 1` 即可发出。

---

### 示例 6：定制岗位业务状态机推进 — `jobpilot stage`

除了首联和跳过会自动推进状态机外，面试流程里的每一步都可以用 CLI 留痕记录（自动写入 `job_stage_history` 审计表，实时反映在 `jobpilot watch` 漏斗中）：

```bash
# 对方在聊天里索要简历，你在 BOSS 点击发送请求后
jobpilot stage --job-id 42 --to resume_requested --reason "已发起附件简历请求，待对方同意"

# 对方同意并查看后
jobpilot stage --job-id 42 --to resume_sent --reason "气泡确认已发送给对方"

# 约好一面时间
jobpilot stage --job-id 42 --to interview --reason "周四 14:00 腾讯会议技术一面"

# 查看全量漏斗
jobpilot pipeline
```

---

### 示例 7：用命令行或环境变量临时覆盖配置（不改文件）

配置优先级严格为：**CLI 参数 > 环境变量 > `config.json` > 默认值**。

```bash
# 临时切到 Chrome CDP 驱动 + 只发 5 条试跑 + 允许微型公司
JOBPILOT_DRIVER=chrome jobpilot wave-outreach \
  --file local/wave_1.json \
  --wave-limit 5 \
  --allow-micro \
  --dry-run
```
