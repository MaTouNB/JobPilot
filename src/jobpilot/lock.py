from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from jobpilot.common import now

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]


def _try_lock(handle) -> bool:
    if fcntl is not None:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
    if msvcrt is not None:  # pragma: no cover - Windows fallback
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    return True


def _unlock(handle) -> None:
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    elif msvcrt is not None:  # pragma: no cover - Windows fallback
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass


def resolve_lock_path(override: str | Path | None = None) -> Path:
    if override:
        return Path(override).expanduser()
    env = os.environ.get("JOBPILOT_LOCK_PATH")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".jobpilot" / "browser.lock"


@contextmanager
def browser_lock(wait_seconds: float = 0.0, lock_file: str | Path | None = None) -> Iterator[Path]:
    """Cross-process exclusive browser lock enforcing Single-Writer access."""
    target = resolve_lock_path(lock_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = open(target, "a+", encoding="utf-8")
    deadline = time.monotonic() + max(0.0, float(wait_seconds))
    acquired = False
    try:
        while True:
            if _try_lock(handle):
                acquired = True
                break
            if time.monotonic() >= deadline:
                raise ValueError("另一个 BOSS 浏览器操作正在进行（未获取到全局锁）")
            time.sleep(0.1)
        handle.seek(0)
        handle.truncate()
        handle.write(f"pid={os.getpid()} acquired_at={now()}\n")
        handle.flush()
        yield target
    finally:
        if acquired:
            _unlock(handle)
        handle.close()
