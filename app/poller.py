from __future__ import annotations

import asyncio
import logging
import time
from typing import Literal

from telegram import Bot, LinkPreviewOptions
from telegram.error import Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut

from app.config import Settings
from app.db import Database, PollingUserRecord
from app.formatter import MessageFormatter
from app.matcher import (
    format_primary_match_label,
    format_rule_display,
    match_block_rules,
    match_keyword_rules,
)
from app.rss import FeedClient, FeedEntry
from app.utils import is_in_quiet_hours

logger = logging.getLogger(__name__)

SendResult = Literal["sent", "forbidden", "failed"]
CLEANUP_INTERVAL_SECONDS = 6 * 3600


class FeedPoller:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        *,
        feed_client: FeedClient | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.feed_client = feed_client or FeedClient(
            timeout_seconds=settings.http_timeout_seconds,
            max_entries_per_feed=settings.max_entries_per_feed,
            proxy_url=settings.rss_proxy,
            summary_preview_length=settings.summary_preview_length,
            tz_name=settings.timezone,
        )
        self.formatter = MessageFormatter(
            regex_timeout_seconds=settings.regex_timeout_seconds,
        )
        self._stopped = asyncio.Event()
        self._consecutive_failures = 0
        self._alert_active = False
        self._last_alert_monotonic = 0.0
        self._last_cleanup_monotonic = 0.0

    async def run_forever(self, bot: Bot) -> None:
        logger.info(
            "Feed poller started (interval=%ss, proxy=%s)",
            self.settings.poll_interval_seconds,
            "configured" if self.settings.rss_proxy else "none",
        )
        while not self._stopped.is_set():
            try:
                await self.run_once(bot)
                await self._maybe_cleanup_history()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unexpected error while polling feeds")

            try:
                await asyncio.wait_for(
                    self._stopped.wait(),
                    timeout=self.settings.poll_interval_seconds,
                )
            except asyncio.TimeoutError:
                continue

    async def stop(self) -> None:
        self._stopped.set()
        await self.feed_client.close()

    async def _maybe_cleanup_history(self) -> None:
        if self.settings.history_retention_days <= 0:
            return
        now = time.monotonic()
        if now - self._last_cleanup_monotonic < CLEANUP_INTERVAL_SECONDS:
            return
        self._last_cleanup_monotonic = now
        try:
            deleted = await self.db.cleanup_delivery_history(
                self.settings.history_retention_days
            )
            if deleted > 0:
                logger.info(
                    "Cleaned up %s delivery_history rows older than %s days",
                    deleted,
                    self.settings.history_retention_days,
                )
        except Exception:
            logger.exception("Failed to cleanup delivery_history")

    async def _notify_admins(self, bot: Bot, text: str) -> None:
        for admin_id in self.settings.admin_user_ids:
            try:
                await bot.send_message(chat_id=admin_id, text=text)
            except Exception:
                logger.warning("Failed to send admin alert to %s", admin_id)

    async def _handle_rss_failure(self, bot: Bot, error: Exception) -> None:
        self._consecutive_failures += 1
        logger.warning(
            "Failed to fetch NodeSeek RSS (consecutive=%s): %s",
            self._consecutive_failures,
            error,
        )
        if self._consecutive_failures < self.settings.rss_alert_failure_threshold:
            return
        now = time.monotonic()
        if (
            self._alert_active
            and (now - self._last_alert_monotonic) < self.settings.rss_alert_cooldown_seconds
        ):
            return
        self._alert_active = True
        self._last_alert_monotonic = now
        await self._notify_admins(
            bot,
            "⚠️ NodeSeek RSS 拉取告警\n"
            f"已连续失败 {self._consecutive_failures} 次。\n"
            f"最近错误：{type(error).__name__}: {error}",
        )

    async def _handle_rss_recovery(self, bot: Bot) -> None:
        prev_failures = self._consecutive_failures
        self._consecutive_failures = 0
        if self._alert_active:
            self._alert_active = False
            await self._notify_admins(
                bot,
                f"✅ NodeSeek RSS 已恢复正常（此前连续失败 {prev_failures} 次）。",
            )

    async def _send_with_retry(
        self,
        bot: Bot,
        *,
        chat_id: int,
        text: str,
        link: str,
        disable_notification: bool,
        max_attempts: int = 3,
    ) -> SendResult:
        for attempt in range(1, max_attempts + 1):
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    parse_mode="HTML",
                    disable_notification=disable_notification,
                    link_preview_options=LinkPreviewOptions(
                        is_disabled=self.settings.disable_web_page_preview,
                        url=link or None,
                    ),
                )
                return "sent"
            except Forbidden:
                return "forbidden"
            except RetryAfter as err:
                wait_seconds = min(float(err.retry_after) + 0.5, 60.0)
                logger.warning(
                    "Telegram RetryAfter for chat %s: sleeping %.1fs (attempt %s/%s)",
                    chat_id,
                    wait_seconds,
                    attempt,
                    max_attempts,
                )
                if attempt < max_attempts:
                    await asyncio.sleep(wait_seconds)
            except (TimedOut, NetworkError) as err:
                logger.warning(
                    "Transient Telegram error for chat %s (attempt %s/%s): %s",
                    chat_id,
                    attempt,
                    max_attempts,
                    err,
                )
                if attempt < max_attempts:
                    await asyncio.sleep(float(2 ** (attempt - 1)))
            except TelegramError:
                logger.exception("Telegram error sending message to chat %s", chat_id)
                return "failed"
            except Exception:
                logger.exception("Unexpected error sending message to chat %s", chat_id)
                return "failed"
        return "failed"

    async def run_once(self, bot: Bot) -> None:
        users = await self.db.get_polling_users()
        if not users:
            return

        # If any user is not yet initialized, bypass 304 cache so they can be marked read cleanly
        needs_full_entries = any(not u.settings.initialized for u in users)

        try:
            result = await self.feed_client.fetch(
                self.settings.rss_url,
                use_cache=not needs_full_entries,
            )
        except Exception as err:
            await self._handle_rss_failure(bot, err)
            return

        await self._handle_rss_recovery(bot)

        if result.not_modified or not result.entries:
            return

        entries = list(reversed(result.entries))
        semaphore = asyncio.Semaphore(8)

        async def handle_with_limit(user_record: PollingUserRecord) -> None:
            async with semaphore:
                await self._handle_user(bot, user_record, entries)

        await asyncio.gather(*(handle_with_limit(user_record) for user_record in users))

    async def _handle_user(
        self,
        bot: Bot,
        user_record: PollingUserRecord,
        entries: list[FeedEntry],
    ) -> None:
        enabled_keywords = [item for item in user_record.keywords if item.enabled]
        follow_authors = {
            rule.normalized_author: rule
            for rule in user_record.author_rules
            if rule.rule_type == "follow"
        }
        block_authors = {
            rule.normalized_author: rule
            for rule in user_record.author_rules
            if rule.rule_type == "block"
        }

        if not enabled_keywords and not follow_authors:
            return

        if not user_record.settings.initialized and self.settings.mark_as_read_on_first_poll:
            await self.db.mark_many_read(user_record.user.id, entries)
            await self.db.set_user_initialized(user_record.user.id)
            logger.info("User %s initialized without backfill", user_record.user.tg_user_id)
            return

        category_filter = {
            slug.strip()
            for slug in user_record.settings.category_slugs.split(",")
            if slug.strip()
        }

        # Batch check already delivered items in a single SQL query
        delivered_keys = await self.db.get_delivered_keys(
            user_record.user.id,
            [entry.item_key for entry in entries],
        )

        quiet = is_in_quiet_hours(
            user_record.settings.quiet_hours,
            tz_name=self.settings.timezone,
        )
        disabled_target_ids: set[int] = set()

        for entry in entries:
            if category_filter and entry.category_slug not in category_filter:
                continue
            if entry.item_key in delivered_keys:
                continue

            entry_author_norm = entry.author.strip().lower()

            # 1. Blocked author check
            if entry_author_norm and entry_author_norm in block_authors:
                author_rule = block_authors[entry_author_norm]
                await self.db.mark_delivered(
                    user_record.user.id,
                    entry.item_key,
                    title=entry.title,
                    link=entry.link,
                    category_slug=entry.category_slug,
                    matched_keywords=[f"屏蔽作者:{author_rule.author}"],
                    delivery_status="blocked",
                )
                await self.db.bump_author_rule_hits(user_record.user.id, [author_rule.id])
                delivered_keys.add(entry.item_key)
                continue

            # 2. Block keyword / block regex check
            matched_blocks = match_block_rules(
                title=entry.title,
                full_text=entry.source_text,
                block_records=user_record.block_keywords,
                timeout_seconds=self.settings.regex_timeout_seconds,
            )
            if matched_blocks:
                await self.db.mark_delivered(
                    user_record.user.id,
                    entry.item_key,
                    title=entry.title,
                    link=entry.link,
                    category_slug=entry.category_slug,
                    matched_keywords=[format_rule_display(b) for b in matched_blocks],
                    delivery_status="blocked",
                )
                await self.db.bump_block_keyword_hits(
                    user_record.user.id,
                    [b.id for b in matched_blocks],
                )
                delivered_keys.add(entry.item_key)
                continue

            # 3. Positive keyword / combo / regex match + followed author match
            matched_rules = match_keyword_rules(
                title=entry.title,
                full_text=entry.source_text,
                keyword_records=enabled_keywords,
                timeout_seconds=self.settings.regex_timeout_seconds,
            )
            followed_rule = (
                follow_authors.get(entry_author_norm) if entry_author_norm else None
            )

            if not matched_rules and followed_rule is None:
                continue

            extra_labels = [f"作者:{followed_rule.author}"] if followed_rule else []
            primary_label = format_primary_match_label(
                title=entry.title,
                full_text=entry.source_text,
                matched_rules=matched_rules,
                extra_labels=extra_labels,
                timeout_seconds=self.settings.regex_timeout_seconds,
            )
            matched_labels = [primary_label] if primary_label else []

            message = self.formatter.render(
                title=entry.title,
                link=entry.link,
                matched_rules=matched_rules,
                matched_labels=matched_labels,
                full_text=entry.source_text,
                category_name=entry.category_name,
                author=entry.author,
                published_at=entry.published_at,
                summary_preview=entry.summary_preview,
                extra_labels=extra_labels,
                show_author=user_record.settings.show_author,
                show_summary=user_record.settings.show_summary,
            )

            delivered = False
            for target in user_record.targets:
                if target.id in disabled_target_ids:
                    continue
                status = await self._send_with_retry(
                    bot,
                    chat_id=target.chat_id,
                    text=message,
                    link=entry.link,
                    disable_notification=quiet,
                )
                if status == "sent":
                    delivered = True
                elif status == "forbidden":
                    disabled_target_ids.add(target.id)
                    await self.db.set_target_enabled(user_record.user.id, target.id, False)
                    logger.warning(
                        "Disabled target %s (%s) for user %s due to Forbidden",
                        target.id,
                        target.chat_id,
                        user_record.user.tg_user_id,
                    )

            if delivered:
                await self.db.mark_delivered(
                    user_record.user.id,
                    entry.item_key,
                    title=entry.title,
                    link=entry.link,
                    category_slug=entry.category_slug,
                    matched_keywords=matched_labels,
                    delivery_status="sent",
                )
                delivered_keys.add(entry.item_key)
                if matched_rules:
                    await self.db.bump_keyword_hits(
                        user_record.user.id,
                        [rule.id for rule in matched_rules],
                    )
                if followed_rule is not None:
                    await self.db.bump_author_rule_hits(
                        user_record.user.id,
                        [followed_rule.id],
                    )

        if not user_record.settings.initialized:
            await self.db.set_user_initialized(user_record.user.id)
