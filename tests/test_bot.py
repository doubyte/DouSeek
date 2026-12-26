from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from app.bot import BOT_COMMANDS, BotHandlers, build_application
from app.config import Settings
from app.db import Database
from app.keyboard import (
    build_block_added_keyboard,
    build_blocks_keyboard,
    build_category_keyboard,
    build_keywords_keyboard,
    build_new_block_panel,
    build_new_rule_panel,
    build_rule_added_keyboard,
    build_targets_keyboard,
)


def _make_settings(tmp_path: Path, tg_proxy: str | None = None) -> Settings:
    return Settings(
        bot_token="123456:FAKE_TOKEN_FOR_TEST",
        database_path=tmp_path / "bot.db",
        rss_url="https://rss.nodeseek.com/",
        tg_proxy=tg_proxy,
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
        mark_as_read_on_first_poll=True,
        rss_alert_failure_threshold=10,
        rss_alert_cooldown_seconds=1800,
        disable_web_page_preview=True,
        summary_preview_length=180,
        log_level="INFO",
        allowed_user_ids=(),
        admin_user_ids=(),
    )


async def test_build_application_with_and_without_proxy(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.init()

    app_plain = build_application(_make_settings(tmp_path), db)
    assert app_plain is not None
    assert len(BOT_COMMANDS) >= 15

    app_proxy = build_application(_make_settings(tmp_path, tg_proxy="http://127.0.0.1:7890"), db)
    assert app_proxy is not None

    await db.close()


async def test_export_import_roundtrip_and_keyboards(tmp_path: Path):
    settings = _make_settings(tmp_path)
    db = Database(settings.database_path)
    await db.init()

    # User A sets up rules and exports
    await db.ensure_user_profile(1001, 1001, "a", "A", "A", "private")
    await db.set_user_categories(1001, ["trade", "info"])
    await db.set_user_quiet_hours(1001, "01:00-07:00")
    await db.set_user_display_option(1001, show_summary=False, show_author=True)
    await db.add_keyword(1001, "oracle", match_type="plain", match_scope="all")
    await db.add_keyword(
        1001, "dmit + eb", required_terms=["dmit", "eb"], match_type="combo", match_scope="title"
    )
    await db.add_keyword(1001, r"dmit.*36\.9", match_type="regex", match_scope="title", name="DMIT特价")
    await db.add_block_keyword(1001, r"求购|收", match_type="regex", match_scope="title", name="屏蔽求购")
    await db.add_author_rule(1001, "boss", "follow")

    exported = await db.export_user_config(1001)
    raw_json = json.dumps(exported, ensure_ascii=False)

    # User B imports User A's JSON
    await db.ensure_user_profile(2002, 2002, "b", "B", "B", "private")
    replies: list[str] = []

    class FakeMsg:
        async def reply_text(self, text: str, **kwargs):
            replies.append(text)

    fake_update = SimpleNamespace(effective_message=FakeMsg())
    handlers = BotHandlers(settings=settings, db=db)
    await handlers._apply_import_json(fake_update, 2002, raw_json)  # type: ignore[arg-type]

    assert any("新增监控规则：3 条" in r for r in replies)
    assert any("新增屏蔽规则：1 条" in r for r in replies)
    assert any("新增作者规则：1 条" in r for r in replies)

    b_settings = await db.get_user_settings_by_tg_user(2002)
    assert b_settings is not None
    assert b_settings.category_slugs == "trade,info"
    assert b_settings.quiet_hours == "01:00-07:00"
    assert b_settings.show_summary is False

    # Verify keyboards build cleanly and named rules preserved across export/import
    b_kws = await db.list_keywords_by_tg_user(2002)
    b_blks = await db.list_block_keywords_by_tg_user(2002)
    assert any(k.name == "DMIT特价" for k in b_kws)
    assert any(b.name == "屏蔽求购" for b in b_blks)
    b_tgts = await db.list_targets_by_tg_user(2002)
    assert build_category_keyboard({"trade"}) is not None
    assert build_keywords_keyboard(b_kws, page=1)[0] is not None
    assert build_blocks_keyboard(b_blks, page=1)[0] is not None
    assert build_targets_keyboard(b_tgts) is not None
    assert build_new_rule_panel("title") is not None
    assert build_new_block_panel("all") is not None
    assert build_rule_added_keyboard(1, "title") is not None
    assert build_block_added_keyboard(1, "all") is not None

    await db.close()


async def test_interactive_regex_wizard_and_post_add_actions(tmp_path: Path):
    settings = _make_settings(tmp_path)
    db = Database(settings.database_path)
    await db.init()

    handlers = BotHandlers(settings=settings, db=db)
    user_data: dict = {}
    context = SimpleNamespace(user_data=user_data)
    fake_user = SimpleNamespace(id=3003, username="u3", first_name="U3", full_name="U3")
    fake_chat = SimpleNamespace(id=3003, type="private", title=None)

    edited_texts: list[str] = []
    replies: list[tuple[str, object]] = []

    class FakeQuery:
        def __init__(self, data: str):
            self.data = data
            self.message = None

        async def answer(self, text: str | None = None, show_alert: bool = False):
            return None

        async def edit_message_reply_markup(self, reply_markup=None):
            return None

        async def edit_message_text(self, text: str, reply_markup=None):
            edited_texts.append(text)

    class FakeMessage:
        def __init__(self, text: str):
            self.text = text

        async def reply_text(self, text: str, reply_markup=None):
            replies.append((text, reply_markup))

    # 1. Select 'title' scope and 'regex' type via inline panel
    q_scope = FakeQuery("newrule:scope:title")
    await handlers.newrule_callback(
        SimpleNamespace(
            callback_query=q_scope,
            effective_user=fake_user,
            effective_chat=fake_chat,
            effective_message=None,
        ),  # type: ignore[arg-type]
        context,  # type: ignore[arg-type]
    )
    assert user_data["preferred_scope"] == "title"

    q_type = FakeQuery("newrule:type:regex:title")
    await handlers.newrule_callback(
        SimpleNamespace(
            callback_query=q_type,
            effective_user=fake_user,
            effective_chat=fake_chat,
            effective_message=None,
        ),  # type: ignore[arg-type]
        context,  # type: ignore[arg-type]
    )
    assert user_data["input_mode"] == {"kind": "rule", "match_type": "regex", "scope": "title"}

    # 2. Send invalid regex -> should keep input_mode so user can immediately fix & resend
    await handlers.handle_text_message(
        SimpleNamespace(
            effective_user=fake_user,
            effective_chat=fake_chat,
            effective_message=FakeMessage("[invalid"),
        ),  # type: ignore[arg-type]
        context,  # type: ignore[arg-type]
    )
    assert "input_mode" in user_data
    assert "语法错误" in replies[-1][0]

    # 3. Send named regex via 'name :: pattern' shortcut -> should succeed with name stored
    await handlers.handle_text_message(
        SimpleNamespace(
            effective_user=fake_user,
            effective_chat=fake_chat,
            effective_message=FakeMessage(r"DMIT特价 :: dmit.*(36\.9|eb)"),
        ),  # type: ignore[arg-type]
        context,  # type: ignore[arg-type]
    )
    assert "input_mode" not in user_data
    kws = await db.list_keywords_by_tg_user(3003)
    assert len(kws) == 1
    assert kws[0].match_type == "regex"
    assert kws[0].match_scope == "title"
    assert kws[0].name == "DMIT特价"
    assert replies[-1][1] is not None  # quick action buttons attached

    # 3b. Rename via post-add '🏷 改名称' callback + text reply
    await handlers.addedkw_callback(
        SimpleNamespace(
            callback_query=FakeQuery(f"addedkw:rename:{kws[0].id}"),
            effective_user=fake_user,
            effective_chat=fake_chat,
            effective_message=None,
        ),  # type: ignore[arg-type]
        context,  # type: ignore[arg-type]
    )
    assert user_data["input_mode"] == {"kind": "rename_kw", "rule_id": kws[0].id}
    await handlers.handle_text_message(
        SimpleNamespace(
            effective_user=fake_user,
            effective_chat=fake_chat,
            effective_message=FakeMessage("大妈LAX特价"),
        ),  # type: ignore[arg-type]
        context,  # type: ignore[arg-type]
    )
    kw_renamed = await db.get_keyword_by_id(3003, kws[0].id)
    assert kw_renamed is not None and kw_renamed.name == "大妈LAX特价"

    # 4. Toggle scope via post-add button, then undo via post-add button
    await handlers.addedkw_callback(
        SimpleNamespace(
            callback_query=FakeQuery(f"addedkw:scope:{kws[0].id}"),
            effective_user=fake_user,
            effective_chat=fake_chat,
            effective_message=None,
        ),  # type: ignore[arg-type]
        context,  # type: ignore[arg-type]
    )
    kw_after = await db.get_keyword_by_id(3003, kws[0].id)
    assert kw_after is not None and kw_after.match_scope == "all"

    await handlers.addedkw_callback(
        SimpleNamespace(
            callback_query=FakeQuery(f"addedkw:undo:{kws[0].id}"),
            effective_user=fake_user,
            effective_chat=fake_chat,
            effective_message=None,
        ),  # type: ignore[arg-type]
        context,  # type: ignore[arg-type]
    )
    assert await db.list_keywords_by_tg_user(3003) == []

    await db.close()
