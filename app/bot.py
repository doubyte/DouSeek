from __future__ import annotations

import io
import json
import logging
from dataclasses import dataclass

from telegram import Bot, BotCommand, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.categories import CATEGORY_ORDER, category_label, normalize_category_slug
from app.config import Settings
from app.db import Database, KeywordRecord, UserRecord
from app.keyboard import (
    build_block_added_keyboard,
    build_blocks_keyboard,
    build_category_keyboard,
    build_keywords_keyboard,
    build_main_menu,
    build_new_block_panel,
    build_new_rule_panel,
    build_rule_added_keyboard,
    build_targets_keyboard,
)
from app.matcher import evaluate_test_text, format_rule_display, validate_regex
from app.utils import (
    extract_scope_prefix,
    format_iso_datetime,
    normalize_quiet_hours,
    parse_interactive_rule_input,
    split_named_rule_input,
)

logger = logging.getLogger(__name__)

MAIN_MENU_TEXT = (
    "欢迎使用 DouSeek（NodeSeek 监控 Bot）。\n\n"
    "✨ 常用操作都在底部菜单里：\n"
    "• 点「➕ 新建规则」：选择仅标题/全文和规则类型（普通词 / 组合词 / 正则），直接填内容即可\n"
    "• 点「🚫 屏蔽规则」：添加普通屏蔽词或正则屏蔽词\n"
    "• 点「🧪 规则测试」：发一条模拟标题，立刻验证是否会推送\n"
    "• 点「🏷️ 版块设置」：多选要监控的版块\n\n"
    "发送 /help 查看全部命令。"
)

NEW_RULE_PANEL_TEXT = (
    "➕ 新建监控规则\n"
    "先选择匹配范围，再点击规则类型（之后直接发送内容即可，无需任何前缀）："
)

NEW_BLOCK_PANEL_TEXT = (
    "🚫 新增屏蔽规则\n"
    "先选择屏蔽范围，再点击规则类型（之后直接发送内容即可，无需任何前缀）："
)

TEST_RULE_PROMPT = (
    "请发送一条模拟帖子内容来测试你的规则（发送「取消」退出）：\n\n"
    "• 仅测试标题：直接发 出售 DMIT LAX Pro 36.9刀\n"
    "• 同时测试正文：用 || 分隔，如\n"
    "  出小鸡 || 机房是 DMIT LAX Pro 续费 36.9"
)

HELP_TEXT = """
📌 监控规则（推荐点底部「➕ 新建规则」按按钮操作）：
/keywords - 按钮管理规则（开关 / 仅标题切换 / 删除）
/addkw <关键词> - 快速添加普通关键词（逗号分隔可批量添加）
/combo <词1,词2> - 添加组合词（全部命中才推）
/regex <表达式> - 添加正则规则（可选命名：/regex 名称 :: 表达式）
/rename <ID> <名称|clear> - 给监控规则命名或清空名称
/on <ID> / /off <ID> / /delkw <ID> - 开关或删除规则

🚫 屏蔽与作者规则：
/blocks - 按钮管理或新增屏蔽规则（支持切换仅标题/全文）
/block <词1,词2> - 添加普通屏蔽词
/blockre <表达式> - 添加正则屏蔽（可选命名：/blockre 名称 :: 表达式）
/renameblock <ID> <名称|clear> - 给屏蔽规则命名或清空名称
/delblock <ID> - 删除屏蔽规则
/followauthor <作者> - 关注指定作者（发帖即推）
/blockauthor <作者> - 屏蔽指定作者
/authors / /delauthor <ID> - 查看或删除作者规则

🧪 调试与过滤：
/test <标题> [|| <正文>] - 模拟测试命中与屏蔽情况
/scope - 按钮多选监控版块（或 /scope all / /scope trade,info）

📣 推送目标与体验：
/targets - 管理推送目标（支持一键重新启用）
/addtarget [chat_id] - 添加当前聊天或绑定群/频道（自动恢复停用目标）
/deltarget <ID> - 删除推送目标
/quiet <HH:MM-HH:MM|off> - 设置免打扰静音时段，如 /quiet 01:00-07:00
/display [summary|author] - 切换卡片是否展示摘要/作者
/history [条数] - 查看最近推送记录
/status - 查看当前配置与状态
/pause / /resume - 暂停或恢复监控
/export - 导出全部规则为 JSON 文件
/import [JSON] - 导入规则（附带 JSON、回复消息或上传 .json 文件）
/chatid - 查看当前聊天 ID

版块 slug：
daily, tech, info, review, trade, carpool, promo, life, dev, photo-share, expose, inner, sandbox
""".strip()

BOT_COMMANDS: list[BotCommand] = [
    BotCommand("start", "打开主菜单"),
    BotCommand("help", "查看完整帮助"),
    BotCommand("keywords", "查看或新增关键词"),
    BotCommand("combo", "添加组合关键词"),
    BotCommand("regex", "添加正则监控规则"),
    BotCommand("rename", "给监控规则命名"),
    BotCommand("block", "添加屏蔽词"),
    BotCommand("blockre", "添加正则屏蔽规则"),
    BotCommand("renameblock", "给屏蔽规则命名"),
    BotCommand("blocks", "查看管理屏蔽词"),
    BotCommand("test", "测试文本命中情况"),
    BotCommand("scope", "选择监控版块"),
    BotCommand("authors", "查看作者关注/屏蔽"),
    BotCommand("targets", "查看管理推送目标"),
    BotCommand("addtarget", "添加当前聊天或绑定群/频道"),
    BotCommand("quiet", "设置免打扰静音时段"),
    BotCommand("display", "切换卡片摘要/作者显示"),
    BotCommand("history", "查看推送历史"),
    BotCommand("status", "查看当前配置"),
    BotCommand("pause", "暂停提醒"),
    BotCommand("resume", "恢复提醒"),
    BotCommand("export", "导出规则 JSON"),
    BotCommand("import", "导入规则 JSON"),
]


async def register_bot_commands(bot: Bot) -> None:
    try:
        await bot.set_my_commands(BOT_COMMANDS)
    except Exception:
        logger.warning("Failed to register Telegram bot commands", exc_info=True)


def _split_keywords(payload: str) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for part in payload.replace("，", ",").split(","):
        keyword = part.strip()
        normalized = keyword.lower()
        if not keyword or normalized in seen:
            continue
        seen.add(normalized)
        result.append(keyword)
    return result


def _split_combo_terms(payload: str) -> list[str]:
    normalized_payload = payload.replace("，", ",")
    if "," in normalized_payload:
        parts = normalized_payload.split(",")
    else:
        parts = normalized_payload.split(" + ")

    result: list[str] = []
    seen: set[str] = set()
    for part in parts:
        keyword = part.strip()
        normalized = keyword.lower()
        if not keyword or normalized in seen:
            continue
        seen.add(normalized)
        result.append(keyword)
    return result


def _rule_type_label(record: KeywordRecord) -> str:
    return {"plain": "普通", "combo": "组合", "regex": "正则"}.get(record.match_type, "普通")


def _chat_display_name(chat_title: str | None, chat_type: str | None, chat_id: int) -> str:
    if chat_title:
        return chat_title
    if chat_type == "private":
        return f"私聊 {chat_id}"
    return str(chat_id)


def _render_keywords_page_text(
    keywords: list[KeywordRecord],
    page: int,
    total_pages: int,
    page_size: int = 6,
) -> str:
    start = (page - 1) * page_size
    page_items = keywords[start : start + page_size]
    lines = [f"我的关键词（共 {len(keywords)} 条，第 {page}/{total_pages} 页）："]
    for idx, kw in enumerate(page_items, start=start + 1):
        status = "开启" if kw.enabled else "关闭"
        scope = "仅标题" if kw.match_scope == "title" else "全文"
        kind = _rule_type_label(kw)
        display = format_rule_display(kw)
        lines.append(
            f"{idx}. {display}（ID:{kw.id} | {kind} | {scope}）[{status}] 命中 {kw.hit_count} 次"
        )
    lines.append("\n点击下方按钮可直接开关、切换标题/全文范围或删除。")
    return "\n".join(lines)


def _render_blocks_page_text(
    blocks: list,
    page: int,
    total_pages: int,
    page_size: int = 6,
) -> str:
    start = (page - 1) * page_size
    page_items = blocks[start : start + page_size]
    lines = [f"我的屏蔽规则（共 {len(blocks)} 条，第 {page}/{total_pages} 页）："]
    for idx, blk in enumerate(page_items, start=start + 1):
        kind = "正则" if blk.match_type == "regex" else "普通"
        scope = "仅标题" if blk.match_scope == "title" else "全文"
        display = format_rule_display(blk)
        lines.append(
            f"{idx}. {display}（ID:{blk.id} | {kind} | {scope}）拦截 {blk.hit_count} 次"
        )
    return "\n".join(lines)


@dataclass(slots=True)
class BotHandlers:
    settings: Settings
    db: Database

    async def _ensure_chat_admin(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> bool:
        if not update.effective_chat or not update.effective_user or not update.effective_message:
            return False
        if update.effective_chat.type == "private":
            return True

        try:
            member = await context.bot.get_chat_member(
                chat_id=update.effective_chat.id,
                user_id=update.effective_user.id,
            )
        except Exception:
            await update.effective_message.reply_text("暂时无法校验你的管理员身份，请稍后再试。")
            return False

        if getattr(member, "status", "") in {"administrator", "creator", "owner"}:
            return True

        await update.effective_message.reply_text(
            "当前聊天是群组或频道，只有管理员才能把这里加入推送目标。"
        )
        return False

    async def _resolve_target_chat(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        requested_chat_id: int | None,
    ) -> tuple[int, str | None, str] | None:
        if not update.effective_message or not update.effective_chat:
            return None

        if requested_chat_id is None:
            if not await self._ensure_chat_admin(update, context):
                return None

            chat = update.effective_chat
            if chat.type == "private":
                chat_title = update.effective_user.full_name if update.effective_user else "私聊"
            else:
                chat_title = chat.title
            return chat.id, chat_title, chat.type

        if not update.effective_user:
            await update.effective_message.reply_text(
                "私聊绑定频道或群组时，需要由你的个人账号来操作。"
            )
            return None

        try:
            target_chat = await context.bot.get_chat(requested_chat_id)
        except Exception:
            await update.effective_message.reply_text(
                "无法访问这个目标 chat_id。\n"
                "请确认 chat_id 正确，并且 Bot 已经加入对应的群组或频道。"
            )
            return None

        try:
            requester_member = await context.bot.get_chat_member(
                chat_id=requested_chat_id,
                user_id=update.effective_user.id,
            )
        except Exception:
            await update.effective_message.reply_text(
                "暂时无法校验你在目标群组或频道里的管理员身份。"
            )
            return None

        if getattr(requester_member, "status", "") not in {"administrator", "creator", "owner"}:
            await update.effective_message.reply_text(
                "你不是这个群组或频道的管理员，不能把它加入推送目标。"
            )
            return None

        try:
            me = await context.bot.get_me()
            bot_member = await context.bot.get_chat_member(
                chat_id=requested_chat_id,
                user_id=me.id,
            )
        except Exception:
            await update.effective_message.reply_text(
                "Bot 还没有加入这个群组或频道，或当前权限不足。"
            )
            return None

        bot_status = getattr(bot_member, "status", "")
        if target_chat.type == "channel":
            if bot_status not in {"administrator", "creator", "owner"}:
                await update.effective_message.reply_text(
                    "频道场景下，请先把 Bot 加为频道管理员，然后再执行：\n"
                    f"/addtarget {requested_chat_id}"
                )
                return None
        elif bot_status not in {"administrator", "creator", "owner", "member"}:
            await update.effective_message.reply_text("Bot 还没有加入这个群组，或当前权限不足。")
            return None

        chat_title = getattr(target_chat, "title", None) or getattr(target_chat, "full_name", None)
        return requested_chat_id, chat_title, target_chat.type

    async def ensure_user(self, update: Update) -> UserRecord | None:
        if not update.effective_user or not update.effective_chat:
            return None
        if (
            self.settings.allowed_user_ids
            and update.effective_user.id not in self.settings.allowed_user_ids
        ):
            if update.effective_message:
                await update.effective_message.reply_text("这个 Bot 当前未开放给你使用。")
            elif update.callback_query:
                await update.callback_query.answer("无权使用此 Bot", show_alert=True)
            return None

        chat = update.effective_chat
        chat_title = update.effective_user.full_name if chat.type == "private" else chat.title
        return await self.db.ensure_user_profile(
            tg_user_id=update.effective_user.id,
            chat_id=chat.id,
            username=update.effective_user.username,
            first_name=update.effective_user.first_name,
            chat_title=chat_title,
            chat_type=chat.type,
        )

    # ── Basic Commands ───────────────────────────────────────────────

    @staticmethod
    def _clear_input_modes(context: ContextTypes.DEFAULT_TYPE) -> None:
        for key in (
            "input_mode",
            "awaiting_keyword",
            "awaiting_block",
            "awaiting_test",
            "awaiting_import",
        ):
            context.user_data.pop(key, None)

    @staticmethod
    def _scope_label(scope: str) -> str:
        return "仅匹配标题" if scope == "title" else "标题 + 全文"

    @staticmethod
    def _format_rule_added_text(record: KeywordRecord) -> str:
        kind = _rule_type_label(record)
        scope_text = "仅匹配标题" if record.match_scope == "title" else "标题 + 全文"
        raw_display = f"/{record.keyword}/" if record.match_type == "regex" else record.keyword
        if record.name:
            return (
                f"✅ 已添加{kind}规则：{record.name}\n"
                f"规则：{raw_display}\n"
                f"ID：{record.id} | 范围：{scope_text}"
            )
        return f"✅ 已添加{kind}规则：{raw_display}\nID：{record.id} | 范围：{scope_text}"

    @staticmethod
    def _format_block_added_text(record) -> str:
        kind = "正则屏蔽" if record.match_type == "regex" else "屏蔽词"
        scope_text = "仅匹配标题" if record.match_scope == "title" else "标题 + 全文"
        raw_display = f"/{record.keyword}/" if record.match_type == "regex" else record.keyword
        if record.name:
            return (
                f"✅ 已添加{kind}：{record.name}\n"
                f"规则：{raw_display}\n"
                f"ID：{record.id} | 范围：{scope_text}"
            )
        return f"✅ 已添加{kind}：{raw_display}\nID：{record.id} | 范围：{scope_text}"

    async def _send_new_rule_panel(self, message, context: ContextTypes.DEFAULT_TYPE) -> None:
        self._clear_input_modes(context)
        scope = context.user_data.get("preferred_scope", "all")
        await message.reply_text(
            NEW_RULE_PANEL_TEXT,
            reply_markup=build_new_rule_panel(scope),
        )

    async def _send_new_block_panel(self, message, context: ContextTypes.DEFAULT_TYPE) -> None:
        self._clear_input_modes(context)
        scope = context.user_data.get("preferred_scope", "all")
        await message.reply_text(
            NEW_BLOCK_PANEL_TEXT,
            reply_markup=build_new_block_panel(scope),
        )

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        self._clear_input_modes(context)
        await update.effective_message.reply_text(MAIN_MENU_TEXT, reply_markup=build_main_menu())

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        await update.effective_message.reply_text(HELP_TEXT, reply_markup=build_main_menu())

    async def chatid(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        await update.effective_message.reply_text(f"当前聊天 ID：{update.effective_chat.id}")

    # ── Keyword & Regex Commands ─────────────────────────────────────

    async def addkw(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload:
            await update.effective_message.reply_text(
                "请用：/addkw [title:]<关键词>\n例如：/addkw oracle 或 /addkw title:dmit"
            )
            return
        await self._add_keywords_from_text(update, update.effective_user.id, payload)

    async def keywords(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return

        payload = update.effective_message.text.partition(" ")[2].strip()
        if payload:
            first = payload.split()[0]
            if first.isdigit():
                await update.effective_message.reply_text(
                    "请用 /keywords 查看列表，或 /keywords 词1,词2 直接新增关键词。"
                )
                return
            await self._add_keywords_from_text(update, update.effective_user.id, payload)
            return

        await self._send_keywords_page(update.effective_message, update.effective_user.id, page=1)

    async def _send_keywords_page(self, message, tg_user_id: int, page: int = 1) -> None:
        keywords = await self.db.list_keywords_by_tg_user(tg_user_id)
        if not keywords:
            markup, _, _ = build_keywords_keyboard([], page=1)
            await message.reply_text(
                "你还没有监控规则，点击下方按钮即可快速新建：",
                reply_markup=markup,
            )
            return
        markup, actual_page, total_pages = build_keywords_keyboard(keywords, page=page)
        text = _render_keywords_page_text(keywords, actual_page, total_pages)
        await message.reply_text(text, reply_markup=markup)

    async def _add_plain_keywords(
        self,
        update: Update,
        tg_user_id: int,
        raw_text: str,
        scope: str,
    ) -> bool:
        if not update.effective_message:
            return False
        keywords = _split_keywords(raw_text)
        if not keywords:
            await update.effective_message.reply_text("没有识别到有效关键词，请重新输入（或发「取消」退出）。")
            return False

        current_count = await self.db.count_keywords_by_tg_user(tg_user_id)
        if current_count >= self.settings.max_keywords_per_user:
            await update.effective_message.reply_text(
                f"你已经达到关键词数量上限（{self.settings.max_keywords_per_user} 个）。"
            )
            return True

        added_records: list[KeywordRecord] = []
        duplicates: list[str] = []
        for keyword in keywords:
            if current_count >= self.settings.max_keywords_per_user:
                break
            success, record = await self.db.add_keyword(
                tg_user_id,
                keyword,
                match_type="plain",
                match_scope=scope,
            )
            if not success or record is None:
                duplicates.append(keyword)
                continue
            current_count += 1
            added_records.append(record)

        if len(added_records) == 1 and not duplicates:
            rec = added_records[0]
            await update.effective_message.reply_text(
                self._format_rule_added_text(rec),
                reply_markup=build_rule_added_keyboard(rec.id, rec.match_scope),
            )
            return True

        if added_records:
            scope_text = self._scope_label(scope)
            text = (
                f"✅ 已添加 {len(added_records)} 条关键词（范围：{scope_text}）：\n"
                + "\n".join(f"- {item.keyword}（ID:{item.id}）" for item in added_records)
            )
            if duplicates:
                text += "\n\n以下关键词已存在，已跳过：\n" + "\n".join(
                    f"- {item}" for item in duplicates
                )
            await update.effective_message.reply_text(text)
            return True

        await update.effective_message.reply_text("这些关键词都已经存在了，无需重复添加。")
        return True

    async def _add_regex_rule(
        self,
        update: Update,
        tg_user_id: int,
        pattern: str,
        scope: str,
        *,
        name: str = "",
    ) -> bool:
        if not update.effective_message:
            return False
        if not name:
            parsed_name, parsed_pattern = split_named_rule_input(pattern)
            name, pattern = parsed_name, parsed_pattern
        valid, err = validate_regex(pattern, max_length=self.settings.max_regex_length)
        if not valid:
            await update.effective_message.reply_text(
                f"{err or '正则表达式无效。'}\n请修改后重新发送（或发「取消」退出）。"
            )
            return False

        current_count = await self.db.count_keywords_by_tg_user(tg_user_id)
        if current_count >= self.settings.max_keywords_per_user:
            await update.effective_message.reply_text(
                f"你已经达到关键词数量上限（{self.settings.max_keywords_per_user} 个）。"
            )
            return True

        success, record = await self.db.add_keyword(
            tg_user_id,
            pattern,
            match_type="regex",
            match_scope=scope,
            name=name,
        )
        if not success or record is None:
            await update.effective_message.reply_text("这条正则规则已经存在了，无需重复添加。")
            return True

        await update.effective_message.reply_text(
            self._format_rule_added_text(record),
            reply_markup=build_rule_added_keyboard(
                record.id,
                record.match_scope,
                has_name=bool(record.name),
            ),
        )
        return True

    async def _add_combo_rule(
        self,
        update: Update,
        tg_user_id: int,
        stripped: str,
        scope: str,
    ) -> bool:
        if not update.effective_message:
            return False
        terms = _split_combo_terms(stripped)
        if len(terms) < 2:
            await update.effective_message.reply_text(
                "组合词至少需要 2 个词，用逗号或 + 分隔（如 dmit,corona），请重新输入或发「取消」退出。"
            )
            return False

        current_count = await self.db.count_keywords_by_tg_user(tg_user_id)
        if current_count >= self.settings.max_keywords_per_user:
            await update.effective_message.reply_text(
                f"你已经达到关键词数量上限（{self.settings.max_keywords_per_user} 个）。"
            )
            return True

        display = " + ".join(terms)
        success, record = await self.db.add_keyword(
            tg_user_id,
            display,
            required_terms=terms,
            match_type="combo",
            match_scope=scope,
        )
        if not success or record is None:
            await update.effective_message.reply_text("这条组合规则已经存在了，无需重复添加。")
            return True
        await update.effective_message.reply_text(
            self._format_rule_added_text(record) + "\n需要所有词同时命中才会提醒。",
            reply_markup=build_rule_added_keyboard(record.id, record.match_scope),
        )
        return True

    async def _add_keywords_from_text(
        self,
        update: Update,
        tg_user_id: int,
        payload: str,
    ) -> None:
        if not update.effective_message:
            return
        kind, scope, body = parse_interactive_rule_input(payload)
        if kind == "regex":
            await self._add_regex_rule(update, tg_user_id, body, scope)
            return
        if kind == "combo":
            await self._add_combo_rule(update, tg_user_id, body, scope)
            return
        await self._add_plain_keywords(update, tg_user_id, body, scope)

    async def combo(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload:
            scope = context.user_data.get("preferred_scope", "all")
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {
                "kind": "rule",
                "match_type": "combo",
                "scope": scope,
            }
            await update.effective_message.reply_text(
                f"🔗 请输入组合关键词（范围：{self._scope_label(scope)}）\n"
                "用逗号或 + 分隔，例如：dmit,corona\n（发送「取消」退出）"
            )
            return
        scope, stripped = extract_scope_prefix(payload)
        await self._add_combo_rule(update, update.effective_user.id, stripped, scope)

    async def regex_cmd(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload:
            scope = context.user_data.get("preferred_scope", "all")
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {
                "kind": "rule",
                "match_type": "regex",
                "scope": scope,
            }
            await update.effective_message.reply_text(
                f"🧩 请输入正则表达式（范围：{self._scope_label(scope)}，默认忽略大小写）\n"
                "直接发送表达式内容即可，例如：dmit.*(36\\.9|eb)\n"
                "可选顺手命名：北美家宽运营商 :: verizon|cox\n"
                "（发送「取消」退出）"
            )
            return
        scope, pattern = extract_scope_prefix(payload)
        await self._add_regex_rule(update, update.effective_user.id, pattern, scope)

    async def set_keyword_state(self, update: Update, enabled: bool) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload or not payload.isdigit():
            command = "/on 1" if enabled else "/off 1"
            await update.effective_message.reply_text(f"请用：{command}")
            return

        changed = await self.db.set_keyword_enabled(
            update.effective_user.id,
            int(payload),
            enabled,
        )
        if not changed:
            await update.effective_message.reply_text("没有找到这个关键词 ID。")
            return
        await update.effective_message.reply_text("已开启。" if enabled else "已关闭。")

    async def on(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.set_keyword_state(update, True)

    async def off(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.set_keyword_state(update, False)

    async def delkw(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload or not payload.isdigit():
            await update.effective_message.reply_text("请用：/delkw <关键词ID>\n例如：/delkw 1")
            return
        deleted = await self.db.delete_keyword(update.effective_user.id, int(payload))
        await update.effective_message.reply_text("已删除。" if deleted else "没有找到这个关键词 ID。")

    async def rename(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        id_part, _, name_part = payload.partition(" ")
        name_part = name_part.strip()
        if not id_part.isdigit() or not name_part:
            await update.effective_message.reply_text(
                "请用：/rename <规则ID> <名称>\n"
                "例如：/rename 1 北美家宽运营商\n"
                "清空名称：/rename 1 clear"
            )
            return
        new_name = "" if name_part.lower() in {"clear", "none", "-", "清空"} else name_part
        ok = await self.db.set_keyword_name(update.effective_user.id, int(id_part), new_name)
        if not ok:
            await update.effective_message.reply_text("没有找到这个监控规则 ID。")
            return
        if new_name:
            await update.effective_message.reply_text(f"✅ 已将规则 #{id_part} 命名为：{new_name[:40]}")
        else:
            await update.effective_message.reply_text(f"✅ 已清空规则 #{id_part} 的名称。")

    async def renameblock(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        id_part, _, name_part = payload.partition(" ")
        name_part = name_part.strip()
        if not id_part.isdigit() or not name_part:
            await update.effective_message.reply_text(
                "请用：/renameblock <屏蔽规则ID> <名称>\n"
                "例如：/renameblock 1 屏蔽求购\n"
                "清空名称：/renameblock 1 clear"
            )
            return
        new_name = "" if name_part.lower() in {"clear", "none", "-", "清空"} else name_part
        ok = await self.db.set_block_name(update.effective_user.id, int(id_part), new_name)
        if not ok:
            await update.effective_message.reply_text("没有找到这个屏蔽规则 ID。")
            return
        if new_name:
            await update.effective_message.reply_text(f"✅ 已将屏蔽规则 #{id_part} 命名为：{new_name[:40]}")
        else:
            await update.effective_message.reply_text(f"✅ 已清空屏蔽规则 #{id_part} 的名称。")

    async def kw_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not update.effective_user:
            return
        if await self.ensure_user(update) is None:
            return

        data = query.data or ""
        if data == "kw:noop":
            await query.answer()
            return
        if data == "kw:new":
            await query.answer()
            if query.message:
                await self._send_new_rule_panel(query.message, context)
            return

        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        tg_user_id = update.effective_user.id
        page = 1

        if action == "page" and len(parts) == 3 and parts[2].isdigit():
            page = int(parts[2])
            await query.answer()
        elif action == "toggle" and len(parts) == 4 and parts[2].isdigit():
            new_state = await self.db.toggle_keyword_enabled(tg_user_id, int(parts[2]))
            page = int(parts[3]) if parts[3].isdigit() else 1
            await query.answer("已开启" if new_state else "已暂停" if new_state is not None else "不存在")
        elif action == "scope" and len(parts) == 4 and parts[2].isdigit():
            new_scope = await self.db.toggle_keyword_scope(tg_user_id, int(parts[2]))
            page = int(parts[3]) if parts[3].isdigit() else 1
            await query.answer(
                "已切为：仅标题" if new_scope == "title" else "已切为：全文" if new_scope else "不存在"
            )
        elif action == "del" and len(parts) == 4 and parts[2].isdigit():
            deleted = await self.db.delete_keyword(tg_user_id, int(parts[2]))
            page = int(parts[3]) if parts[3].isdigit() else 1
            await query.answer("已删除" if deleted else "不存在")
        else:
            await query.answer()
            return

        keywords = await self.db.list_keywords_by_tg_user(tg_user_id)
        if not keywords:
            await query.edit_message_text("你的关键词列表已清空。")
            return
        markup, actual_page, total_pages = build_keywords_keyboard(keywords, page=page)
        text = _render_keywords_page_text(keywords, actual_page, total_pages)
        await query.edit_message_text(text, reply_markup=markup)

    async def newrule_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not update.effective_user:
            return
        if await self.ensure_user(update) is None:
            return

        parts = (query.data or "").split(":")
        action = parts[1] if len(parts) > 1 else ""

        if action == "cancel":
            self._clear_input_modes(context)
            await query.answer("已取消")
            await query.edit_message_text("已取消新建规则。")
            return

        if action == "scope" and len(parts) == 3 and parts[2] in {"title", "all"}:
            scope = parts[2]
            context.user_data["preferred_scope"] = scope
            await query.answer(f"已选：{self._scope_label(scope)}")
            try:
                await query.edit_message_reply_markup(reply_markup=build_new_rule_panel(scope))
            except BadRequest as exc:
                if "message is not modified" not in str(exc).lower():
                    raise
            return

        if action == "type" and len(parts) == 4:
            match_type, scope = parts[2], parts[3]
            if match_type not in {"plain", "combo", "regex"} or scope not in {"title", "all"}:
                await query.answer()
                return
            context.user_data["preferred_scope"] = scope
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {
                "kind": "rule",
                "match_type": match_type,
                "scope": scope,
            }
            scope_text = self._scope_label(scope)
            if match_type == "plain":
                prompt = (
                    f"🔤 请输入普通关键词（范围：{scope_text}）\n"
                    "多个关键词可用逗号分隔，例如：oracle,免费鸡,megabox\n"
                    "（直接发送内容即可，发「取消」退出）"
                )
            elif match_type == "combo":
                prompt = (
                    f"🔗 请输入组合关键词（范围：{scope_text}）\n"
                    "用逗号或 + 分隔，所有词同时命中才推，例如：dmit,corona\n"
                    "（直接发送内容即可，发「取消」退出）"
                )
            else:
                prompt = (
                    f"🧩 请输入正则表达式（范围：{scope_text}，默认忽略大小写）\n"
                    "直接发送表达式内容即可，无需任何前缀，例如：\n"
                    "• dmit.*(36\\.9|eb)\n"
                    "• 可选顺手命名：北美家宽运营商 :: verizon|cox\n"
                    "（不填名称也可添加后点「🏷 命名」按钮，发「取消」退出）"
                )
            await query.answer()
            await query.edit_message_text(prompt)
            return

        await query.answer()

    async def addedkw_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not update.effective_user:
            return
        if await self.ensure_user(update) is None:
            return

        parts = (query.data or "").split(":")
        action = parts[1] if len(parts) > 1 else ""
        tg_user_id = update.effective_user.id

        if action == "test":
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {"kind": "test"}
            await query.answer()
            if query.message:
                await query.message.reply_text(TEST_RULE_PROMPT)
            return

        if action == "rename" and len(parts) == 3 and parts[2].isdigit():
            kw_id = int(parts[2])
            record = await self.db.get_keyword_by_id(tg_user_id, kw_id)
            if record is None:
                await query.answer("该规则已不存在", show_alert=True)
                return
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {"kind": "rename_kw", "rule_id": kw_id}
            await query.answer()
            if query.message:
                await query.message.reply_text(
                    f"🏷 请发送规则 #{kw_id} 的名称（例如：北美家宽运营商）\n"
                    "发送「清空」可移除名称，发送「取消」退出。"
                )
            return

        if action == "scope" and len(parts) == 3 and parts[2].isdigit():
            kw_id = int(parts[2])
            new_scope = await self.db.toggle_keyword_scope(tg_user_id, kw_id)
            if new_scope is None:
                await query.answer("该规则已不存在", show_alert=True)
                return
            record = await self.db.get_keyword_by_id(tg_user_id, kw_id)
            await query.answer(f"已切为：{self._scope_label(new_scope)}")
            if record is not None:
                await query.edit_message_text(
                    self._format_rule_added_text(record),
                    reply_markup=build_rule_added_keyboard(
                        record.id,
                        record.match_scope,
                        has_name=bool(record.name),
                    ),
                )
            return

        if action == "undo" and len(parts) == 3 and parts[2].isdigit():
            deleted = await self.db.delete_keyword(tg_user_id, int(parts[2]))
            await query.answer("已撤销删除" if deleted else "规则已不存在")
            await query.edit_message_text("🗑 已撤销该监控规则。")
            return

        await query.answer()

    # ── Block Commands ───────────────────────────────────────────────

    async def _add_plain_blocks(
        self,
        update: Update,
        tg_user_id: int,
        raw_text: str,
        scope: str,
    ) -> bool:
        if not update.effective_message:
            return False
        keywords = _split_keywords(raw_text)
        if not keywords:
            await update.effective_message.reply_text("没有识别到有效屏蔽词，请重新输入（或发「取消」退出）。")
            return False

        current_count = await self.db.count_block_keywords_by_tg_user(tg_user_id)
        if current_count >= self.settings.max_blocks_per_user:
            await update.effective_message.reply_text(
                f"你已经达到屏蔽词数量上限（{self.settings.max_blocks_per_user} 个）。"
            )
            return True

        added_records = []
        duplicates: list[str] = []
        for keyword in keywords:
            if current_count >= self.settings.max_blocks_per_user:
                break
            success, record = await self.db.add_block_keyword(
                tg_user_id,
                keyword,
                match_type="plain",
                match_scope=scope,
            )
            if not success or record is None:
                duplicates.append(keyword)
                continue
            current_count += 1
            added_records.append(record)

        if len(added_records) == 1 and not duplicates:
            rec = added_records[0]
            await update.effective_message.reply_text(
                self._format_block_added_text(rec),
                reply_markup=build_block_added_keyboard(rec.id, rec.match_scope),
            )
            return True

        if added_records:
            scope_text = self._scope_label(scope)
            text = (
                f"✅ 已添加 {len(added_records)} 条屏蔽词（范围：{scope_text}）：\n"
                + "\n".join(f"- {item.keyword}（ID:{item.id}）" for item in added_records)
            )
            if duplicates:
                text += "\n\n以下屏蔽词已存在，已跳过：\n" + "\n".join(
                    f"- {item}" for item in duplicates
                )
            await update.effective_message.reply_text(text)
            return True

        await update.effective_message.reply_text("这些屏蔽词都已经存在了，无需重复添加。")
        return True

    async def _add_block_from_text(
        self,
        update: Update,
        tg_user_id: int,
        payload: str,
    ) -> None:
        if not update.effective_message:
            return
        kind, scope, body = parse_interactive_rule_input(payload)
        if kind == "regex":
            await self._add_block_regex(update, tg_user_id, body, scope)
            return
        await self._add_plain_blocks(update, tg_user_id, body, scope)

    async def _add_block_regex(
        self,
        update: Update,
        tg_user_id: int,
        pattern: str,
        scope: str,
        *,
        name: str = "",
    ) -> bool:
        if not update.effective_message:
            return False
        if not name:
            parsed_name, parsed_pattern = split_named_rule_input(pattern)
            name, pattern = parsed_name, parsed_pattern
        valid, err = validate_regex(pattern, max_length=self.settings.max_regex_length)
        if not valid:
            await update.effective_message.reply_text(
                f"{err or '正则表达式无效。'}\n请修改后重新发送（或发「取消」退出）。"
            )
            return False

        current_count = await self.db.count_block_keywords_by_tg_user(tg_user_id)
        if current_count >= self.settings.max_blocks_per_user:
            await update.effective_message.reply_text(
                f"你已经达到屏蔽词数量上限（{self.settings.max_blocks_per_user} 个）。"
            )
            return True

        success, record = await self.db.add_block_keyword(
            tg_user_id,
            pattern,
            match_type="regex",
            match_scope=scope,
            name=name,
        )
        if not success or record is None:
            await update.effective_message.reply_text("这条正则屏蔽规则已经存在了。")
            return True
        await update.effective_message.reply_text(
            self._format_block_added_text(record),
            reply_markup=build_block_added_keyboard(
                record.id,
                record.match_scope,
                has_name=bool(record.name),
            ),
        )
        return True

    async def block(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload:
            await self._send_new_block_panel(update.effective_message, context)
            return
        await self._add_block_from_text(update, update.effective_user.id, payload)

    async def blockre(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload:
            scope = context.user_data.get("preferred_scope", "all")
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {
                "kind": "block",
                "match_type": "regex",
                "scope": scope,
            }
            await update.effective_message.reply_text(
                f"🧩 请输入正则屏蔽表达式（范围：{self._scope_label(scope)}，默认忽略大小写）\n"
                "直接发送表达式内容即可，例如：求购|收一台|蹲一个\n（发「取消」退出）"
            )
            return
        scope, pattern = extract_scope_prefix(payload)
        await self._add_block_regex(update, update.effective_user.id, pattern, scope)

    async def blocks(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        await self._send_blocks_page(update.effective_message, update.effective_user.id, page=1)

    async def _send_blocks_page(self, message, tg_user_id: int, page: int = 1) -> None:
        blocks = await self.db.list_block_keywords_by_tg_user(tg_user_id)
        if not blocks:
            markup, _, _ = build_blocks_keyboard([], page=1)
            await message.reply_text(
                "你还没有屏蔽规则，点击下方按钮即可快速新增：",
                reply_markup=markup,
            )
            return
        markup, actual_page, total_pages = build_blocks_keyboard(blocks, page=page)
        text = _render_blocks_page_text(blocks, actual_page, total_pages)
        await message.reply_text(text, reply_markup=markup)

    async def delblock(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload or not payload.isdigit():
            await update.effective_message.reply_text("请用：/delblock <屏蔽词ID>")
            return
        deleted = await self.db.delete_block_keyword(update.effective_user.id, int(payload))
        await update.effective_message.reply_text("已删除。" if deleted else "没有找到这个屏蔽词 ID。")

    async def blk_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not update.effective_user:
            return
        if await self.ensure_user(update) is None:
            return

        data = query.data or ""
        if data == "blk:noop":
            await query.answer()
            return
        if data == "blk:new":
            await query.answer()
            if query.message:
                await self._send_new_block_panel(query.message, context)
            return

        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        tg_user_id = update.effective_user.id
        page = 1

        if action == "page" and len(parts) == 3 and parts[2].isdigit():
            page = int(parts[2])
            await query.answer()
        elif action == "scope" and len(parts) == 4 and parts[2].isdigit():
            new_scope = await self.db.toggle_block_scope(tg_user_id, int(parts[2]))
            page = int(parts[3]) if parts[3].isdigit() else 1
            await query.answer(
                "已切为：仅标题" if new_scope == "title" else "已切为：全文" if new_scope else "不存在"
            )
        elif action == "del" and len(parts) == 4 and parts[2].isdigit():
            deleted = await self.db.delete_block_keyword(tg_user_id, int(parts[2]))
            page = int(parts[3]) if parts[3].isdigit() else 1
            await query.answer("已删除" if deleted else "不存在")
        else:
            await query.answer()
            return

        blocks = await self.db.list_block_keywords_by_tg_user(tg_user_id)
        if not blocks:
            markup, _, _ = build_blocks_keyboard([], page=1)
            await query.edit_message_text("你的屏蔽规则已清空。", reply_markup=markup)
            return
        markup, actual_page, total_pages = build_blocks_keyboard(blocks, page=page)
        text = _render_blocks_page_text(blocks, actual_page, total_pages)
        await query.edit_message_text(text, reply_markup=markup)

    async def newblk_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not update.effective_user:
            return
        if await self.ensure_user(update) is None:
            return

        parts = (query.data or "").split(":")
        action = parts[1] if len(parts) > 1 else ""

        if action == "cancel":
            self._clear_input_modes(context)
            await query.answer("已取消")
            await query.edit_message_text("已取消新增屏蔽规则。")
            return

        if action == "scope" and len(parts) == 3 and parts[2] in {"title", "all"}:
            scope = parts[2]
            context.user_data["preferred_scope"] = scope
            await query.answer(f"已选：{self._scope_label(scope)}")
            try:
                await query.edit_message_reply_markup(reply_markup=build_new_block_panel(scope))
            except BadRequest as exc:
                if "message is not modified" not in str(exc).lower():
                    raise
            return

        if action == "type" and len(parts) == 4:
            match_type, scope = parts[2], parts[3]
            if match_type not in {"plain", "regex"} or scope not in {"title", "all"}:
                await query.answer()
                return
            context.user_data["preferred_scope"] = scope
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {
                "kind": "block",
                "match_type": match_type,
                "scope": scope,
            }
            scope_text = self._scope_label(scope)
            if match_type == "plain":
                prompt = (
                    f"🔤 请输入普通屏蔽词（范围：{scope_text}）\n"
                    "多个词用逗号分隔，例如：求购,收,出个寂寞\n"
                    "（直接发送内容即可，发「取消」退出）"
                )
            else:
                prompt = (
                    f"🧩 请输入正则屏蔽表达式（范围：{scope_text}，默认忽略大小写）\n"
                    "直接发送表达式内容即可，例如：求购|收一台|蹲一个\n"
                    "可选顺手命名：屏蔽求购 :: 求购|收一台|蹲一个\n"
                    "（不填名称也可添加后点「🏷 命名」按钮，发「取消」退出）"
                )
            await query.answer()
            await query.edit_message_text(prompt)
            return

        await query.answer()

    async def addedblk_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not update.effective_user:
            return
        if await self.ensure_user(update) is None:
            return

        parts = (query.data or "").split(":")
        action = parts[1] if len(parts) > 1 else ""
        tg_user_id = update.effective_user.id

        if action == "test":
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {"kind": "test"}
            await query.answer()
            if query.message:
                await query.message.reply_text(TEST_RULE_PROMPT)
            return

        if action == "rename" and len(parts) == 3 and parts[2].isdigit():
            blk_id = int(parts[2])
            record = await self.db.get_block_by_id(tg_user_id, blk_id)
            if record is None:
                await query.answer("该屏蔽规则已不存在", show_alert=True)
                return
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {"kind": "rename_blk", "rule_id": blk_id}
            await query.answer()
            if query.message:
                await query.message.reply_text(
                    f"🏷 请发送屏蔽规则 #{blk_id} 的名称（例如：屏蔽求购）\n"
                    "发送「清空」可移除名称，发送「取消」退出。"
                )
            return

        if action == "scope" and len(parts) == 3 and parts[2].isdigit():
            blk_id = int(parts[2])
            new_scope = await self.db.toggle_block_scope(tg_user_id, blk_id)
            if new_scope is None:
                await query.answer("该屏蔽规则已不存在", show_alert=True)
                return
            record = await self.db.get_block_by_id(tg_user_id, blk_id)
            await query.answer(f"已切为：{self._scope_label(new_scope)}")
            if record is not None:
                await query.edit_message_text(
                    self._format_block_added_text(record),
                    reply_markup=build_block_added_keyboard(
                        record.id,
                        record.match_scope,
                        has_name=bool(record.name),
                    ),
                )
            return

        if action == "undo" and len(parts) == 3 and parts[2].isdigit():
            deleted = await self.db.delete_block_keyword(tg_user_id, int(parts[2]))
            await query.answer("已撤销删除" if deleted else "规则已不存在")
            await query.edit_message_text("🗑 已撤销该屏蔽规则。")
            return

        await query.answer()

    # ── Author Rules ─────────────────────────────────────────────────

    async def followauthor(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        author = update.effective_message.text.partition(" ")[2].strip()
        if not author:
            await update.effective_message.reply_text("请用：/followauthor <作者用户名>")
            return
        created, rule = await self.db.add_author_rule(update.effective_user.id, author, "follow")
        if not created or rule is None:
            await update.effective_message.reply_text("该作者已在关注列表中。")
            return
        await update.effective_message.reply_text(
            f"已关注作者：{rule.author}（ID:{rule.id}），TA 在监控版块发新帖时会自动提醒。"
        )

    async def blockauthor(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        author = update.effective_message.text.partition(" ")[2].strip()
        if not author:
            await update.effective_message.reply_text("请用：/blockauthor <作者用户名>")
            return
        created, rule = await self.db.add_author_rule(update.effective_user.id, author, "block")
        if not created or rule is None:
            await update.effective_message.reply_text("该作者已在屏蔽列表中。")
            return
        await update.effective_message.reply_text(
            f"已屏蔽作者：{rule.author}（ID:{rule.id}），TA 的帖子将不再推送。"
        )

    async def authors(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        rules = await self.db.list_author_rules_by_tg_user(update.effective_user.id)
        if not rules:
            await update.effective_message.reply_text(
                "你还没有配置作者规则。\n"
                "关注作者：/followauthor <用户名>\n"
                "屏蔽作者：/blockauthor <用户名>"
            )
            return
        lines = ["作者规则："]
        for rule in rules:
            tag = "🌟 关注" if rule.rule_type == "follow" else "🚫 屏蔽"
            lines.append(f"• {tag} {rule.author}（ID:{rule.id}）命中 {rule.hit_count} 次")
        lines.append("\n删除请用：/delauthor <ID>")
        await update.effective_message.reply_text("\n".join(lines))

    async def delauthor(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload or not payload.isdigit():
            await update.effective_message.reply_text("请用：/delauthor <规则ID>")
            return
        deleted = await self.db.delete_author_rule(update.effective_user.id, int(payload))
        await update.effective_message.reply_text("已删除。" if deleted else "没有找到这个作者规则 ID。")

    # ── Rule Tester (/test) ──────────────────────────────────────────

    async def _run_rule_test(self, update: Update, tg_user_id: int, payload: str) -> None:
        if not update.effective_message:
            return
        if "||" in payload:
            title, _, body = payload.partition("||")
            title, body = title.strip(), body.strip()
        else:
            title, body = payload, ""

        keywords = await self.db.list_keywords_by_tg_user(tg_user_id)
        blocks = await self.db.list_block_keywords_by_tg_user(tg_user_id)
        result = evaluate_test_text(
            title=title,
            body=body,
            keyword_records=keywords,
            block_records=blocks,
            timeout_seconds=self.settings.regex_timeout_seconds,
        )

        verdict = "✅ 会推送" if result.would_push else "⛔ 不会推送"
        lines = [
            f"🧪 规则测试结果：{verdict}",
            f"结论：{result.reason}",
            f"测试标题：{title}",
        ]
        if body:
            lines.append(f"测试正文：{body}")
        if result.matched_keywords:
            kw_list = ", ".join(
                f"#{r.id} {format_rule_display(r)}" for r in result.matched_keywords
            )
            lines.append(f"命中监控规则：{kw_list}")
        if result.matched_blocks:
            blk_list = ", ".join(
                f"#{b.id} {format_rule_display(b)}" for b in result.matched_blocks
            )
            lines.append(f"命中屏蔽规则：{blk_list}")
        await update.effective_message.reply_text("\n".join(lines))

    async def test_rules(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload:
            self._clear_input_modes(context)
            context.user_data["awaiting_test"] = True
            await update.effective_message.reply_text(TEST_RULE_PROMPT)
            return
        await self._run_rule_test(update, update.effective_user.id, payload)

    # ── Scope / Categories ───────────────────────────────────────────

    async def scope(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload:
            await self._send_scope_selector(update.effective_message, update.effective_user.id)
            return

        if payload.lower() == "all":
            await self.db.set_user_categories(update.effective_user.id, [])
            await update.effective_message.reply_text("已设置为监控全部版块。")
            return

        slugs: list[str] = []
        invalid: list[str] = []
        for part in payload.replace("，", ",").split(","):
            slug = normalize_category_slug(part)
            if slug is None:
                if part.strip():
                    invalid.append(part.strip())
            elif slug not in slugs:
                slugs.append(slug)

        if invalid:
            await update.effective_message.reply_text(
                "以下版块无法识别：\n" + "\n".join(f"- {item}" for item in invalid)
            )
            return

        await self.db.set_user_categories(update.effective_user.id, slugs)
        names = "、".join(category_label(item) for item in slugs)
        await update.effective_message.reply_text(f"已设置监控版块：{names}")

    async def _send_scope_selector(self, message, tg_user_id: int) -> None:
        settings = await self.db.get_user_settings_by_tg_user(tg_user_id)
        selected = {
            slug.strip()
            for slug in (settings.category_slugs if settings else "").split(",")
            if slug.strip()
        }
        await message.reply_text(
            "请选择要监控的版块（支持多选，不选表示全部版块）：",
            reply_markup=build_category_keyboard(selected),
        )

    async def scope_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not update.effective_user:
            return
        if await self.ensure_user(update) is None:
            return

        data = query.data or ""
        settings = await self.db.get_user_settings_by_tg_user(update.effective_user.id)
        selected = {
            slug.strip()
            for slug in (settings.category_slugs if settings else "").split(",")
            if slug.strip()
        }

        if data == "scope:all":
            selected = set()
            await self.db.set_user_categories(update.effective_user.id, [])
            await query.answer("已切换为全部版块")
        elif data == "scope:done":
            if selected:
                names = "、".join(
                    category_label(item) for item in CATEGORY_ORDER if item in selected
                )
                text = f"已保存版块设置：{names}"
            else:
                text = "已保存版块设置：全部版块"
            await query.edit_message_text(text)
            await query.answer()
            return
        elif data.startswith("scope:toggle:"):
            slug = data.split(":")[-1]
            if slug in selected:
                selected.remove(slug)
            else:
                selected.add(slug)
            await self.db.set_user_categories(
                update.effective_user.id,
                [item for item in CATEGORY_ORDER if item in selected],
            )
            await query.answer(category_label(slug))
        else:
            await query.answer()
            return

        try:
            await query.edit_message_reply_markup(reply_markup=build_category_keyboard(selected))
        except BadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise

    # ── Targets ──────────────────────────────────────────────────────

    async def targets(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        targets = await self.db.list_targets_by_tg_user(update.effective_user.id)
        if not targets:
            await update.effective_message.reply_text(
                "你还没有推送目标，可以先在当前聊天发送 /addtarget"
            )
            return
        lines = ["当前推送目标："]
        for target in targets:
            state = "启用" if target.enabled else "已停用(推送失败自动禁用)"
            lines.append(
                f"{target.id}. {_chat_display_name(target.chat_title, target.chat_type, target.chat_id)} "
                f"({target.chat_id}) [{state}]"
            )
        await update.effective_message.reply_text(
            "\n".join(lines),
            reply_markup=build_targets_keyboard(targets),
        )

    async def tgt_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not update.effective_user:
            return
        if await self.ensure_user(update) is None:
            return

        parts = (query.data or "").split(":")
        action = parts[1] if len(parts) > 1 else ""
        tg_user_id = update.effective_user.id

        if action == "enable" and len(parts) == 3 and parts[2].isdigit():
            ok = await self.db.set_target_enabled_by_tg_user(tg_user_id, int(parts[2]), True)
            await query.answer("已重新启用" if ok else "目标不存在")
        elif action == "del" and len(parts) == 3 and parts[2].isdigit():
            ok = await self.db.delete_target(tg_user_id, int(parts[2]))
            await query.answer("已删除" if ok else "目标不存在")
        else:
            await query.answer()
            return

        targets = await self.db.list_targets_by_tg_user(tg_user_id)
        if not targets:
            await query.edit_message_text("推送目标已清空，可随时发送 /addtarget 重新添加。")
            return
        lines = ["当前推送目标："]
        for target in targets:
            state = "启用" if target.enabled else "已停用(推送失败自动禁用)"
            lines.append(
                f"{target.id}. {_chat_display_name(target.chat_title, target.chat_type, target.chat_id)} "
                f"({target.chat_id}) [{state}]"
            )
        await query.edit_message_text(
            "\n".join(lines),
            reply_markup=build_targets_keyboard(targets),
        )

    async def addtarget(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = await self.ensure_user(update)
        if user is None or not update.effective_message or not update.effective_chat:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        requested_chat_id: int | None = None
        if payload:
            if not payload.lstrip("-").isdigit():
                await update.effective_message.reply_text(
                    "请用：/addtarget 或 /addtarget <chat_id>"
                )
                return
            requested_chat_id = int(payload)

        target_chat = await self._resolve_target_chat(update, context, requested_chat_id)
        if target_chat is None:
            return
        target_chat_id, chat_title, chat_type = target_chat

        existing_targets = await self.db.list_targets_by_tg_user(user.tg_user_id)
        existing_match = next((t for t in existing_targets if t.chat_id == target_chat_id), None)
        if existing_match is None:
            if len(existing_targets) >= self.settings.max_targets_per_user:
                await update.effective_message.reply_text(
                    f"你已经达到推送目标上限（{self.settings.max_targets_per_user} 个）。"
                )
                return

        status = await self.db.add_target_by_tg_user(
            user.tg_user_id,
            target_chat_id,
            chat_title=chat_title,
            chat_type=chat_type,
        )
        display_name = _chat_display_name(chat_title, chat_type, target_chat_id)
        if status == "created":
            await update.effective_message.reply_text(f"已添加推送目标：{display_name}")
        elif status == "reenabled":
            await update.effective_message.reply_text(f"已重新启用推送目标：{display_name}")
        else:
            await update.effective_message.reply_text("这个目标已经在推送目标列表里了。")

    async def deltarget(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload or not payload.isdigit():
            await update.effective_message.reply_text("请用：/deltarget <目标ID>")
            return
        deleted = await self.db.delete_target(update.effective_user.id, int(payload))
        await update.effective_message.reply_text("已删除。" if deleted else "没有找到这个目标 ID。")

    # ── Quiet Hours & Display Options ────────────────────────────────

    async def quiet(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        payload = update.effective_message.text.partition(" ")[2].strip()
        if not payload:
            settings = await self.db.get_user_settings_by_tg_user(update.effective_user.id)
            cur = settings.quiet_hours if settings and settings.quiet_hours else "未开启"
            await update.effective_message.reply_text(
                f"当前免打扰时段：{cur}（时区：{self.settings.timezone}）\n"
                "免打扰时段内仍会推送消息，但以静音方式发送。\n"
                "设置：/quiet 01:00-07:00\n"
                "关闭：/quiet off"
            )
            return

        if payload.lower() in {"off", "none", "clear", "关闭"}:
            await self.db.set_user_quiet_hours(update.effective_user.id, "")
            await update.effective_message.reply_text("已关闭免打扰时段。")
            return

        normalized = normalize_quiet_hours(payload)
        if normalized is None:
            await update.effective_message.reply_text(
                "时间格式无效，请使用 24 小时制 HH:MM-HH:MM，例如：/quiet 01:00-07:00"
            )
            return

        await self.db.set_user_quiet_hours(update.effective_user.id, normalized)
        await update.effective_message.reply_text(
            f"已设置免打扰时段：{normalized}（时区：{self.settings.timezone}），该时段将静音推送。"
        )

    async def display(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        settings = await self.db.get_user_settings_by_tg_user(update.effective_user.id)
        if settings is None:
            return
        payload = update.effective_message.text.partition(" ")[2].strip().lower()
        if payload == "summary":
            new_val = not settings.show_summary
            await self.db.set_user_display_option(update.effective_user.id, show_summary=new_val)
            await update.effective_message.reply_text(
                f"推送卡片摘要预览已{'开启' if new_val else '关闭'}。"
            )
            return
        if payload == "author":
            new_val = not settings.show_author
            await self.db.set_user_display_option(update.effective_user.id, show_author=new_val)
            await update.effective_message.reply_text(
                f"推送卡片作者显示已{'开启' if new_val else '关闭'}。"
            )
            return

        await update.effective_message.reply_text(
            "当前卡片展示设置：\n"
            f"• 摘要预览：{'开启' if settings.show_summary else '关闭'}（/display summary 切换）\n"
            f"• 作者显示：{'开启' if settings.show_author else '关闭'}（/display author 切换）"
        )

    # ── Export / Import ──────────────────────────────────────────────

    async def export_rules(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        data = await self.db.export_user_config(update.effective_user.id)
        raw_bytes = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        bio = io.BytesIO(raw_bytes)
        bio.name = f"nodeseek_rules_{update.effective_user.id}.json"
        await update.effective_message.reply_document(
            document=bio,
            filename=bio.name,
            caption="已导出你的全部监控规则与偏好设置，可使用 /import 重新导入。",
        )

    async def import_rules(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return

        payload = update.effective_message.text.partition(" ")[2].strip()
        if payload:
            await self._apply_import_json(update, update.effective_user.id, payload)
            return

        replied = update.effective_message.reply_to_message
        if replied:
            if replied.document:
                tg_file = await replied.document.get_file()
                content = (await tg_file.download_as_bytearray()).decode("utf-8", errors="replace")
                await self._apply_import_json(update, update.effective_user.id, content)
                return
            if replied.text:
                await self._apply_import_json(update, update.effective_user.id, replied.text)
                return

        context.user_data["awaiting_import"] = True
        await update.effective_message.reply_text(
            "请直接发送导出的 `.json` 文件，或粘贴 JSON 内容，我会自动合并导入。"
        )

    async def handle_document(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        doc = update.effective_message.document
        if not doc:
            return
        if not context.user_data.get("awaiting_import") and not (
            doc.file_name and doc.file_name.lower().endswith(".json")
        ):
            return
        if doc.file_size and doc.file_size > 256 * 1024:
            await update.effective_message.reply_text("导入文件过大（上限 256 KB）。")
            return
        context.user_data["awaiting_import"] = False
        tg_file = await doc.get_file()
        content = (await tg_file.download_as_bytearray()).decode("utf-8", errors="replace")
        await self._apply_import_json(update, update.effective_user.id, content)

    async def _apply_import_json(self, update: Update, tg_user_id: int, raw_text: str) -> None:
        try:
            data = json.loads(raw_text)
        except Exception as exc:
            await update.effective_message.reply_text(f"JSON 解析失败：{exc}")
            return
        if not isinstance(data, dict):
            await update.effective_message.reply_text("导入内容必须是 JSON 对象。")
            return

        added_kw = 0
        skipped_kw = 0
        added_blk = 0
        added_author = 0

        # Categories
        if isinstance(data.get("categories"), list):
            slugs = [
                s
                for item in data["categories"]
                if isinstance(item, str) and (s := normalize_category_slug(item))
            ]
            await self.db.set_user_categories(tg_user_id, list(dict.fromkeys(slugs)))

        # Quiet hours & display
        if isinstance(data.get("quiet_hours"), str):
            qh = data["quiet_hours"].strip()
            if not qh:
                await self.db.set_user_quiet_hours(tg_user_id, "")
            elif (norm_qh := normalize_quiet_hours(qh)) is not None:
                await self.db.set_user_quiet_hours(tg_user_id, norm_qh)
        if isinstance(data.get("show_summary"), bool) or isinstance(data.get("show_author"), bool):
            await self.db.set_user_display_option(
                tg_user_id,
                show_summary=data.get("show_summary")
                if isinstance(data.get("show_summary"), bool)
                else None,
                show_author=data.get("show_author")
                if isinstance(data.get("show_author"), bool)
                else None,
            )

        # Keywords
        current_kw = await self.db.count_keywords_by_tg_user(tg_user_id)
        for item in data.get("keywords", []) or []:
            if not isinstance(item, dict) or current_kw >= self.settings.max_keywords_per_user:
                skipped_kw += 1
                continue
            kw_str = str(item.get("keyword", "")).strip()
            mtype = str(item.get("match_type", "plain"))
            mscope = str(item.get("match_scope", "all"))
            rule_name = str(item.get("name") or "").strip()
            req_terms = item.get("required_terms")
            if mtype == "regex":
                ok, _ = validate_regex(kw_str, max_length=self.settings.max_regex_length)
                if not ok:
                    skipped_kw += 1
                    continue
            created, rec = await self.db.add_keyword(
                tg_user_id,
                kw_str,
                required_terms=req_terms if isinstance(req_terms, list) else None,
                match_type=mtype if mtype in {"plain", "combo", "regex"} else "plain",
                match_scope=mscope,
                name=rule_name,
            )
            if created and rec:
                current_kw += 1
                added_kw += 1
                if item.get("enabled") is False:
                    await self.db.set_keyword_enabled(tg_user_id, rec.id, False)
            else:
                if rec and rule_name and rec.name != rule_name:
                    await self.db.set_keyword_name(tg_user_id, rec.id, rule_name)
                skipped_kw += 1

        # Block keywords
        current_blk = await self.db.count_block_keywords_by_tg_user(tg_user_id)
        for item in data.get("block_keywords", []) or []:
            if not isinstance(item, dict) or current_blk >= self.settings.max_blocks_per_user:
                continue
            kw_str = str(item.get("keyword", "")).strip()
            mtype = str(item.get("match_type", "plain"))
            mscope = str(item.get("match_scope", "all"))
            rule_name = str(item.get("name") or "").strip()
            if mtype == "regex":
                ok, _ = validate_regex(kw_str, max_length=self.settings.max_regex_length)
                if not ok:
                    continue
            created, rec = await self.db.add_block_keyword(
                tg_user_id,
                kw_str,
                match_type=mtype,
                match_scope=mscope,
                name=rule_name,
            )
            if created:
                current_blk += 1
                added_blk += 1
            elif rec and rule_name and rec.name != rule_name:
                await self.db.set_block_name(tg_user_id, rec.id, rule_name)

        # Author rules
        for item in data.get("author_rules", []) or []:
            if not isinstance(item, dict):
                continue
            author = str(item.get("author", "")).strip()
            rtype = str(item.get("rule_type", ""))
            created, _ = await self.db.add_author_rule(tg_user_id, author, rtype)
            if created:
                added_author += 1

        await update.effective_message.reply_text(
            "导入完成：\n"
            f"• 新增监控规则：{added_kw} 条（跳过 {skipped_kw} 条）\n"
            f"• 新增屏蔽规则：{added_blk} 条\n"
            f"• 新增作者规则：{added_author} 条\n"
            "版块与偏好设置已同步更新。"
        )

    # ── History, Status, Pause/Resume ────────────────────────────────

    async def history(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        limit = self.settings.history_limit
        payload = update.effective_message.text.partition(" ")[2].strip()
        if payload.isdigit():
            limit = max(1, min(int(payload), 30))
        records = await self.db.list_history_by_tg_user(update.effective_user.id, limit)
        if not records:
            await update.effective_message.reply_text("还没有命中历史。")
            return

        lines = ["最近推送历史："]
        for index, record in enumerate(records, start=1):
            keywords = record.matched_keywords or "未知"
            category = category_label(record.category_slug)
            title = record.title or "历史记录"
            link = record.link or "(原链接不可用)"
            delivered_display = format_iso_datetime(record.delivered_at, self.settings.timezone)
            lines.append(
                f"{index}. {title}\n"
                f"⚡️ {keywords} | 🏷️ {category}\n"
                f"🕒 {delivered_display}\n"
                f"🔗 {link}"
            )
        await update.effective_message.reply_text("\n\n".join(lines))

    async def status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return
        settings = await self.db.get_user_settings_by_tg_user(update.effective_user.id)
        keywords = await self.db.list_keywords_by_tg_user(update.effective_user.id)
        blocks = await self.db.list_block_keywords_by_tg_user(update.effective_user.id)
        authors = await self.db.list_author_rules_by_tg_user(update.effective_user.id)
        targets = await self.db.list_targets_by_tg_user(update.effective_user.id)

        active_kw = sum(1 for item in keywords if item.enabled)
        regex_kw = sum(1 for item in keywords if item.match_type == "regex")
        combo_kw = sum(1 for item in keywords if item.match_type == "combo")
        regex_blk = sum(1 for item in blocks if item.match_type == "regex")
        active_targets = sum(1 for t in targets if t.enabled)

        category_text = "全部版块"
        if settings and settings.category_slugs:
            selected = [
                slug for slug in CATEGORY_ORDER if slug in settings.category_slugs.split(",")
            ]
            category_text = (
                "、".join(category_label(slug) for slug in selected) if selected else "全部版块"
            )

        quiet_text = settings.quiet_hours if settings and settings.quiet_hours else "关闭"
        lines = [
            "当前配置：",
            f"• 监控状态：{'启用' if settings and settings.enabled else '暂停'}",
            f"• 监控规则：{len(keywords)} 条（启用 {active_kw} / 组合 {combo_kw} / 正则 {regex_kw}）",
            f"• 屏蔽规则：{len(blocks)} 条（正则 {regex_blk} 条）",
            f"• 作者规则：{len(authors)} 条",
            f"• 监控版块：{category_text}",
            f"• 推送目标：{active_targets}/{len(targets)} 个启用",
            f"• 免打扰时段：{quiet_text}（{self.settings.timezone}）",
            f"• 卡片展示：摘要={'开' if settings and settings.show_summary else '关'}，"
            f"作者={'开' if settings and settings.show_author else '关'}",
        ]
        await update.effective_message.reply_text("\n".join(lines))

    async def pause(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_user or not update.effective_message:
            return
        changed = await self.db.set_user_enabled(update.effective_user.id, False)
        await update.effective_message.reply_text("已暂停提醒。" if changed else "暂停失败。")

    async def resume(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_user or not update.effective_message:
            return
        changed = await self.db.set_user_enabled(update.effective_user.id, True)
        await update.effective_message.reply_text("已恢复提醒。" if changed else "恢复失败。")

    async def handle_text_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self.ensure_user(update) is None:
            return
        if not update.effective_message or not update.effective_user:
            return

        text = (update.effective_message.text or "").strip()
        if text.lower() in {"取消", "cancel"}:
            self._clear_input_modes(context)
            await update.effective_message.reply_text("已取消当前输入。", reply_markup=build_main_menu())
            return

        if text in {"➕ 新建规则", "新建关键词"}:
            await self._send_new_rule_panel(update.effective_message, context)
            return
        if text in {"📋 我的规则", "我的关键词"}:
            self._clear_input_modes(context)
            await self._send_keywords_page(update.effective_message, update.effective_user.id)
            return
        if text in {"🚫 屏蔽规则", "屏蔽词"}:
            self._clear_input_modes(context)
            await self._send_blocks_page(update.effective_message, update.effective_user.id)
            return
        if text in {"🏷️ 版块设置", "版块设置"}:
            self._clear_input_modes(context)
            await self._send_scope_selector(update.effective_message, update.effective_user.id)
            return
        if text in {"🧪 规则测试"}:
            self._clear_input_modes(context)
            context.user_data["input_mode"] = {"kind": "test"}
            await update.effective_message.reply_text(TEST_RULE_PROMPT)
            return
        if text in {"📜 推送历史", "推送历史"}:
            self._clear_input_modes(context)
            await self.history(update, context)
            return
        if text in {"⚙️ 当前状态"}:
            self._clear_input_modes(context)
            await self.status(update, context)
            return
        if text in {"❓ 帮助", "帮助"}:
            self._clear_input_modes(context)
            await self.help(update, context)
            return

        if context.user_data.get("awaiting_import"):
            self._clear_input_modes(context)
            await self._apply_import_json(update, update.effective_user.id, text)
            return

        mode = context.user_data.get("input_mode")
        if isinstance(mode, dict):
            kind = mode.get("kind")
            if kind == "rule":
                match_type = mode.get("match_type", "plain")
                scope = mode.get("scope", "all")
                if match_type == "regex":
                    done = await self._add_regex_rule(update, update.effective_user.id, text, scope)
                elif match_type == "combo":
                    done = await self._add_combo_rule(update, update.effective_user.id, text, scope)
                else:
                    done = await self._add_plain_keywords(update, update.effective_user.id, text, scope)
                if done:
                    self._clear_input_modes(context)
                return

            if kind == "block":
                match_type = mode.get("match_type", "plain")
                scope = mode.get("scope", "all")
                if match_type == "regex":
                    done = await self._add_block_regex(update, update.effective_user.id, text, scope)
                else:
                    done = await self._add_plain_blocks(update, update.effective_user.id, text, scope)
                if done:
                    self._clear_input_modes(context)
                return

            if kind == "rename_kw":
                rule_id = int(mode.get("rule_id", 0))
                self._clear_input_modes(context)
                new_name = "" if text.lower() in {"clear", "none", "-", "清空"} else text
                ok = await self.db.set_keyword_name(update.effective_user.id, rule_id, new_name)
                if not ok:
                    await update.effective_message.reply_text("该监控规则已不存在。")
                elif new_name:
                    await update.effective_message.reply_text(
                        f"✅ 已将监控规则 #{rule_id} 命名为：{new_name[:40]}"
                    )
                else:
                    await update.effective_message.reply_text(f"✅ 已清空监控规则 #{rule_id} 的名称。")
                return

            if kind == "rename_blk":
                rule_id = int(mode.get("rule_id", 0))
                self._clear_input_modes(context)
                new_name = "" if text.lower() in {"clear", "none", "-", "清空"} else text
                ok = await self.db.set_block_name(update.effective_user.id, rule_id, new_name)
                if not ok:
                    await update.effective_message.reply_text("该屏蔽规则已不存在。")
                elif new_name:
                    await update.effective_message.reply_text(
                        f"✅ 已将屏蔽规则 #{rule_id} 命名为：{new_name[:40]}"
                    )
                else:
                    await update.effective_message.reply_text(f"✅ 已清空屏蔽规则 #{rule_id} 的名称。")
                return

            if kind == "test":
                self._clear_input_modes(context)
                await self._run_rule_test(update, update.effective_user.id, text)
                return

        if context.user_data.get("awaiting_test"):
            self._clear_input_modes(context)
            await self._run_rule_test(update, update.effective_user.id, text)


def build_application(settings: Settings, db: Database) -> Application:
    handlers = BotHandlers(settings=settings, db=db)
    builder = Application.builder().token(settings.bot_token)
    if settings.tg_proxy:
        builder = builder.proxy(settings.tg_proxy).get_updates_proxy(settings.tg_proxy)
    application = builder.build()

    application.add_handler(CommandHandler("start", handlers.start))
    application.add_handler(CommandHandler("help", handlers.help))
    application.add_handler(CommandHandler("chatid", handlers.chatid))
    application.add_handler(CommandHandler("keywords", handlers.keywords))
    application.add_handler(CommandHandler("addkw", handlers.addkw))
    application.add_handler(CommandHandler("combo", handlers.combo))
    application.add_handler(CommandHandler("regex", handlers.regex_cmd))
    application.add_handler(CommandHandler("rename", handlers.rename))
    application.add_handler(CommandHandler("on", handlers.on))
    application.add_handler(CommandHandler("off", handlers.off))
    application.add_handler(CommandHandler("delkw", handlers.delkw))
    application.add_handler(CommandHandler("block", handlers.block))
    application.add_handler(CommandHandler("blockre", handlers.blockre))
    application.add_handler(CommandHandler("renameblock", handlers.renameblock))
    application.add_handler(CommandHandler("blocks", handlers.blocks))
    application.add_handler(CommandHandler("delblock", handlers.delblock))
    application.add_handler(CommandHandler("followauthor", handlers.followauthor))
    application.add_handler(CommandHandler("blockauthor", handlers.blockauthor))
    application.add_handler(CommandHandler("authors", handlers.authors))
    application.add_handler(CommandHandler("delauthor", handlers.delauthor))
    application.add_handler(CommandHandler("test", handlers.test_rules))
    application.add_handler(CommandHandler("scope", handlers.scope))
    application.add_handler(CommandHandler("targets", handlers.targets))
    application.add_handler(CommandHandler("addtarget", handlers.addtarget))
    application.add_handler(CommandHandler("deltarget", handlers.deltarget))
    application.add_handler(CommandHandler("quiet", handlers.quiet))
    application.add_handler(CommandHandler("display", handlers.display))
    application.add_handler(CommandHandler("export", handlers.export_rules))
    application.add_handler(CommandHandler("import", handlers.import_rules))
    application.add_handler(CommandHandler("history", handlers.history))
    application.add_handler(CommandHandler("status", handlers.status))
    application.add_handler(CommandHandler("pause", handlers.pause))
    application.add_handler(CommandHandler("resume", handlers.resume))
    application.add_handler(CommandHandler("list", handlers.status))

    application.add_handler(CallbackQueryHandler(handlers.scope_callback, pattern=r"^scope:"))
    application.add_handler(CallbackQueryHandler(handlers.kw_callback, pattern=r"^kw:"))
    application.add_handler(CallbackQueryHandler(handlers.newrule_callback, pattern=r"^newrule:"))
    application.add_handler(CallbackQueryHandler(handlers.addedkw_callback, pattern=r"^addedkw:"))
    application.add_handler(CallbackQueryHandler(handlers.blk_callback, pattern=r"^blk:"))
    application.add_handler(CallbackQueryHandler(handlers.newblk_callback, pattern=r"^newblk:"))
    application.add_handler(CallbackQueryHandler(handlers.addedblk_callback, pattern=r"^addedblk:"))
    application.add_handler(CallbackQueryHandler(handlers.tgt_callback, pattern=r"^tgt:"))
    application.add_handler(MessageHandler(filters.Document.ALL, handlers.handle_document))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.handle_text_message)
    )
    return application
