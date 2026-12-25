# 01 · 架构设计与核心概念

JobPilot 的核心设计原则只有一句话：**把「想」和「做」彻底拆开**。

传统求职脚本容易踩两个坑：
1. **无脑群发**：同一套模板海投，回复率低，且高频操作容易触发风控；
2. **全塞给一个 AI 对话**：AI 又看网页、又记状态、又发消息，对话一长就失忆、重发、串会话，或者把“发了简历请求”误记成“对方已收到简历”。

JobPilot 把整套流程拆成 **大脑（LLM）+ 骨架（Runtime）+ 手（静默浏览器驱动）** 三层：

```mermaid
flowchart TD
    W["Watcher 值守器（每 45 秒读未读，零 LLM 消耗）"] -->|"未读快照变化"| Q["SQLite 任务队列与状态库"]
    S["Wave Scan 分城多词扫岗"] -->|"入库与多源去重"| Q
    F["Favorites 收藏同步（用户在 BOSS 手动收藏）"] -->|"入库与多源去重"| Q
    Q --> R["Scheduler 优先级调度器"]
    R -->|"1. 需读 JD / 写草稿"| L["LLM Agent（只读写草稿，不直接碰浏览器）"]
    L -->|"回写定制话术"| Q
    R -->|"2. 命中高风险闸门"| H["Human-in-the-loop 人工审批"]
    H -->|"jobpilot approve"| Q
    R -->|"3. 抢占跨进程全局锁"| B["唯一浏览器执行者（Safari 后台 / Chrome CDP）"]
    B -->|"回读气泡核验 & 写 JSONL/MD 日志"| Q
```

---

## 一、核心工程机制

| 机制 | 解决什么问题 | 实现位置 |
| --- | --- | --- |
| **单写者全局锁（Single Writer）** | 防止多个 Agent 或定时任务同时切标签页、串会话 | `src/jobpilot/lock.py`（Unix `fcntl.flock` / Windows `msvcrt`） |
| **动作 UUID 幂等（Idempotency）** | 防止网络超时或重试导致对同一个 HR 重复发消息 | `platform_actions` 表 + `task_queue.token UNIQUE` |
| **多源去重索引** | 跨 SQLite、每日 JSONL、外部历史台账自动防重 | `src/jobpilot/store.py`（强匹配 `job_id`/`url` + 弱提示 `company+role+city`） |
| **收藏同步入库** | 把用户在 BOSS 手动收藏的岗位同步入库、补全 JD 并生成首联候选文件 | `src/jobpilot/favorites.py`（`jobpilot favorites`） |
| **首联后自动取消收藏** | `wave-outreach` 首联确认后点击「取消感兴趣」并回读按钮状态，移出收藏（仅移除收藏标记，与「不感兴趣」负反馈无关） | `src/jobpilot/drivers/safari.py` / `src/jobpilot/wave.py` |
| **动作生命周期状态机** | 替代靠对话记忆续跑，异常可断点续传与自动回查 | `needs_draft` / `planned` / `awaiting_approval` / `approved` / `running` / `confirmed` / `failed` / `unknown` |
| **两步首联核验** | 不只发干巴巴的默认招呼，也不遗漏定制自我介绍 | 先点「立即沟通」核验默认招呼，再补发定制介绍并回读气泡；仅发出一半记 `pending_intro` 自动补发 |
| **类人节流与熔断** | 控制节奏、拒绝暴力刷屏 | `src/jobpilot/wave.py`（随机间隔 + 每 N 条长停顿 + 遇安全验证/限额/连错即停） |

---

## 二、调度优先级（从高到低）

1. **`verify_unknown`（优先级 1）**：优先回查上次结果不明（`unknown` / `pending_intro`）的会话，确认是否已发出或补发缺失的自我介绍。
2. **`reply`（优先级 2）**：优先处理已收到对方消息的热会话，避免错过高意向 HR。
3. **`approved_action`（优先级 3）**：执行本人明确 `approve` 放行的高风险动作。
4. **`outreach`（优先级 4）**：按波次执行两步首联。
5. **`search`（优先级 5）**：执行 `jobpilot scan` 扫描新岗位补充候选池。

---

## 三、双层显式状态机（代码强校验）

JobPilot 在 [state_machine.py](../src/jobpilot/state_machine.py) 中实现了**两层解耦的状态机**，所有非法流转都会直接抛出 `InvalidTransitionError`：

### 1. 任务执行状态机（`task_queue.status`）

管控每一条浏览器/草稿任务的生死与断点恢复：

```mermaid
stateDiagram-v2
    [*] --> needs_draft: "需 LLM 起草（如新未读回复）"
    [*] --> planned: "草稿就绪且无需逐条审批"
    needs_draft --> planned: "submit-draft（常规动作）"
    needs_draft --> awaiting_approval: "submit-draft（命中审批闸门）"
    awaiting_approval --> approved: "jobpilot approve"
    awaiting_approval --> failed: "jobpilot reject"
    planned --> running: "调度器领任务"
    approved --> running: "调度器领任务"
    running --> confirmed: "回读页面获得明确气泡证据"
    running --> failed: "明确跳过或不可执行"
    running --> unknown: "超时/未见回执/仅发出一半"
    unknown --> confirmed: "verify_unknown 回查确认或补发成功"
    unknown --> failed: "回查确认无效"
```

### 2. 岗位业务生命周期状态机（`job_states.stage` + `job_stage_history` 审计表）

管控每一个岗位从发现到 Offer 的招聘漏斗，并自动与执行事件联动（首联成功自动进入 `contacted`，规则过滤自动进入 `skipped`，回复确认自动进入 `chatting`，其余阶段通过 `jobpilot stage` 推进，通过 `jobpilot pipeline` 或 `jobpilot watch` 实时查看）：

```mermaid
stateDiagram-v2
    [*] --> discovered: "扫岗/收藏入库"
    discovered --> shortlisted: "筛选入选"
    discovered --> skipped: "城市/微型公司/规则跳过"
    shortlisted --> contacted: "两步首联核验通过"
    discovered --> contacted: "直接首联通过"
    contacted --> chatting: "对方回复/实质沟通"
    chatting --> resume_requested: "发起附件简历请求"
    resume_requested --> resume_sent: "对方同意/确认送达"
    chatting --> resume_sent: "同意对方求简历卡片"
    resume_sent --> interview: "约面/进入面试轮次"
    chatting --> interview: "直接约面"
    interview --> offer: "拿到 Offer"
    contacted --> rejected: "婉拒/岗位关闭"
    chatting --> rejected: "婉拒/放弃"
    interview --> rejected: "面试未通过"
```

---

## 四、人工审批闸门（Approval Gates）

`store.APPROVAL_GATES` 内置以下 7 类高风险动作标签，一旦携带即强制进入 `awaiting_approval`：

- `attachment`：发送简历附件
- `salary_quote`：对外报出或修改薪资期望
- `contact_share`：主动提供手机号或微信号
- `interview_schedule`：约定或确认具体面试时间
- `relocation`：异地线下面试与差旅安排
- `resume_edit`：修改在线简历或隐私范围
- `feedback`：点击「不感兴趣」/ 负向反馈
