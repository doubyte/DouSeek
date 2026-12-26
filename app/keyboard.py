from __future__ import annotations

import math
from typing import Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from app.categories import CATEGORY_ORDER, category_label
from app.db import BlockKeywordRecord, KeywordRecord, TargetRecord


def _short(text: str, limit: int = 16) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("➕ 新建规则"), KeyboardButton("📋 我的规则")],
            [KeyboardButton("🚫 屏蔽规则"), KeyboardButton("🏷️ 版块设置")],
            [KeyboardButton("🧪 规则测试"), KeyboardButton("📜 推送历史")],
            [KeyboardButton("⚙️ 当前状态"), KeyboardButton("❓ 帮助")],
        ],
        resize_keyboard=True,
    )


def build_new_rule_panel(scope: str = "all") -> InlineKeyboardMarkup:
    title_mark = "✅" if scope == "title" else "⬜️"
    all_mark = "✅" if scope != "title" else "⬜️"
    resolved_scope = "title" if scope == "title" else "all"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{title_mark} 仅匹配标题", callback_data="newrule:scope:title"),
                InlineKeyboardButton(f"{all_mark} 标题 + 全文", callback_data="newrule:scope:all"),
            ],
            [
                InlineKeyboardButton(
                    "🔤 普通关键词",
                    callback_data=f"newrule:type:plain:{resolved_scope}",
                ),
                InlineKeyboardButton(
                    "🔗 组合关键词",
                    callback_data=f"newrule:type:combo:{resolved_scope}",
                ),
            ],
            [
                InlineKeyboardButton(
                    "🧩 正则表达式",
                    callback_data=f"newrule:type:regex:{resolved_scope}",
                ),
                InlineKeyboardButton("❌ 取消", callback_data="newrule:cancel"),
            ],
        ]
    )


def build_new_block_panel(scope: str = "all") -> InlineKeyboardMarkup:
    title_mark = "✅" if scope == "title" else "⬜️"
    all_mark = "✅" if scope != "title" else "⬜️"
    resolved_scope = "title" if scope == "title" else "all"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(f"{title_mark} 仅匹配标题", callback_data="newblk:scope:title"),
                InlineKeyboardButton(f"{all_mark} 标题 + 全文", callback_data="newblk:scope:all"),
            ],
            [
                InlineKeyboardButton(
                    "🔤 普通屏蔽词",
                    callback_data=f"newblk:type:plain:{resolved_scope}",
                ),
                InlineKeyboardButton(
                    "🧩 正则屏蔽词",
                    callback_data=f"newblk:type:regex:{resolved_scope}",
                ),
            ],
            [
                InlineKeyboardButton("❌ 取消", callback_data="newblk:cancel"),
            ],
        ]
    )


def build_rule_added_keyboard(
    rule_id: int,
    scope: str,
    *,
    has_name: bool = False,
) -> InlineKeyboardMarkup:
    toggle_label = "🌐 切为全文" if scope == "title" else "🎯 切为仅标题"
    name_label = "🏷 改名称" if has_name else "🏷 命名"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(name_label, callback_data=f"addedkw:rename:{rule_id}"),
                InlineKeyboardButton(toggle_label, callback_data=f"addedkw:scope:{rule_id}"),
            ],
            [
                InlineKeyboardButton("🧪 测一下", callback_data="addedkw:test"),
                InlineKeyboardButton("🗑 撤销", callback_data=f"addedkw:undo:{rule_id}"),
            ],
        ]
    )


def build_block_added_keyboard(
    block_id: int,
    scope: str,
    *,
    has_name: bool = False,
) -> InlineKeyboardMarkup:
    toggle_label = "🌐 切为全文" if scope == "title" else "🎯 切为仅标题"
    name_label = "🏷 改名称" if has_name else "🏷 命名"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(name_label, callback_data=f"addedblk:rename:{block_id}"),
                InlineKeyboardButton(toggle_label, callback_data=f"addedblk:scope:{block_id}"),
            ],
            [
                InlineKeyboardButton("🧪 测一下", callback_data="addedblk:test"),
                InlineKeyboardButton("🗑 撤销", callback_data=f"addedblk:undo:{block_id}"),
            ],
        ]
    )


def build_category_keyboard(selected: set[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    pair: list[InlineKeyboardButton] = []
    for slug in CATEGORY_ORDER:
        marker = "✅" if slug in selected else "⬜️"
        pair.append(
            InlineKeyboardButton(
                f"{marker} {category_label(slug)}",
                callback_data=f"scope:toggle:{slug}",
            )
        )
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)

    rows.append(
        [
            InlineKeyboardButton("监控全部", callback_data="scope:all"),
            InlineKeyboardButton("完成", callback_data="scope:done"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def build_keywords_keyboard(
    keywords: Sequence[KeywordRecord],
    *,
    page: int = 1,
    page_size: int = 6,
) -> tuple[InlineKeyboardMarkup, int, int]:
    total_pages = max(1, math.ceil(len(keywords) / page_size))
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    page_items = keywords[start : start + page_size]

    rows: list[list[InlineKeyboardButton]] = []
    for kw in page_items:
        state_icon = "✅" if kw.enabled else "⏸"
        scope_label = "仅标题" if kw.match_scope == "title" else "全文"
        if kw.name:
            label = _short(kw.name, 14)
        else:
            type_prefix = "RE:" if kw.match_type == "regex" else ""
            label = _short(f"{type_prefix}{kw.keyword}", 14)
        rows.append(
            [
                InlineKeyboardButton(
                    f"{state_icon} #{kw.id} {label}",
                    callback_data=f"kw:toggle:{kw.id}:{page}",
                ),
                InlineKeyboardButton(
                    f"范围:{scope_label}",
                    callback_data=f"kw:scope:{kw.id}:{page}",
                ),
                InlineKeyboardButton(
                    "🗑",
                    callback_data=f"kw:del:{kw.id}:{page}",
                ),
            ]
        )

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 1:
            nav.append(InlineKeyboardButton("⬅️ 上一页", callback_data=f"kw:page:{page - 1}"))
        nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="kw:noop"))
        if page < total_pages:
            nav.append(InlineKeyboardButton("下一页 ➡️", callback_data=f"kw:page:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton("➕ 新建监控规则（普通/组合/正则）", callback_data="kw:new")])

    return InlineKeyboardMarkup(rows), page, total_pages


def build_blocks_keyboard(
    blocks: Sequence[BlockKeywordRecord],
    *,
    page: int = 1,
    page_size: int = 6,
) -> tuple[InlineKeyboardMarkup, int, int]:
    total_pages = max(1, math.ceil(len(blocks) / page_size))
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    page_items = blocks[start : start + page_size]

    rows: list[list[InlineKeyboardButton]] = []
    for blk in page_items:
        scope_label = "仅标题" if blk.match_scope == "title" else "全文"
        if blk.name:
            label = _short(blk.name, 15)
        else:
            prefix = "RE:" if blk.match_type == "regex" else ""
            label = _short(f"{prefix}{blk.keyword}", 15)
        rows.append(
            [
                InlineKeyboardButton(
                    f"#{blk.id} {label}",
                    callback_data="blk:noop",
                ),
                InlineKeyboardButton(
                    f"范围:{scope_label}",
                    callback_data=f"blk:scope:{blk.id}:{page}",
                ),
                InlineKeyboardButton(
                    "🗑",
                    callback_data=f"blk:del:{blk.id}:{page}",
                ),
            ]
        )

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 1:
            nav.append(InlineKeyboardButton("⬅️ 上一页", callback_data=f"blk:page:{page - 1}"))
        nav.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="blk:noop"))
        if page < total_pages:
            nav.append(InlineKeyboardButton("下一页 ➡️", callback_data=f"blk:page:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton("➕ 新增屏蔽规则（普通/正则）", callback_data="blk:new")])

    return InlineKeyboardMarkup(rows), page, total_pages


def build_targets_keyboard(targets: Sequence[TargetRecord]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for target in targets:
        name = _short(target.chat_title or str(target.chat_id), 16)
        row: list[InlineKeyboardButton] = []
        if not target.enabled:
            row.append(
                InlineKeyboardButton(
                    f"▶️ 重新启用 #{target.id} {name}",
                    callback_data=f"tgt:enable:{target.id}",
                )
            )
        row.append(
            InlineKeyboardButton(
                f"🗑 删除 #{target.id}",
                callback_data=f"tgt:del:{target.id}",
            )
        )
        rows.append(row)
    return InlineKeyboardMarkup(rows)
