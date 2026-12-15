from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PacingConfig:
    outreach_min_seconds: float = 8.0
    outreach_max_seconds: float = 14.0
    breather_every: int = 10
    breather_min_seconds: float = 18.0
    breather_max_seconds: float = 25.0
    scan_city_pause_seconds: float = 2.5
    max_consecutive_errors: int = 2


@dataclass(frozen=True)
class Settings:
    driver: str = "safari"
    db_path: Path = Path("data/jobpilot.sqlite3")
    output_dir: Path = Path("output")
    lock_path: Path = Path.home() / ".jobpilot" / "browser.lock"
    daily_cap: int = 150
    wave_limit: int = 35
    default_greeting: str = ""
    require_greeting: bool = False
    skip_micro_company: bool = True
    allow_unfunded_small: bool = False
    allow_angel_small: bool = False
    allow_junk: bool = False
    junk_companies_path: Path = Path("data/junk_companies.json")
    excluded_cities: tuple[str, ...] = ()
    readonly_ledgers: tuple[Path, ...] = ()
    readonly_jsonl_dirs: tuple[Path, ...] = ()
    pacing: PacingConfig = dc_field(default_factory=PacingConfig)


def _default_driver() -> str:
    return "safari" if sys.platform == "darwin" else "chrome"


def _load_json_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _expand_path(raw: str | Path) -> Path:
    return Path(raw).expanduser()


def load_settings(
    config_path: str | Path | None = None,
    db_override: str | Path | None = None,
    output_override: str | Path | None = None,
    driver_override: str | None = None,
) -> Settings:
    """Load runtime settings with priority: explicit args > env vars > config.json > defaults."""
    cfg_file = (
        _expand_path(config_path)
        if config_path
        else _expand_path(os.environ.get("JOBPILOT_CONFIG", "config.json"))
    )
    raw = _load_json_config(cfg_file)

    env_driver = os.environ.get("JOBPILOT_DRIVER") or os.environ.get("BOSS_DRIVER")
    driver = (driver_override or env_driver or str(raw.get("driver") or _default_driver())).strip().lower()

    db_path = _expand_path(
        db_override
        or os.environ.get("JOBPILOT_DB")
        or raw.get("db_path")
        or "data/jobpilot.sqlite3"
    )
    output_dir = _expand_path(
        output_override
        or os.environ.get("JOBPILOT_OUTPUT_DIR")
        or raw.get("output_dir")
        or "output"
    )
    lock_env = os.environ.get("JOBPILOT_LOCK_PATH")
    lock_path = _expand_path(lock_env or raw.get("lock_path") or (Path.home() / ".jobpilot" / "browser.lock"))

    daily_cap = int(os.environ.get("JOBPILOT_DAILY_CAP") or raw.get("daily_cap") or 150)
    wave_limit = int(os.environ.get("JOBPILOT_WAVE_LIMIT") or raw.get("wave_limit") or 35)
    env_greeting = os.environ.get("JOBPILOT_DEFAULT_GREETING")
    default_greeting = (
        env_greeting if env_greeting is not None else str(raw.get("default_greeting") or "")
    ).strip()
    require_greeting = bool(raw.get("require_greeting", False))
    skip_micro = bool(raw.get("skip_micro_company", True))
    allow_unfunded_small = bool(raw.get("allow_unfunded_small", False))
    allow_angel_small = bool(raw.get("allow_angel_small", False))
    allow_junk = bool(raw.get("allow_junk", False))
    junk_companies_path = _expand_path(
        os.environ.get("JOBPILOT_JUNK_COMPANIES")
        or raw.get("junk_companies_path")
        or (db_path.parent / "junk_companies.json")
    )
    excluded_cities = tuple(str(c).strip() for c in (raw.get("excluded_cities") or []) if str(c).strip())

    readonly_ledgers = tuple(_expand_path(p) for p in (raw.get("readonly_ledgers") or []) if str(p).strip())
    raw_jsonl_dirs = [_expand_path(p) for p in (raw.get("readonly_jsonl_dirs") or []) if str(p).strip()]
    boss_jsonl_dir = output_dir / "boss"
    if boss_jsonl_dir not in raw_jsonl_dirs:
        raw_jsonl_dirs.append(boss_jsonl_dir)

    raw_pacing = raw.get("pacing") if isinstance(raw.get("pacing"), dict) else {}
    pacing = PacingConfig(
        outreach_min_seconds=float(raw_pacing.get("outreach_min_seconds", 8.0)),
        outreach_max_seconds=float(raw_pacing.get("outreach_max_seconds", 14.0)),
        breather_every=int(raw_pacing.get("breather_every", 10)),
        breather_min_seconds=float(raw_pacing.get("breather_min_seconds", 18.0)),
        breather_max_seconds=float(raw_pacing.get("breather_max_seconds", 25.0)),
        scan_city_pause_seconds=float(raw_pacing.get("scan_city_pause_seconds", 2.5)),
        max_consecutive_errors=int(raw_pacing.get("max_consecutive_errors", 2)),
    )

    return Settings(
        driver=driver,
        db_path=db_path,
        output_dir=output_dir,
        lock_path=lock_path,
        daily_cap=daily_cap,
        wave_limit=wave_limit,
        default_greeting=default_greeting,
        require_greeting=require_greeting,
        skip_micro_company=skip_micro,
        allow_unfunded_small=allow_unfunded_small,
        allow_angel_small=allow_angel_small,
        allow_junk=allow_junk,
        junk_companies_path=junk_companies_path,
        excluded_cities=excluded_cities,
        readonly_ledgers=readonly_ledgers,
        readonly_jsonl_dirs=tuple(raw_jsonl_dirs),
        pacing=pacing,
    )
