from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

SHANGHAI = timezone(timedelta(hours=8))


def now() -> str:
    """Return current ISO-8601 timestamp in Asia/Shanghai (+08:00)."""
    return datetime.now(SHANGHAI).isoformat(timespec="seconds")


def shanghai_today() -> str:
    """Return current YYYY-MM-DD date in Asia/Shanghai."""
    return datetime.now(SHANGHAI).strftime("%Y-%m-%d")


def shanghai_date_time() -> tuple[str, str]:
    """Return (YYYY-MM-DD, HH:MM) in Asia/Shanghai."""
    current = datetime.now(SHANGHAI)
    return current.strftime("%Y-%m-%d"), current.strftime("%H:%M")


def field(record: dict[str, Any] | None, name: str) -> str:
    """Safely extract and trim a string/int field from a dict."""
    if not isinstance(record, dict):
        return ""
    value = record.get(name)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return ""
