from __future__ import annotations

import os
import sys
from typing import Any

from jobpilot.drivers import chrome, safari


def active_driver(override: str | None = None) -> str:
    env = os.environ.get("JOBPILOT_DRIVER") or os.environ.get("BOSS_DRIVER")
    default = "safari" if sys.platform == "darwin" else "chrome"
    return (override or env or default).strip().lower()


def run_browser(task: dict[str, Any], driver: str | None = None) -> dict[str, Any]:
    """Dispatch a browser atomic action to the active driver (safari or chrome)."""
    chosen = active_driver(driver)
    if chosen == "safari":
        if sys.platform != "darwin":
            raise ValueError("Safari AppleScript 驱动仅支持 macOS；非 macOS 请设置 JOBPILOT_DRIVER=chrome")
        return safari.run_safari(task)
    if chosen == "chrome":
        return chrome.run_chrome(task)
    raise ValueError(f"不支持的浏览器驱动：{chosen}（可选：safari / chrome）")
