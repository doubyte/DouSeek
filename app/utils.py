from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

TAG_RE = re.compile(r"<[^>]+>")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
SPACE_RE = re.compile(r"\s+")
QUIET_HOURS_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


def strip_html(value: str | None) -> str:
    if not value:
        return ""
    plain = ANSI_RE.sub("", html.unescape(value))
    plain = TAG_RE.sub(" ", plain)
    return SPACE_RE.sub(" ", plain).strip()


def normalize_keywords(raw_keywords: str | None) -> list[str]:
    if not raw_keywords:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for keyword in raw_keywords.split(","):
        cleaned = keyword.strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def get_zoneinfo(tz_name: str | None) -> timezone | ZoneInfo:
    if not tz_name:
        return timezone.utc
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return timezone.utc


def format_datetime(value: str | None, tz_name: str = "Asia/Shanghai") -> str:
    if not value:
        return "未知"
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(get_zoneinfo(tz_name)).strftime("%Y-%m-%d %H:%M:%S")


def format_iso_datetime(value: str | None, tz_name: str = "Asia/Shanghai") -> str:
    if not value:
        return "未知"
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(get_zoneinfo(tz_name)).strftime("%Y-%m-%d %H:%M:%S")


def truncate_text(value: str, max_length: int) -> str:
    value = value.strip()
    if max_length <= 0 or len(value) <= max_length:
        return value
    return value[: max_length - 1].rstrip() + "…"


def escape_html(value: str) -> str:
    return html.escape(value, quote=True)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_quiet_hours(raw: str | None) -> tuple[int, int] | None:
    """Parse 'HH:MM-HH:MM' into (start_minutes, end_minutes) or return None if invalid."""
    if not raw:
        return None
    cleaned = raw.strip().replace("：", ":").replace("～", "-").replace("~", "-")
    match = QUIET_HOURS_RE.match(cleaned)
    if not match:
        return None
    sh, sm, eh, em = (int(group) for group in match.groups())
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min == end_min:
        return None
    return start_min, end_min


def normalize_quiet_hours(raw: str | None) -> str | None:
    parsed = parse_quiet_hours(raw)
    if parsed is None:
        return None
    start_min, end_min = parsed
    return f"{start_min // 60:02d}:{start_min % 60:02d}-{end_min // 60:02d}:{end_min % 60:02d}"


def is_in_quiet_hours(
    quiet_hours: str | None,
    tz_name: str = "Asia/Shanghai",
    now: datetime | None = None,
) -> bool:
    parsed = parse_quiet_hours(quiet_hours)
    if parsed is None:
        return False
    start_min, end_min = parsed
    current = now or datetime.now(get_zoneinfo(tz_name))
    if current.tzinfo is None:
        current = current.replace(tzinfo=get_zoneinfo(tz_name))
    else:
        current = current.astimezone(get_zoneinfo(tz_name))
    now_min = current.hour * 60 + current.minute
    if start_min < end_min:
        return start_min <= now_min < end_min
    # Crosses midnight, e.g. 23:00-07:00
    return now_min >= start_min or now_min < end_min


def extract_scope_prefix(payload: str) -> tuple[str, str]:
    """Extract optional 'title:' or 'all:' prefix from a rule input.

    Returns (match_scope, stripped_payload).
    """
    cleaned = payload.strip()
    lowered = cleaned.lower()
    for prefix, scope in (("title:", "title"), ("标题:", "title"), ("标题：", "title"), ("all:", "all")):
        if lowered.startswith(prefix):
            return scope, cleaned[len(prefix) :].strip()
    return "all", cleaned


def parse_interactive_rule_input(payload: str) -> tuple[str, str, str]:
    """Parse interactive rule input supporting optional scope & regex prefixes in either order.

    Examples:
        're:dmit.*eb'         -> ('regex', 'all', 'dmit.*eb')
        'title:re:dmit.*eb'   -> ('regex', 'title', 'dmit.*eb')
        're:title:dmit.*eb'   -> ('regex', 'title', 'dmit.*eb')
        'title:dmit + corona' -> ('combo', 'title', 'dmit + corona')
        'oracle,免费鸡'        -> ('plain', 'all', 'oracle,免费鸡')

    Returns (kind, match_scope, body) where kind is 'regex' | 'combo' | 'plain'.
    """
    scope = "all"
    is_regex = False
    remaining = payload.strip()

    for _ in range(2):
        lowered = remaining.lower()
        matched_prefix = False
        for prefix, new_scope in (
            ("title:", "title"),
            ("标题:", "title"),
            ("标题：", "title"),
            ("all:", "all"),
        ):
            if lowered.startswith(prefix):
                scope = new_scope
                remaining = remaining[len(prefix) :].strip()
                matched_prefix = True
                break
        if matched_prefix:
            continue

        for prefix in ("re:", "regex:", "正则:", "正则："):
            if lowered.startswith(prefix):
                is_regex = True
                remaining = remaining[len(prefix) :].strip()
                matched_prefix = True
                break
        if not matched_prefix:
            break

    if is_regex:
        return "regex", scope, remaining
    if "+" in remaining and "," not in remaining and "，" not in remaining:
        parts = [p.strip() for p in remaining.split("+") if p.strip()]
        if len(parts) >= 2:
            return "combo", scope, " + ".join(parts)
    return "plain", scope, remaining


def split_named_rule_input(raw: str) -> tuple[str, str]:
    """Split optional rule name from regex input.

    Supported formats:
      - '北美家宽运营商 :: (?<![a-z0-9])(verizon|cox)(?![a-z0-9])' -> ('北美家宽运营商', '...')
      - Two lines: line1 = name (<=40 chars, no regex anchor/lookaround), line2 = pattern
      - Plain regex -> ('', raw)
    """
    cleaned = raw.strip()
    if not cleaned:
        return "", ""

    if " :: " in cleaned:
        left, _, right = cleaned.partition(" :: ")
        name, body = left.strip(), right.strip()
        if name and body:
            return name[:40], body

    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    if len(lines) == 2:
        name, body = lines[0], lines[1]
        if len(name) <= 40 and not any(tok in name for tok in ("(?=", "(?<", "(?!", "\\b", "^", "$")):
            return name, body

    return "", cleaned
