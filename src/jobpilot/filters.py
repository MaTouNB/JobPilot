from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Iterable

SCALE_CODES: dict[str, str] = {
    "不限": "0",
    "0-20人": "301",
    "20-99人": "302",
    "100-499人": "303",
    "500-999人": "304",
    "1000-9999人": "305",
    "10000人以上": "306",
}

STAGE_CODES: dict[str, str] = {
    "不限": "0",
    "未融资": "801",
    "天使轮": "802",
    "A轮": "803",
    "B轮": "804",
    "C轮": "805",
    "D轮及以上": "806",
    "已上市": "807",
    "不需要融资": "808",
}

DEGREE_CODES: dict[str, str] = {
    "不限": "0",
    "初中及以下": "209",
    "中专/中技": "208",
    "高中": "206",
    "大专": "202",
    "本科": "203",
    "硕士": "204",
    "博士": "205",
}

EXP_CODES: dict[str, str] = {
    "不限": "0",
    "在校生": "108",
    "应届生": "102",
    "经验不限": "101",
    "1年以内": "103",
    "1-3年": "104",
    "3-5年": "105",
    "5-10年": "106",
    "10年以上": "107",
}

NORMAL_SKIP_STAGES: frozenset[str] = frozenset(
    {
        "micro_company_skipped",
        "small_unfunded_skipped",
        "small_angel_skipped",
        "junk_company_skipped",
        "junk_role_skipped",
        "already_chatting",
    }
)

JUNK_ROLE_PATTERN = re.compile(
    r"(网约车|代驾|招司机|专车司机|货车司机|骑手|送餐员|外卖员|分拣员|搬运工|普工|操作工|"
    r"保安|保洁|主播|带货|直播运营|直播中控|切片|在线打字|录入员|打字员|"
    r"电话销售|电销|网销|销售代表|销售专员|销售学徒|设备销售|储备销售|高意向客户转化|客户转化|"
    r"助贷|贷款专员|催收|信用卡推广|保险代理|房产经纪|置业顾问|"
    r"卖课|招生顾问|课程顾问|培训贷|无薪试岗|AI标注|数据标注员|纯标注)"
)

DEFAULT_JUNK_COMPANIES_PATH = Path("data/junk_companies.json")


def resolve_junk_companies_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path).expanduser()
    env = os.environ.get("JOBPILOT_JUNK_COMPANIES")
    if env:
        return Path(env).expanduser()
    return DEFAULT_JUNK_COMPANIES_PATH


def encode_filter_param(val: Any, code_map: dict[str, str]) -> str:
    """Encode BOSS filter labels or numeric codes into comma-separated URL query values."""
    if val is None or val == "":
        return ""
    raw_items: Iterable[Any] = val if isinstance(val, (list, tuple)) else str(val).split(",")
    codes: list[str] = []
    for item in raw_items:
        s = str(item).strip()
        if not s:
            continue
        if s in code_map:
            code = code_map[s]
        elif re.fullmatch(r"\d+", s):
            code = s
        else:
            raise ValueError(f"未收录的筛选项：{s}")
        if code not in codes:
            codes.append(code)
    return ",".join(codes)


def is_micro_company(scale_text: str) -> bool:
    """Return True if company scale is under 20 people (0-20人)."""
    s = (scale_text or "").replace(" ", "").strip()
    return bool(re.search(r"0-20人|<20人|20人以下", s))


def is_small_company(scale_text: str) -> bool:
    """Return True if company scale is 20-99人."""
    s = (scale_text or "").replace(" ", "").strip()
    return bool(re.search(r"20-99人", s))


def is_large_or_mid_company(scale_text: str) -> bool:
    """Return True if company scale is 100人以上."""
    s = (scale_text or "").replace(" ", "").strip()
    return bool(re.search(r"100-499人|500-999人|1000-9999人|10000人以上", s))


def evaluate_company_filter(
    scale_text: str,
    stage_text: str = "",
    *,
    allow_micro: bool = False,
    allow_unfunded_small: bool = False,
    allow_angel_small: bool = False,
) -> tuple[bool, str, str]:
    """Evaluate 2D scale x funding filter; returns (blocked, skip_stage, reason)."""
    scale = (scale_text or "").strip()
    stage = (stage_text or "").replace(" ", "").strip()

    if is_micro_company(scale) and not allow_micro:
        return (
            True,
            "micro_company_skipped",
            f"公司规模为「{scale}」，按 20 人以下排除规则跳过",
        )

    if is_small_company(scale):
        if re.search(r"(A轮|B轮|C轮|D轮|已上市|上市)", stage, re.I):
            return (False, "", "")
        if re.search(r"天使轮", stage):
            if allow_angel_small:
                return (False, "", "")
            return (
                True,
                "small_angel_skipped",
                f"公司为「{scale} · {stage}」，按 20-99人天使轮默认跳过规则跳过",
            )
        if not allow_unfunded_small:
            stage_disp = stage or "融资未知"
            return (
                True,
                "small_unfunded_skipped",
                f"公司为「{scale} · {stage_disp}」，按 20-99人未融资/不需要融资排除规则跳过",
            )

    return (False, "", "")


def _norm_company(name: str) -> str:
    """Normalize company name for deterministic local blocklist matching."""
    return re.sub(r"[\s·()（）\-_.,，。]+", "", (name or "")).casefold()


def load_junk_companies(path: str | Path | None = None) -> list[dict[str, str]]:
    """Load local junk company entries from JSON file."""
    target = resolve_junk_companies_path(path)
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("companies") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for item in items:
        if isinstance(item, dict) and (item.get("name") or "").strip():
            out.append(
                {
                    "name": str(item.get("name") or "").strip(),
                    "reason": str(item.get("reason") or "").strip(),
                    "added_at": str(item.get("added_at") or "").strip(),
                }
            )
        elif isinstance(item, str) and item.strip():
            out.append({"name": item.strip(), "reason": "", "added_at": ""})
    return out


def save_junk_company(name: str, reason: str = "", path: str | Path | None = None) -> bool:
    """Idempotently append a junk company entry to the local blocklist."""
    clean_name = (name or "").strip()
    if not clean_name:
        return False
    target = resolve_junk_companies_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = load_junk_companies(target)
    cand_norm = _norm_company(clean_name)
    for item in existing:
        if _norm_company(item.get("name") or "") == cand_norm:
            return False
    today = time.strftime("%Y-%m-%d")
    existing.append(
        {
            "name": clean_name,
            "reason": (reason or "").strip(),
            "added_at": today,
        }
    )
    payload = {"updated_at": today, "companies": existing}
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, target)
    return True


def _match_junk_company(company: str, junk_companies: list[dict[str, Any]]) -> tuple[str, str] | None:
    """Match a company against junk_companies using exact or >=4-char substring match."""
    cand_norm = _norm_company(company)
    if not cand_norm:
        return None
    for item in junk_companies:
        entry_name = item.get("name") or "" if isinstance(item, dict) else str(item)
        ent_norm = _norm_company(entry_name)
        if not ent_norm:
            continue
        if cand_norm == ent_norm or (len(ent_norm) >= 4 and ent_norm in cand_norm):
            reason = item.get("reason") or "" if isinstance(item, dict) else ""
            return entry_name, reason
    return None


def evaluate_junk_filter(
    company: str = "",
    role: str = "",
    scale_text: str = "",
    stage_text: str = "",
    *,
    junk_companies: list[dict[str, Any]] | None = None,
    junk_path: str | Path | None = None,
    allow_micro: bool = False,
    allow_unfunded_small: bool = False,
    allow_angel_small: bool = False,
    allow_junk: bool = False,
) -> tuple[bool, str, str]:
    """Evaluate local junk company/role blocklist and 2D scale x stage quality filter."""
    if not allow_junk:
        entries = load_junk_companies(junk_path) if junk_companies is None else junk_companies
        comp_hit = _match_junk_company(company, entries)
        if comp_hit:
            _, reason = comp_hit
            detail = f"（{reason}）" if reason else ""
            return (
                True,
                "junk_company_skipped",
                f"公司「{company}」已列入本地垃圾公司拦截名单{detail}，避免沟通",
            )
        role_match = JUNK_ROLE_PATTERN.search(role or "")
        if role_match:
            return (
                True,
                "junk_role_skipped",
                f"岗位「{role}」命中垃圾/水岗特征（{role_match.group(1)}），避免沟通",
            )

    return evaluate_company_filter(
        scale_text,
        stage_text,
        allow_micro=allow_micro,
        allow_unfunded_small=allow_unfunded_small,
        allow_angel_small=allow_angel_small,
    )
