from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any


def _chrome_driver_dir() -> Path:
    override = os.environ.get("JOBPILOT_CHROME_DRIVER_DIR")
    if override:
        return Path(override).expanduser()
    # Repo layout: <repo>/src/jobpilot/drivers/chrome.py -> <repo>/drivers/chrome
    repo_candidate = Path(__file__).resolve().parents[3] / "drivers" / "chrome"
    if repo_candidate.is_dir():
        return repo_candidate
    cwd_candidate = Path.cwd() / "drivers" / "chrome"
    return cwd_candidate


def run_chrome(task: dict[str, Any], timeout: int = 360) -> dict[str, Any]:
    """Run an atomic task against the dedicated Chrome CDP window via Node/Playwright."""
    driver_dir = _chrome_driver_dir()
    script = driver_dir / "boss.mjs"
    if not script.is_file():
        raise ValueError(
            f"未找到 Chrome CDP 驱动脚本：{script}。请确保在 JobPilot 仓库目录运行或设置 JOBPILOT_CHROME_DRIVER_DIR。"
        )
    try:
        proc = subprocess.run(
            ["node", str(script)],
            input=json.dumps(task, ensure_ascii=False),
            text=True,
            capture_output=True,
            timeout=timeout,
            cwd=driver_dir,
        )
        return json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise ValueError(
            "Chrome CDP 浏览器连接失败，请先启动专用 Chrome 窗口（scripts/boss-browser.sh start），并确认 drivers/chrome 已执行 npm install"
        ) from error
