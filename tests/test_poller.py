from __future__ import annotations

from pathlib import Path

from telegram.error import Forbidden, RetryAfter

from app.config import Settings
from app.db import Database
from app.poller import FeedPoller
from app.rss import FeedEntry, FeedFetchResult


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = dict(
        bot_token="123:FAKE",
        database_path=tmp_path / "bot.db",
        rss_url="https://rss.nodeseek.com/",
        tg_proxy=None,
        rss_proxy=None,
        timezone="Asia/Shanghai",
        max_keywords_per_user=50,
        max_blocks_per_user=50,
        max_targets_per_user=10,
        max_regex_length=200,
        regex_timeout_seconds=0.05,
        history_limit=10,
        history_retention_days=30,
        poll_interval_seconds=10,
        http_timeout_seconds=10,
        max_entries_per_feed=30,
        mark_as_read_on_first_poll=False,
        rss_alert_failure_threshold=2,
        rss_alert_cooldown_seconds=1800,
        disable_web_page_preview=True,
        summary_preview_length=180,
        log_level="INFO",
        allowed_user_ids=(1001,),
        admin_user_ids=(9999,),
    )
    defaults.update(overrides)
    return Settings(**defaults)


class FakeFeedClient:
    def __init__(self, responses: list):
        self.responses = list(responses)
        self.closed = False

    async def fetch(self, url: str, *, use_cache: bool = True):
        nxt = self.responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    async def close(self):
        self.closed = True


class FakeBot:
    def __init__(self, side_effects: list | None = None):
        self.sent: list[dict] = []
        self.side_effects = list(side_effects or [])

    async def send_message(self, **kwargs):
        if self.side_effects:
            effect = self.side_effects.pop(0)
            if isinstance(effect, Exception):
                raise effect
        self.sent.append(kwargs)


async def test_poller_regex_block_author_and_retry(tmp_path: Path):
    settings = _make_settings(tmp_path)
    db = Database(settings.database_path)
    await db.init()

    await db.ensure_user_profile(1001, 1001, "u1", "User1", "User1", "private")
    await db.add_keyword(1001, r"dmit.*(eb|pro)", match_type="regex", match_scope="title")
    await db.add_block_keyword(1001, r"求购|收一台", match_type="regex", match_scope="title")
    await db.add_author_rule(1001, "vip_poster", "follow")
    await db.add_author_rule(1001, "spammer", "block")

    entries = [
        FeedEntry(
            item_key="e1",
            title="出售 DMIT LAX Pro",
            link="https://www.nodeseek.com/post-1-1",
            author="normal",
            summary_full="明盘出",
            summary_preview="明盘出",
            published_at="2026-12-26 10:00:00",
            source_text="出售 DMIT LAX Pro 明盘出",
            category_slug="trade",
            category_name="交易",
        ),
        FeedEntry(
            item_key="e2",
            title="求购 DMIT LAX Pro",
            link="https://www.nodeseek.com/post-2-1",
            author="normal",
            summary_full="收一台",
            summary_preview="收一台",
            published_at="2026-12-26 10:01:00",
            source_text="求购 DMIT LAX Pro 收一台",
            category_slug="trade",
            category_name="交易",
        ),
        FeedEntry(
            item_key="e3",
            title="大佬福利抽奖",
            link="https://www.nodeseek.com/post-3-1",
            author="vip_poster",
            summary_full="抽奖帖",
            summary_preview="抽奖帖",
            published_at="2026-12-26 10:02:00",
            source_text="大佬福利抽奖 抽奖帖",
            category_slug="daily",
            category_name="日常",
        ),
        FeedEntry(
            item_key="e4",
            title="出售 DMIT EB",
            link="https://www.nodeseek.com/post-4-1",
            author="spammer",
            summary_full="垃圾广告",
            summary_preview="垃圾广告",
            published_at="2026-12-26 10:03:00",
            source_text="出售 DMIT EB 垃圾广告",
            category_slug="trade",
            category_name="交易",
        ),
    ]

    # First send hits RetryAfter(0), then succeeds!
    bot = FakeBot(side_effects=[RetryAfter(0)])
    client = FakeFeedClient([FeedFetchResult(feed_title="NS", entries=entries)])
    poller = FeedPoller(settings, db, feed_client=client)  # type: ignore[arg-type]

    await poller.run_once(bot)  # type: ignore[arg-type]
    # e1 matched regex, e2 blocked by blockre, e3 matched followed author, e4 blocked by author
    assert len(bot.sent) == 2
    texts = [m["text"] for m in bot.sent]
    assert any(
        '<a href="https://www.nodeseek.com/post-1-1">出售 DMIT LAX Pro</a>' in t
        and "⚡️⚡️⚡️ 关键词：DMIT LAX Pro" in t
        and "dmit.*(eb|pro)" not in t
        for t in texts
    )
    assert any("大佬福利抽奖" in t and "作者:vip_poster" in t for t in texts)

    await poller.stop()
    await db.close()


async def test_poller_rss_failure_alert_and_recovery_and_forbidden_target(tmp_path: Path):
    settings = _make_settings(tmp_path, rss_alert_failure_threshold=2)
    db = Database(settings.database_path)
    await db.init()

    await db.ensure_user_profile(1001, 1001, "u1", "User1", "User1", "private")
    await db.add_keyword(1001, "dmit", match_type="plain")

    entry = FeedEntry(
        item_key="e99",
        title="DMIT 补货",
        link="https://www.nodeseek.com/post-99-1",
        author="a",
        summary_full="补货",
        summary_preview="补货",
        published_at="2026-12-26 10:00:00",
        source_text="DMIT 补货",
        category_slug="info",
        category_name="情报",
    )

    client = FakeFeedClient(
        [
            RuntimeError("timeout 1"),
            RuntimeError("timeout 2"),
            FeedFetchResult(feed_title="NS", entries=[entry]),
        ]
    )
    # 1st send = admin alert, 2nd send = admin recovery, 3rd send = Forbidden to user target
    bot = FakeBot(side_effects=[None, None, Forbidden("bot was blocked by the user")])
    poller = FeedPoller(settings, db, feed_client=client)  # type: ignore[arg-type]

    await poller.run_once(bot)  # type: ignore[arg-type]
    assert len(bot.sent) == 0  # below threshold 2

    await poller.run_once(bot)  # type: ignore[arg-type]
    assert len(bot.sent) == 1
    assert bot.sent[0]["chat_id"] == 9999
    assert "告警" in bot.sent[0]["text"]

    await poller.run_once(bot)  # type: ignore[arg-type]
    assert len(bot.sent) == 2
    assert "已恢复正常" in bot.sent[1]["text"]

    # Target should now be auto-disabled
    targets = await db.list_targets_by_tg_user(1001)
    assert targets[0].enabled is False

    await poller.stop()
    await db.close()
