from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_id_list(value: str | None) -> tuple[int, ...]:
    if not value:
        return tuple()
    result: list[int] = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        result.append(int(item))
    return tuple(result)


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _parse_timezone(value: str | None) -> str:
    tz_name = (value or "Asia/Shanghai").strip() or "Asia/Shanghai"
    try:
        ZoneInfo(tz_name)
    except Exception:
        return "UTC"
    return tz_name


@dataclass(frozen=True)
class Settings:
    bot_token: str
    database_path: Path
    rss_url: str
    tg_proxy: str | None
    rss_proxy: str | None
    timezone: str
    max_keywords_per_user: int
    max_blocks_per_user: int
    max_targets_per_user: int
    max_regex_length: int
    regex_timeout_seconds: float
    history_limit: int
    history_retention_days: int
    poll_interval_seconds: int
    http_timeout_seconds: int
    max_entries_per_feed: int
    mark_as_read_on_first_poll: bool
    rss_alert_failure_threshold: int
    rss_alert_cooldown_seconds: int
    disable_web_page_preview: bool
    summary_preview_length: int
    log_level: str
    allowed_user_ids: tuple[int, ...]
    admin_user_ids: tuple[int, ...]

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv()

        bot_token = os.getenv("BOT_TOKEN", "").strip()
        if not bot_token:
            raise RuntimeError("BOT_TOKEN 未配置，请先复制 .env.example 为 .env 并填写。")

        database_path = Path(os.getenv("DATABASE_PATH", "data/bot.db"))
        database_path.parent.mkdir(parents=True, exist_ok=True)

        shared_proxy = _clean_optional_str(os.getenv("PROXY_URL"))
        tg_proxy = _clean_optional_str(os.getenv("TG_PROXY")) or shared_proxy
        rss_proxy = _clean_optional_str(os.getenv("RSS_PROXY")) or shared_proxy

        allowed_user_ids = _parse_id_list(
            os.getenv("ALLOWED_USER_IDS", os.getenv("BOT_OWNER_IDS"))
        )
        admin_user_ids = _parse_id_list(os.getenv("ADMIN_USER_IDS")) or allowed_user_ids

        return cls(
            bot_token=bot_token,
            database_path=database_path,
            rss_url=os.getenv("RSS_URL", "https://rss.nodeseek.com/").strip(),
            tg_proxy=tg_proxy,
            rss_proxy=rss_proxy,
            timezone=_parse_timezone(os.getenv("TIMEZONE", "Asia/Shanghai")),
            max_keywords_per_user=int(
                os.getenv(
                    "MAX_KEYWORDS_PER_USER",
                    os.getenv("MAX_SUBSCRIPTIONS_PER_USER", "50"),
                )
            ),
            max_blocks_per_user=int(os.getenv("MAX_BLOCKS_PER_USER", "50")),
            max_targets_per_user=int(os.getenv("MAX_TARGETS_PER_USER", "10")),
            max_regex_length=int(os.getenv("MAX_REGEX_LENGTH", "200")),
            regex_timeout_seconds=float(os.getenv("REGEX_TIMEOUT_SECONDS", "0.05")),
            history_limit=int(os.getenv("HISTORY_LIMIT", "10")),
            history_retention_days=int(os.getenv("HISTORY_RETENTION_DAYS", "30")),
            poll_interval_seconds=max(3, int(os.getenv("POLL_INTERVAL_SECONDS", "10"))),
            http_timeout_seconds=int(os.getenv("HTTP_TIMEOUT_SECONDS", "20")),
            max_entries_per_feed=int(os.getenv("MAX_ENTRIES_PER_FEED", "30")),
            mark_as_read_on_first_poll=_parse_bool(os.getenv("MARK_AS_READ_ON_FIRST_POLL"), True),
            rss_alert_failure_threshold=max(1, int(os.getenv("RSS_ALERT_FAILURE_THRESHOLD", "10"))),
            rss_alert_cooldown_seconds=max(60, int(os.getenv("RSS_ALERT_COOLDOWN_SECONDS", "1800"))),
            disable_web_page_preview=_parse_bool(os.getenv("DISABLE_WEB_PAGE_PREVIEW"), False),
            summary_preview_length=max(0, int(os.getenv("SUMMARY_PREVIEW_LENGTH", "180"))),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            allowed_user_ids=allowed_user_ids,
            admin_user_ids=admin_user_ids,
        )
