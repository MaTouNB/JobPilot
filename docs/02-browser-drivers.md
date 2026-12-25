# 02 · 浏览器驱动方案：Safari 后台静默 vs Chrome CDP

接入 BOSS 直聘最常见的痛点是：**每次跑脚本都新开无痕浏览器、Cookie 丢失反复扫码、或者 Playwright/CDP 频繁新建关闭标签页触发刷新/验证**。

JobPilot 遵循 **「浏览器由人常驻，程序只复用已登录标签页、不私自拉起新窗口、不绕过登录/验证码」** 原则，提供两套驱动：

---

## 方案对比

| 维度 | 方案 A：`safari`（macOS 默认主力） | 方案 B：`chrome`（跨平台回退） |
| --- | --- | --- |
| **适用系统** | macOS | Windows / Linux / macOS |
| **技术原理** | AppleScript `do JavaScript` 复用已打开的 Safari BOSS 标签页 | Playwright `connectOverCDP` 连接专用 Chrome Profile（默认 `127.0.0.1:9333`） |
| **额外依赖** | **零依赖**（仅需 Python 3.10+） | Node.js 18+ & `drivers/chrome` 安装 `playwright-core` |
| **体验优势** | **全程后台静默执行，绝不 `activate` 抢占前台焦点**；复用日常真实浏览器指纹，避免 CDP 特征引发刷新 | 跨平台通用，Windows / Linux 均可直接跑 |
| **注意事项** | 需在 Safari 一次性勾选“允许来自 Apple 事件的 JavaScript” | 不要将专用 Profile 与日常 Chrome 混用，避免 `SingletonLock` 冲突 |

---

## 一、macOS Safari 驱动配置（推荐，1 分钟完成）

1. 打开 macOS **Safari** -> 菜单栏 **设置（Settings）** -> **高级（Advanced）** -> 勾选 **“显示网页开发者功能”**。
2. 菜单栏出现 **开发（Develop）** 后，点击 **开发 -> 开发者设置**（或直接在开发菜单中）勾选 **“允许来自 Apple 事件的 JavaScript”**。
3. 在 Safari 中打开并手动登录 [https://www.zhipin.com/web/geek/chat](https://www.zhipin.com/web/geek/chat)（保持标签页常驻，无需把 Safari 留在前台，甚至可以最小化到其他桌面空间）。
4. 终端验证连接：
   ```bash
   jobpilot status
   ```
   看到 `"state": "signed_in"` 即表示就绪！

> **后台静默原理**：`src/jobpilot/drivers/safari.py` 仅使用 `tell application "Safari" to do JavaScript ... in tab t of window w` 与 `make new tab at end of tabs`，**全程不调用 `activate`**，所以你可以正常写代码、看文档，JobPilot 在后台安静扫岗、同步收藏（`jobpilot favorites`）和读未读。

---

## 二、Chrome CDP 驱动配置（Windows / Linux / Chrome 用户）

### 1. 安装 Node 依赖（仅需一次）
```bash
cd drivers/chrome
npm install
```

### 2. 启动专用常驻 Chrome（固定 9333 端口，仅绑定 127.0.0.1）

- **macOS / Linux**：
  ```bash
  ./scripts/boss-browser.sh start
  ./scripts/boss-browser.sh status
  ```
- **Windows (PowerShell)**：
  ```powershell
  .\scripts\boss-browser.ps1 -Action start
  .\scripts\boss-browser.ps1 -Action status
  ```

### 3. 手动登录并切换驱动
在刚弹出的专用 Chrome 窗口手动扫码登录 BOSS 直聘，然后设置环境变量（或在 `config.json` 中将 `"driver"` 设为 `"chrome"`）：
```bash
export JOBPILOT_DRIVER=chrome
jobpilot status
```

---

## 三、登录态判定与安全规则

两个驱动共享以下判定逻辑：
- `signed_in`：可见顶栏头像/简历入口，允许继续执行。
- `signed_out`：跳回 `/web/user/` 登录页或出现登录按钮，立即停止并通知本人登录。
- `verification`：路径命中 `/security-check/` 或出现安全验证文案，**立即熔断停机**并交由本人在浏览器内手动完成。
- `restricted`（仅 Safari 驱动）：跳到 `/web/passport/zp/403.html`「访问受限」限流页，**立即熔断停机**并带回页面写明的恢复时间，恢复前请勿重试。
- `unknown` / `disconnected`：浏览器未打开 BOSS 标签页或无法识别 DOM，记录停点等待人工检查。

**严禁事项**：
- 严禁同一 BOSS 账号同时运行两套自动化进程（请保证全局锁有效）。
- 严禁尝试自动绕过登录、短信验证或滑块安全验证。
