# 03 · 搭配 AI Agent（Claude Code / Codex / Cursor / Antigravity）实战工作流

JobPilot 天生为 AI Agent 设计：根目录自带 [AGENTS.md](../AGENTS.md) 和 [SKILL.md](../SKILL.md)。当你用任意支持终端工具的 AI Coding Agent 打开本仓库时，AI 会自动知道该怎么调用 `jobpilot` CLI，并遵守“不编造履历 + 高风险需人工审批”的护栏。

---

## 一、首次初始化（3 分钟）

```bash
# 1. 安装 CLI（纯 Python 标准库，秒装）
pip install -e .

# 2. 初始化本地目录、SQLite 数据库和个人模板
jobpilot init
```

这会在你的本地生成以下被 `.gitignore` 严格忽略的私密文件：
- `config.json`：配置驱动（`safari`/`chrome`）、每日上限、排除城市、节流参数。
- `local/candidate_profile.md`：**填写真实经历事实库**（学历、技能、代表项目、GitHub 链接、严禁编造边界）。
- `local/agent_protocol.md`：定制你的探索赛道、过滤红线（如排除微型公司/外包/夜班）和汇报格式。

---

## 二、日常协作的 5 个高频指令

在 Safari（或专用 Chrome）手动登录 BOSS 后，打开你的 AI Agent，直接下达自然语言指令即可：

### 场景 1：检查未读 HR 回复并起草回复
你可以直接对 AI 说：
> “先查一下浏览器状态和未读消息，拉取每条未读的上下文，对照我的 `local/candidate_profile.md` 帮我起草回复；涉及薪资、约面试、换联系方式的先打审批闸门，常规职责沟通直接入队执行。”

AI 在底层会执行：
```bash
jobpilot status
jobpilot poll
jobpilot next-draft-task --fetch-chat
jobpilot submit-draft --task-id 12 --text "..." [--approval-gate salary_quote]
jobpilot drain --max-tasks 10
```

### 场景 2：分城多词扫岗 + 筛选高匹配岗位
你可以对 AI 说：
> “按 `local/scan_plan.json` 扫一波杭州和深圳的岗位，筛掉不合适的，只保留匹配度高的，按我的真实经历帮每个岗位写一条 1-3 句的定制自我介绍，先 `--dry-run` 给我看一遍。”

AI 在底层会执行：
```bash
jobpilot scan --plan local/scan_plan.json --tag w1
jobpilot jobs --only-new --limit 40
# AI 阅读 JD -> 生成 local/wave_1.json
jobpilot wave-outreach --file local/wave_1.json --dry-run
```

### 场景 3：同步 BOSS 收藏 + 定制首联
先在 BOSS 直聘网页上手动点「感兴趣」收藏心仪岗位，然后对 AI 说：
> “读取我在 BOSS 收藏的岗位，筛掉不合适的，只保留匹配度高的，按我的真实经历帮每个岗位写一条 1–3 句的定制自我介绍，先 `--dry-run` 给我看一遍。”

AI 在底层会执行：
```bash
jobpilot favorites
# AI 读取每个岗位的 JD、公司规模与薪资 -> 填写 local/wave_favorites.json 中每个 candidate 的 intro
jobpilot wave-outreach --file local/wave_favorites.json --dry-run
```

### 场景 4：确认无误后，后台低频静默发首联
确认 `--dry-run` 清单没问题后，对 AI 说：
> “没问题，按默认节奏把 `local/wave_1.json`（或 `local/wave_favorites.json`）发出去，发完给我一份五段式摘要。”

AI 执行：
```bash
jobpilot wave-outreach --file local/wave_1.json --wave-limit 30
```
期间每条自动等待 `8–14 秒`、每 10 条休息 `18–25 秒`；首联核验确认成功后会自动取消该岗位收藏（只移除收藏标记，与「不感兴趣」负反馈无关），发完自动落盘到：
- 结构化流水：`output/boss/YYYY-MM-DD.jsonl`
- 给人看的日报：`output/logs/YYYY-MM-DD.md`

### 场景 5：审批高风险任务
当 AI 把“报薪资”或“约面试”任务放进 `awaiting_approval` 后，你随时可以审核放行或拒绝：
```bash
jobpilot list-tasks --status awaiting_approval
jobpilot approve --task-id 15 --note "已核对时间和薪资口径"
jobpilot drain --max-tasks 5
```

---

## 三、推荐实战小贴士

1. **先少后多**：第一天建议 `--wave-limit 10` 跑通全流程，核对 `output/logs/` 里的回读证据是否准确。
2. **善用事实库防幻觉**：AI 写首联最怕瞎吹“精通高并发/10倍提效”，把你真实做过的开源项目、技术栈和量化数字清楚写进 `local/candidate_profile.md`，回复率会显著高于套话模板。
3. **遇到验证码立即人工接管**：不要试图硬刚风控，在原浏览器手动过验证后，再次运行 `jobpilot status` 确认恢复 `signed_in` 即可断点续跑（已经发过的岗位会自动被去重索引跳过）。
