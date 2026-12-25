# 05 · BOSS 直聘求职端页面 DOM、URI 与交互避坑手册

> 本文档整理自 BOSS 直聘网页求职端（`www.zhipin.com`）的前端路由、DOM 选择器与 Vue 2 组件行为实测，用于帮助开发者理解 `safari.py` / `boss.mjs` 驱动的设计与维护，避开虚拟滚动、弹窗残留、后台 CSS 动画节流等常见坑。
>
> 注：页面结构可能随平台前端更新而变化，若选择器有变动欢迎提 PR 更新。

---

## 一、求职端核心 URI 与 SPA 路由地图

### 1. 常用入口页面
| 页面 | URL | 说明 |
| --- | --- | --- |
| 职位搜索页 | `https://www.zhipin.com/web/geek/jobs?city=<9位城市码>&query=<关键词>` | 左侧列表 + 右侧详情面板 |
| 聊天工作台 | `https://www.zhipin.com/web/geek/chat` | 未读筛选、会话流、工具栏 |
| 职位详情页 | `https://www.zhipin.com/job_detail/<encryptJobId>.html` | 独立页，含公司规模与工商信息 |
| 公司主页 | `https://www.zhipin.com/gongsi/<encryptBrandId>.html` | 公司简介与在招职位 |
| 个人中心 | `https://www.zhipin.com/web/geek/recommend` | 沟通过 / 已投递 / 面试 / 感兴趣；收藏列表为其中「感兴趣」Tab（`span[ka="personal_top_interest"]`） |
| 简历管理页 | `https://www.zhipin.com/web/geek/resume` | 在线简历与附件简历库（最多 3 份） |
| 隐私保护 | `https://www.zhipin.com/web/geek/privacy-set?type=privacySet&from=1` | 屏蔽公司、拉黑管理 |
| 通知与常用语 | `https://www.zhipin.com/web/geek/notify-set` | 常用语、默认打招呼语设置 |

### 2. 登录态与安全验证特征区分（避坑重点）
- **真正触发验证**：路径为 `/security-check/`，或 `document.title` / 首屏正文命中 `安全验证|完成以下验证|请完成验证`。
- **伪掉线误报坑**：有时 URL 仅残留 `_security_check=` 查询参数，但顶栏头像（`.nav-figure img`）正常加载，属于历史跳转残留而非掉线。驱动中通过 `!(/_security_check=/.test(location.search) && !account)` 做了精准区分。

---

## 二、核心页面 DOM 结构与稳定选择器

### 1. `/web/geek/chat` 聊天工作台

#### （1）左栏：联系人列表与筛选（`boss-list`）
- **筛选项容器**：`.chat-user .label-list` / `.user-container .label-list`
  - 一级 Tab：`.label-name` -> `全部`、`未读(N)`、`新招呼`、`更多`（子筛选项：`仅沟通`、`有交换`、`有面试`、`不感兴趣`）。
- **虚拟滚动坑**：DOM 可见项为 `.friend-content`，**列表采用虚拟滚动，未滚入视口的联系人不在 DOM 中**。
  - **解法**：读取全部未读时，先点击 `未读` Tab，再通过 Vue 组件树（从 `.main-wrap.__vue__` 向下遍历 `$options.name === 'boss-list'`）读取 `list$` 并在 `hasMore$` 为真时调用 `loadMore()`，读完切回 `全部` Tab 保持界面整洁。

#### （2）右栏顶部：会话头与「更多」菜单
- **头部容器**：`.chat-conversation .top-info-content`（发送任何消息前必须先核对头部包含目标公司或招聘者名称，防止串会话）。
- **「更多」菜单项**：`.more-setting li`（包含 `置顶/取消置顶`、`备注`、`黑名单/取消黑名单`、`不感兴趣`、`删除`、`举报`；其中 `不感兴趣/删除/举报` 禁止自动触发）。

#### （3）右栏中部：消息气泡与交互卡片
- **消息列表**：`.chat-conversation .message-item`
  - 我方消息：`.item-myself`（送达/已读状态 `.message-status.status-read`）
  - 对方消息：`.item-friend`
- **附件简历两条路径（极易误判，务必区分！）**：
  1. **路径 A（对方主动发「求简历」卡片）**：
     - 卡片特征：`我想要一份您的附件简历，您是否同意` + `拒绝` / `同意`（外框 `.message-dialog-both.message-card-wrap.boss-green`）。
     - 核验送达证据：气泡出现 `您的附件简历 ... 已发送给Boss`（或 `已发送给对方`）。
  2. **路径 B（我方主动点工具栏「发简历」）**：
     - 仅发出申请气泡：`附件简历请求已发送` + `<文件名>.pdf 点击预览附件简历`。
     - **严禁把路径 B 记作“已送达”**！必须等对方点击同意后出现 `对方已同意，您的附件简历已发送给对方` 才算正式送达。
- **工作地点确认卡**：`.message-item.item-friend .item-dialog`（含 `您是否接受此工作地点?` 与 `暂不考虑` / `可以接受`）。

#### （4）右栏底部：输入框与工具栏
- **输入框**：`#chat-input`（`contenteditable="true"`）
  - **避坑**：默认回车即发送，因此**发送正文不要包含换行符 `\n`**，单条建议控制在 450 字以内。
  - 在 Vue 2 响应式表单中赋值后，务必触发 `input` 与 `change` 事件，确保发送按钮移除 `.disabled` 状态。
- **发送按钮**：`button.btn-v2.btn-sure-v2.btn-send[d-c="62013"]`
- **工具栏按钮（必须点内层 `[d-c]` 元素，不要点外层 `.toolbar-btn-content`）**：
  - 表情：`[d-c="62005"]`
  - 常用语：`[d-c="62003"]`
  - 发简历：`.chat-controls [d-c="62009"]`
  - 换电话：`.chat-controls [d-c="62007"]`（高风险审批项）
  - 换微信：`.chat-controls [d-c="62011"]`（高风险审批项）

### 2. `/web/geek/jobs` 职位搜索页
- **左侧卡片**：`.job-card-wrap`（内含 `a.job-name`、`.boss-name`、`.company-location`、`.job-salary`、`.tag-list`）。
  - **点击避坑**：不要直接点 `a.job-name`（会打开新标签页），应点击卡片内非链接区域（如 `.tag-list` / `.job-salary` / `.job-info`）以刷新右侧详情面板 `.job-detail-box`。
- **右侧详情面板**：`.job-detail-box`（含 `.job-name`、`.desc` / `.job-sec-text`、`.tag-list li`、`.boss-info-attr`、`.op-btn-chat`）。

### 3. `/web/geek/recommend` 个人中心「感兴趣」收藏列表

`jobpilot favorites` 依赖以下页面结构读取「感兴趣」收藏列表（仅 Safari 驱动实现，Chrome 驱动暂不支持）：

- **Tab 栏**：容器 `.job-tab.user-jobs-tab-nav`；各 Tab 为带 `ka` 属性的 `span`：`personal_top_added` 沟通过、`personal_top_submitted` 已投递、`personal_top_interview` 面试、`personal_top_interest` 感兴趣、`personal_top_online-apply` 网申记录；当前 Tab 带 `current` 类（点击 `span[ka="personal_top_interest"]` 切到「感兴趣」）。「感兴趣」下还有子 Tab「职位收藏」`personal_sub_position_focus` 与「公司收藏」`personal_sub_company_focus`，默认选中职位收藏。
- **列表容器**：Tab 栏的下一个兄弟元素 `ul.user-jobs-ul`。
- **岗位卡片**：列表容器中的 `li.item-boss`，字段如下（2026-12 实测）：
  - 岗位链接：`.job-info .job-name a[href*="/job_detail/"]`，可能带 `securityId` 查询参数，需只取 `/job_detail/<id>.html` 路径；
  - 岗位名：`.job-name-text`；地点：`.location em`（如 `上海·普陀区·真如`）；
  - 薪资与要求：`.job-info .gray`（如 `200-250元/天 在校/应届 本科`）；
  - 公司名：`.company-info .text b`；行业、融资、规模：`.company-info .text .gray span`；
  - 招聘者：`.img-box h3.name`（首个 `span` 为姓名，`.gray` 为头衔）；
  - 卡片内还有「立即沟通」「取消感兴趣」按钮，读取时**不要点击**。
- **分页**：地址带 `page` 参数，当前实现只读取第一页。
- **空列表**：显示 `.data-blank-empty-wrap`「暂时未有关注的职位」。

### 4. `/job_detail/<encryptJobId>.html` 职位详情页
- 标题：`.job-banner .name h1`；薪资：`.job-banner .salary`
- 沟通按钮：`a.btn-startchat, .btn-startchat`（文案为 `立即沟通` 或 `继续沟通`）
- 收藏按钮：`.job-op a.btn-interest`
  - 已收藏：带 `active` 类，文案「取消感兴趣」，`ka="top_job_detail_like_cancel"`；
  - 未收藏：无 `active` 类，文案「感兴趣」，`ka="top_job_detail_like"`；
  - `wave-outreach` 首联核验确认后会点击取消并回读按钮状态，未确认前不重复点击（仅 Safari 驱动实现）；该动作只移除收藏标记，与「不感兴趣」负反馈无关。
- 完整 JD：`.job-sec-text`
- 公司侧栏：`.sider-company`（包含公司名、人员规模如 `0-20人` / `100-499人`、融资阶段、行业、公司主页链接 `/gongsi/<id>.html`）
- 日沟通余量提醒弹窗：达到约 120 次时可能弹出含 `还剩N次沟通` 的提示框，非硬限额，可点击确认继续；真正上限提示为 `沟通次数已达上限|今日沟通.*上限|您已达到沟通上限`，触发后必须立即停机。

---

## 三、深度避坑记录：聊天页「发简历」弹窗与后台 CSS 过渡节流

在实测后台操作 BOSS 聊天窗「发简历」时，以下 4 个隐蔽机制最容易导致脚本“点了没反应”：

1. **事件绑定在内层 `[d-c="62009"]`**：点击外层 `.toolbar-btn-content` 不会触发 `handleSendResume()`；且该方法有前置守卫，部分未互发消息的会话会直接静默 `return false`。
2. **必须选中 `li .resume-name` 解锁发送按钮**：`.choose-resume-dialog` 打开时默认 `resumeId === ""`，发送按钮处于禁用态，需点击具体附件项的 `.resume-name` 才解锁 `button.btn-confirm`。
3. **过滤页面残留的失活 `.dialog-wrap`**：页面 DOM 中常残留其他 `.dialog-wrap.deactive` 节点，定位弹窗必须同时校验可见性与目标类名（`.choose-resume-dialog`）。
4. **Safari 后台标签页的 CSS `transitionend` 节流**：
   - 弹窗确认提交网络请求的回调挂在 Vue `<transition>` 退场动画结束事件（`@after-leave -> handleClosed()`）上。
   - 当 Safari 处于后台未聚焦时，WebKit 会节流 CSS 动画事件，可能导致退场回调延迟甚至未触发。
   - **铁律**：任何涉及弹窗提交的写操作，**必须回读或刷新核验消息气泡**；未见确切送达/请求气泡前严禁重复点击。
