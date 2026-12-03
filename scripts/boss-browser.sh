#!/usr/bin/env bash
set -euo pipefail

BOSS_CDP_PORT="${BOSS_CDP_PORT:-9333}"
BOSS_PROFILE="${BOSS_PROFILE:-$HOME/.jobpilot/chrome-profile}"
BOSS_START_URL="https://www.zhipin.com/web/geek/chat"
CDP_VERSION_URL="http://127.0.0.1:${BOSS_CDP_PORT}/json/version"

cmd="${1:-status}"

check_cdp() {
  curl -sf --max-time 2 "${CDP_VERSION_URL}" 2>/dev/null || true
}

start_chrome() {
  mkdir -p "${BOSS_PROFILE}"
  echo "正在启动 JobPilot 专用 Chrome（端口 ${BOSS_CDP_PORT}，Profile: ${BOSS_PROFILE}）..."
  case "$(uname -s)" in
    Darwin)
      open -na "Google Chrome" --args \
        --user-data-dir="${BOSS_PROFILE}" \
        --remote-debugging-address=127.0.0.1 \
        --remote-debugging-port="${BOSS_CDP_PORT}" \
        --no-first-run \
        --no-default-browser-check \
        "${BOSS_START_URL}"
      ;;
    Linux)
      CHROME_BIN="${CHROME_BIN:-$(command -v google-chrome || command -v chromium || command -v chromium-browser || true)}"
      if [[ -z "${CHROME_BIN}" ]]; then
        echo "未找到 Chrome/Chromium，请通过环境变量 CHROME_BIN 指定可执行文件路径。"
        exit 1
      fi
      nohup "${CHROME_BIN}" \
        --user-data-dir="${BOSS_PROFILE}" \
        --remote-debugging-address=127.0.0.1 \
        --remote-debugging-port="${BOSS_CDP_PORT}" \
        --no-first-run \
        --no-default-browser-check \
        "${BOSS_START_URL}" >/dev/null 2>&1 &
      ;;
    *)
      echo "请使用 scripts/boss-browser.ps1（Windows）或手动带 --remote-debugging-port=${BOSS_CDP_PORT} 启动 Chrome。"
      exit 1
      ;;
  esac
}

case "${cmd}" in
  start)
    info="$(check_cdp)"
    if [[ -n "${info}" ]]; then
      echo "专用 Chrome 已在运行中（端口 ${BOSS_CDP_PORT}），无需重复启动。"
      exit 0
    fi
    start_chrome
    echo "已发送启动请求。首次使用请在打开的 Chrome 窗口手动登录 BOSS 直聘。"
    ;;
  status)
    info="$(check_cdp)"
    if [[ -z "${info}" ]]; then
      echo "状态：未运行（http://127.0.0.1:${BOSS_CDP_PORT} 无响应）"
      exit 1
    fi
    browser="$(printf '%s' "${info}" | sed -n 's/.*"Browser"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')"
    echo "状态：运行中（端口 ${BOSS_CDP_PORT}）"
    echo "Browser：${browser:-未知}"
    ;;
  stop)
    echo "为避免损坏 Chrome Profile 会话数据，本脚本不直接 kill 进程。"
    echo "请切换到 JobPilot 专用 Chrome 窗口正常退出（macOS 按 ⌘Q）。"
    ;;
  *)
    echo "用法: $0 {start|status|stop}"
    exit 2
    ;;
esac
