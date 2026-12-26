from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Sequence

import aiosqlite

from app.utils import normalize_keywords, utc_now_iso


@dataclass(slots=True)
class UserRecord:
    id: int
    tg_user_id: int
    chat_id: int
    username: str | None
    first_name: str | None


@dataclass(slots=True)
class UserSettingsRecord:
    user_id: int
    category_slugs: str
    enabled: bool
    initialized: bool
    quiet_hours: str = ""
    show_summary: bool = False
    show_author: bool = False


@dataclass(slots=True)
class KeywordRecord:
    id: int
    user_id: int
    keyword: str
    normalized_keyword: str
    required_keywords: str
    match_type: str
    match_scope: str
    enabled: bool
    hit_count: int
    last_hit_at: str | None
    name: str = ""


@dataclass(slots=True)
class BlockKeywordRecord:
    id: int
    user_id: int
    keyword: str
    normalized_keyword: str
    match_type: str
    match_scope: str
    hit_count: int
    last_hit_at: str | None
    name: str = ""


@dataclass(slots=True)
class AuthorRuleRecord:
    id: int
    user_id: int
    author: str
    normalized_author: str
    rule_type: str  # 'block' | 'follow'
    hit_count: int
    last_hit_at: str | None


@dataclass(slots=True)
class TargetRecord:
    id: int
    user_id: int
    chat_id: int
    chat_title: str | None
    chat_type: str | None
    enabled: bool


@dataclass(slots=True)
class DeliveryRecord:
    id: int
    user_id: int
    item_key: str
    title: str
    link: str
    category_slug: str | None
    matched_keywords: str
    delivered_at: str


@dataclass(slots=True)
class PollingUserRecord:
    user: UserRecord
    settings: UserSettingsRecord
    keywords: list[KeywordRecord]
    block_keywords: list[BlockKeywordRecord]
    author_rules: list[AuthorRuleRecord]
    targets: list[TargetRecord]


TargetAddStatus = Literal["created", "reenabled", "exists", "missing_user"]


class Database:
    """Async SQLite data layer using a persistent connection protected by an asyncio.Lock."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def _ensure_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(self.path)
            await conn.execute("PRAGMA foreign_keys = ON;")
            await conn.execute("PRAGMA busy_timeout = 5000;")
            await conn.execute("PRAGMA journal_mode = WAL;")
            self._conn = conn
        return self._conn

    async def close(self) -> None:
        async with self._lock:
            if self._conn is not None:
                await self._conn.close()
                self._conn = None

    async def init(self) -> None:
        async with self._lock:
            db = await self._ensure_conn()
            await db.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tg_user_id INTEGER NOT NULL UNIQUE,
                    chat_id INTEGER NOT NULL,
                    username TEXT,
                    first_name TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id INTEGER PRIMARY KEY,
                    category_slugs TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    initialized INTEGER NOT NULL DEFAULT 0,
                    quiet_hours TEXT NOT NULL DEFAULT '',
                    show_summary INTEGER NOT NULL DEFAULT 0,
                    show_author INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS keywords (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    keyword TEXT NOT NULL,
                    normalized_keyword TEXT NOT NULL,
                    required_keywords TEXT NOT NULL DEFAULT '',
                    match_type TEXT NOT NULL DEFAULT 'plain',
                    match_scope TEXT NOT NULL DEFAULT 'all',
                    name TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, normalized_keyword),
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS block_keywords (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    keyword TEXT NOT NULL,
                    normalized_keyword TEXT NOT NULL,
                    match_type TEXT NOT NULL DEFAULT 'plain',
                    match_scope TEXT NOT NULL DEFAULT 'all',
                    name TEXT NOT NULL DEFAULT '',
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, normalized_keyword),
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS author_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    author TEXT NOT NULL,
                    normalized_author TEXT NOT NULL,
                    rule_type TEXT NOT NULL DEFAULT 'block',
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, normalized_author, rule_type),
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS targets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    chat_title TEXT,
                    chat_type TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, chat_id),
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS delivery_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    item_key TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    link TEXT NOT NULL DEFAULT '',
                    category_slug TEXT,
                    matched_keywords TEXT NOT NULL DEFAULT '',
                    delivery_status TEXT NOT NULL DEFAULT 'sent',
                    delivered_at TEXT NOT NULL,
                    UNIQUE(user_id, item_key),
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_keywords_user_id ON keywords(user_id);
                CREATE INDEX IF NOT EXISTS idx_block_keywords_user_id ON block_keywords(user_id);
                CREATE INDEX IF NOT EXISTS idx_author_rules_user_id ON author_rules(user_id);
                CREATE INDEX IF NOT EXISTS idx_targets_user_id ON targets(user_id);
                CREATE INDEX IF NOT EXISTS idx_delivery_history_user_id ON delivery_history(user_id);
                CREATE INDEX IF NOT EXISTS idx_delivery_history_delivered_at ON delivery_history(delivered_at);
                """
            )
            await self._ensure_current_schema(db)
            await self._migrate_legacy_schema(db)
            await db.commit()

    async def _ensure_current_schema(self, db: aiosqlite.Connection) -> None:
        # keywords migrations
        cursor = await db.execute("PRAGMA table_info(keywords)")
        kw_cols = {row[1] for row in await cursor.fetchall()}
        if "required_keywords" not in kw_cols:
            await db.execute(
                "ALTER TABLE keywords ADD COLUMN required_keywords TEXT NOT NULL DEFAULT ''"
            )
        if "match_type" not in kw_cols:
            await db.execute(
                "ALTER TABLE keywords ADD COLUMN match_type TEXT NOT NULL DEFAULT 'plain'"
            )
            await db.execute(
                "UPDATE keywords SET match_type = 'combo' WHERE required_keywords LIKE '%,%'"
            )
        if "match_scope" not in kw_cols:
            await db.execute(
                "ALTER TABLE keywords ADD COLUMN match_scope TEXT NOT NULL DEFAULT 'all'"
            )
        if "name" not in kw_cols:
            await db.execute(
                "ALTER TABLE keywords ADD COLUMN name TEXT NOT NULL DEFAULT ''"
            )

        # block_keywords migrations
        cursor = await db.execute("PRAGMA table_info(block_keywords)")
        blk_cols = {row[1] for row in await cursor.fetchall()}
        if "match_type" not in blk_cols:
            await db.execute(
                "ALTER TABLE block_keywords ADD COLUMN match_type TEXT NOT NULL DEFAULT 'plain'"
            )
        if "match_scope" not in blk_cols:
            await db.execute(
                "ALTER TABLE block_keywords ADD COLUMN match_scope TEXT NOT NULL DEFAULT 'all'"
            )
        if "name" not in blk_cols:
            await db.execute(
                "ALTER TABLE block_keywords ADD COLUMN name TEXT NOT NULL DEFAULT ''"
            )

        # user_settings migrations
        cursor = await db.execute("PRAGMA table_info(user_settings)")
        us_cols = {row[1] for row in await cursor.fetchall()}
        if "quiet_hours" not in us_cols:
            await db.execute(
                "ALTER TABLE user_settings ADD COLUMN quiet_hours TEXT NOT NULL DEFAULT ''"
            )
        if "show_summary" not in us_cols:
            await db.execute(
                "ALTER TABLE user_settings ADD COLUMN show_summary INTEGER NOT NULL DEFAULT 0"
            )
        if "show_author" not in us_cols:
            await db.execute(
                "ALTER TABLE user_settings ADD COLUMN show_author INTEGER NOT NULL DEFAULT 0"
            )

        # delivery_history migrations
        cursor = await db.execute("PRAGMA table_info(delivery_history)")
        dh_cols = {row[1] for row in await cursor.fetchall()}
        if "delivery_status" not in dh_cols:
            await db.execute(
                "ALTER TABLE delivery_history ADD COLUMN delivery_status TEXT NOT NULL DEFAULT 'sent'"
            )

    async def _migrate_legacy_schema(self, db: aiosqlite.Connection) -> None:
        cursor = await db.execute(
            "SELECT value FROM schema_meta WHERE key = 'legacy_subscriptions_migrated'"
        )
        if await cursor.fetchone() is not None:
            return

        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'subscriptions'"
        )
        if await cursor.fetchone() is None:
            await db.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('legacy_subscriptions_migrated', '1')"
            )
            return

        cursor = await db.execute(
            """
            SELECT id, user_id, keywords, target_chat_id, enabled, initialized, created_at
            FROM subscriptions
            ORDER BY id ASC
            """
        )
        subscriptions = await cursor.fetchall()
        if not subscriptions:
            await db.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('legacy_subscriptions_migrated', '1')"
            )
            return

        user_agg: dict[int, dict[str, object]] = {}
        for _, user_id, keywords, target_chat_id, enabled, initialized, created_at in subscriptions:
            aggregate = user_agg.setdefault(
                user_id,
                {
                    "targets": set(),
                    "keywords": set(),
                    "enabled": False,
                    "initialized": False,
                    "created_at": created_at,
                },
            )
            aggregate["targets"].add(target_chat_id)
            aggregate["enabled"] = bool(aggregate["enabled"]) or bool(enabled)
            aggregate["initialized"] = bool(aggregate["initialized"]) or bool(initialized)
            for keyword in normalize_keywords(keywords):
                aggregate["keywords"].add(keyword)

        for user_id, aggregate in user_agg.items():
            created_at = str(aggregate["created_at"])
            await db.execute(
                """
                INSERT OR IGNORE INTO user_settings (
                    user_id, category_slugs, enabled, initialized,
                    quiet_hours, show_summary, show_author, created_at, updated_at
                )
                VALUES (?, '', ?, ?, '', 0, 0, ?, ?)
                """,
                (
                    user_id,
                    1 if aggregate["enabled"] else 0,
                    1 if aggregate["initialized"] else 0,
                    created_at,
                    created_at,
                ),
            )
            for chat_id in aggregate["targets"]:
                await db.execute(
                    """
                    INSERT OR IGNORE INTO targets (
                        user_id, chat_id, chat_title, chat_type, enabled, created_at, updated_at
                    )
                    VALUES (?, ?, NULL, NULL, 1, ?, ?)
                    """,
                    (user_id, int(chat_id), created_at, created_at),
                )
            for keyword in aggregate["keywords"]:
                await db.execute(
                    """
                    INSERT OR IGNORE INTO keywords (
                        user_id, keyword, normalized_keyword, required_keywords,
                        match_type, match_scope, enabled, hit_count, last_hit_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, 'plain', 'all', 1, 0, NULL, ?, ?)
                    """,
                    (user_id, keyword, keyword.lower(), keyword.lower(), created_at, created_at),
                )

        cursor = await db.execute(
            """
            SELECT s.user_id, d.item_key, d.delivered_at
            FROM deliveries d
            JOIN subscriptions s ON s.id = d.subscription_id
            """
        )
        for user_id, item_key, delivered_at in await cursor.fetchall():
            await db.execute(
                """
                INSERT OR IGNORE INTO delivery_history (
                    user_id, item_key, title, link, category_slug, matched_keywords, delivery_status, delivered_at
                )
                VALUES (?, ?, '', '', NULL, '', 'sent', ?)
                """,
                (user_id, item_key, delivered_at),
            )

        await db.execute(
            "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('legacy_subscriptions_migrated', '1')"
        )

    # ── User & Settings ──────────────────────────────────────────────

    async def upsert_user(
        self,
        tg_user_id: int,
        chat_id: int,
        username: str | None,
        first_name: str | None,
    ) -> UserRecord:
        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            await db.execute(
                """
                INSERT INTO users (tg_user_id, chat_id, username, first_name, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(tg_user_id) DO UPDATE SET
                    chat_id = excluded.chat_id,
                    username = excluded.username,
                    first_name = excluded.first_name,
                    updated_at = excluded.updated_at
                """,
                (tg_user_id, chat_id, username, first_name, now, now),
            )
            await db.commit()
            cursor = await db.execute(
                "SELECT id, tg_user_id, chat_id, username, first_name FROM users WHERE tg_user_id = ?",
                (tg_user_id,),
            )
            row = await cursor.fetchone()
        return UserRecord(*row)

    async def ensure_user_profile(
        self,
        tg_user_id: int,
        chat_id: int,
        username: str | None,
        first_name: str | None,
        chat_title: str | None,
        chat_type: str | None,
    ) -> UserRecord:
        user = await self.upsert_user(tg_user_id, chat_id, username, first_name)
        await self.ensure_user_settings(user.id)
        if await self.count_targets_by_user_id(user.id) == 0:
            await self.add_target(
                user.id,
                chat_id,
                chat_title=chat_title,
                chat_type=chat_type,
            )
        return user

    async def ensure_user_settings(self, user_id: int) -> None:
        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            await db.execute(
                """
                INSERT OR IGNORE INTO user_settings (
                    user_id, category_slugs, enabled, initialized,
                    quiet_hours, show_summary, show_author, created_at, updated_at
                )
                VALUES (?, '', 1, 0, '', 0, 0, ?, ?)
                """,
                (user_id, now, now),
            )
            await db.commit()

    async def get_user_settings_by_tg_user(self, tg_user_id: int) -> UserSettingsRecord | None:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT us.user_id, us.category_slugs, us.enabled, us.initialized,
                       us.quiet_hours, us.show_summary, us.show_author
                FROM user_settings us
                JOIN users u ON u.id = us.user_id
                WHERE u.tg_user_id = ?
                """,
                (tg_user_id,),
            )
            row = await cursor.fetchone()
        if not row:
            return None
        return UserSettingsRecord(
            user_id=row[0],
            category_slugs=row[1],
            enabled=bool(row[2]),
            initialized=bool(row[3]),
            quiet_hours=row[4] or "",
            show_summary=bool(row[5]),
            show_author=bool(row[6]),
        )

    async def set_user_enabled(self, tg_user_id: int, enabled: bool) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                UPDATE user_settings
                SET enabled = ?, updated_at = ?
                WHERE user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (1 if enabled else 0, utc_now_iso(), tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def set_user_initialized(self, user_id: int) -> None:
        async with self._lock:
            db = await self._ensure_conn()
            await db.execute(
                "UPDATE user_settings SET initialized = 1, updated_at = ? WHERE user_id = ?",
                (utc_now_iso(), user_id),
            )
            await db.commit()

    async def set_user_categories(self, tg_user_id: int, slugs: list[str]) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                UPDATE user_settings
                SET category_slugs = ?, updated_at = ?
                WHERE user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (",".join(slugs), utc_now_iso(), tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def set_user_quiet_hours(self, tg_user_id: int, quiet_hours: str) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                UPDATE user_settings
                SET quiet_hours = ?, updated_at = ?
                WHERE user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (quiet_hours, utc_now_iso(), tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def set_user_display_option(
        self,
        tg_user_id: int,
        *,
        show_summary: bool | None = None,
        show_author: bool | None = None,
    ) -> bool:
        updates: list[str] = []
        params: list[object] = []
        if show_summary is not None:
            updates.append("show_summary = ?")
            params.append(1 if show_summary else 0)
        if show_author is not None:
            updates.append("show_author = ?")
            params.append(1 if show_author else 0)
        if not updates:
            return False
        updates.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(tg_user_id)
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                f"""
                UPDATE user_settings
                SET {', '.join(updates)}
                WHERE user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                params,
            )
            await db.commit()
            return cursor.rowcount > 0

    # ── Keywords (plain / combo / regex) ─────────────────────────────

    async def count_keywords_by_tg_user(self, tg_user_id: int) -> int:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT COUNT(*)
                FROM keywords k
                JOIN users u ON u.id = k.user_id
                WHERE u.tg_user_id = ?
                """,
                (tg_user_id,),
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def add_keyword(
        self,
        tg_user_id: int,
        keyword: str,
        *,
        required_terms: list[str] | None = None,
        match_type: str | None = None,
        match_scope: str = "all",
        name: str = "",
    ) -> tuple[bool, KeywordRecord | None]:
        cleaned_scope = "title" if match_scope == "title" else "all"
        cleaned_keyword = keyword.strip()
        cleaned_name = name.strip()[:40]
        if not cleaned_keyword:
            return False, None

        if match_type == "regex":
            resolved_type = "regex"
            normalized = f"re:{cleaned_keyword}"
            required_keywords = ""
        else:
            terms = [
                item.strip().lower()
                for item in (required_terms or [cleaned_keyword])
                if item.strip()
            ]
            if not terms:
                return False, None
            seen_terms: set[str] = set()
            normalized_terms: list[str] = []
            for term in terms:
                if term not in seen_terms:
                    seen_terms.add(term)
                    normalized_terms.append(term)
            if len(normalized_terms) > 1:
                resolved_type = "combo"
                normalized = " + ".join(sorted(normalized_terms))
            else:
                resolved_type = "plain"
                normalized = normalized_terms[0]
            required_keywords = ",".join(normalized_terms)

        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                "SELECT id FROM users WHERE tg_user_id = ?",
                (tg_user_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return False, None
            user_id = int(row[0])
            cursor = await db.execute(
                """
                INSERT OR IGNORE INTO keywords (
                    user_id, keyword, normalized_keyword, required_keywords,
                    match_type, match_scope, name, enabled, hit_count, last_hit_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, NULL, ?, ?)
                """,
                (
                    user_id,
                    cleaned_keyword,
                    normalized,
                    required_keywords,
                    resolved_type,
                    cleaned_scope,
                    cleaned_name,
                    now,
                    now,
                ),
            )
            inserted = cursor.rowcount > 0
            await db.commit()
            cursor = await db.execute(
                """
                SELECT id, user_id, keyword, normalized_keyword, required_keywords,
                       match_type, match_scope, enabled, hit_count, last_hit_at, name
                FROM keywords
                WHERE user_id = ? AND normalized_keyword = ?
                """,
                (user_id, normalized),
            )
            kw_row = await cursor.fetchone()
        return inserted, self._row_to_keyword(kw_row) if kw_row else None

    @staticmethod
    def _row_to_keyword(row) -> KeywordRecord:
        return KeywordRecord(
            id=row[0],
            user_id=row[1],
            keyword=row[2],
            normalized_keyword=row[3],
            required_keywords=row[4],
            match_type=row[5],
            match_scope=row[6],
            enabled=bool(row[7]),
            hit_count=row[8],
            last_hit_at=row[9],
            name=row[10] or "",
        )

    @staticmethod
    def _row_to_block(row) -> BlockKeywordRecord:
        return BlockKeywordRecord(
            id=row[0],
            user_id=row[1],
            keyword=row[2],
            normalized_keyword=row[3],
            match_type=row[4],
            match_scope=row[5],
            hit_count=row[6],
            last_hit_at=row[7],
            name=row[8] or "",
        )

    async def list_keywords_by_tg_user(self, tg_user_id: int) -> list[KeywordRecord]:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT k.id, k.user_id, k.keyword, k.normalized_keyword, k.required_keywords,
                       k.match_type, k.match_scope, k.enabled, k.hit_count, k.last_hit_at, k.name
                FROM keywords k
                JOIN users u ON u.id = k.user_id
                WHERE u.tg_user_id = ?
                ORDER BY k.id ASC
                """,
                (tg_user_id,),
            )
            rows = await cursor.fetchall()
        return [self._row_to_keyword(row) for row in rows]

    async def set_keyword_enabled(self, tg_user_id: int, keyword_id: int, enabled: bool) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                UPDATE keywords
                SET enabled = ?, updated_at = ?
                WHERE id = ?
                  AND user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (1 if enabled else 0, utc_now_iso(), keyword_id, tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def toggle_keyword_enabled(self, tg_user_id: int, keyword_id: int) -> bool | None:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT k.enabled
                FROM keywords k
                JOIN users u ON u.id = k.user_id
                WHERE k.id = ? AND u.tg_user_id = ?
                """,
                (keyword_id, tg_user_id),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            new_state = not bool(row[0])
            await db.execute(
                "UPDATE keywords SET enabled = ?, updated_at = ? WHERE id = ?",
                (1 if new_state else 0, utc_now_iso(), keyword_id),
            )
            await db.commit()
            return new_state

    async def toggle_keyword_scope(self, tg_user_id: int, keyword_id: int) -> str | None:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT k.match_scope
                FROM keywords k
                JOIN users u ON u.id = k.user_id
                WHERE k.id = ? AND u.tg_user_id = ?
                """,
                (keyword_id, tg_user_id),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            new_scope = "title" if row[0] != "title" else "all"
            await db.execute(
                "UPDATE keywords SET match_scope = ?, updated_at = ? WHERE id = ?",
                (new_scope, utc_now_iso(), keyword_id),
            )
            await db.commit()
            return new_scope

    async def set_keyword_name(self, tg_user_id: int, keyword_id: int, name: str) -> bool:
        cleaned = name.strip()[:40]
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                UPDATE keywords
                SET name = ?, updated_at = ?
                WHERE id = ?
                  AND user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (cleaned, utc_now_iso(), keyword_id, tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def get_keyword_by_id(self, tg_user_id: int, keyword_id: int) -> KeywordRecord | None:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT k.id, k.user_id, k.keyword, k.normalized_keyword, k.required_keywords,
                       k.match_type, k.match_scope, k.enabled, k.hit_count, k.last_hit_at, k.name
                FROM keywords k
                JOIN users u ON u.id = k.user_id
                WHERE k.id = ? AND u.tg_user_id = ?
                """,
                (keyword_id, tg_user_id),
            )
            row = await cursor.fetchone()
        return self._row_to_keyword(row) if row else None

    async def delete_keyword(self, tg_user_id: int, keyword_id: int) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                DELETE FROM keywords
                WHERE id = ?
                  AND user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (keyword_id, tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    # ── Block Keywords (plain / regex) ───────────────────────────────

    async def count_block_keywords_by_tg_user(self, tg_user_id: int) -> int:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT COUNT(*)
                FROM block_keywords b
                JOIN users u ON u.id = b.user_id
                WHERE u.tg_user_id = ?
                """,
                (tg_user_id,),
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def add_block_keyword(
        self,
        tg_user_id: int,
        keyword: str,
        *,
        match_type: str = "plain",
        match_scope: str = "all",
        name: str = "",
    ) -> tuple[bool, BlockKeywordRecord | None]:
        cleaned = keyword.strip()
        cleaned_name = name.strip()[:40]
        if not cleaned:
            return False, None
        resolved_type = "regex" if match_type == "regex" else "plain"
        cleaned_scope = "title" if match_scope == "title" else "all"
        normalized = f"re:{cleaned}" if resolved_type == "regex" else cleaned.lower()
        now = utc_now_iso()

        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                "SELECT id FROM users WHERE tg_user_id = ?",
                (tg_user_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return False, None
            user_id = int(row[0])
            cursor = await db.execute(
                """
                INSERT OR IGNORE INTO block_keywords (
                    user_id, keyword, normalized_keyword, match_type, match_scope, name,
                    hit_count, last_hit_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, NULL, ?, ?)
                """,
                (user_id, cleaned, normalized, resolved_type, cleaned_scope, cleaned_name, now, now),
            )
            inserted = cursor.rowcount > 0
            await db.commit()
            cursor = await db.execute(
                """
                SELECT id, user_id, keyword, normalized_keyword, match_type,
                       match_scope, hit_count, last_hit_at, name
                FROM block_keywords
                WHERE user_id = ? AND normalized_keyword = ?
                """,
                (user_id, normalized),
            )
            blk_row = await cursor.fetchone()
        return inserted, self._row_to_block(blk_row) if blk_row else None

    async def list_block_keywords_by_tg_user(self, tg_user_id: int) -> list[BlockKeywordRecord]:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT b.id, b.user_id, b.keyword, b.normalized_keyword, b.match_type,
                       b.match_scope, b.hit_count, b.last_hit_at, b.name
                FROM block_keywords b
                JOIN users u ON u.id = b.user_id
                WHERE u.tg_user_id = ?
                ORDER BY b.id ASC
                """,
                (tg_user_id,),
            )
            rows = await cursor.fetchall()
        return [self._row_to_block(row) for row in rows]

    async def set_block_name(self, tg_user_id: int, block_keyword_id: int, name: str) -> bool:
        cleaned = name.strip()[:40]
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                UPDATE block_keywords
                SET name = ?, updated_at = ?
                WHERE id = ?
                  AND user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (cleaned, utc_now_iso(), block_keyword_id, tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def delete_block_keyword(self, tg_user_id: int, block_keyword_id: int) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                DELETE FROM block_keywords
                WHERE id = ?
                  AND user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (block_keyword_id, tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def get_block_by_id(
        self, tg_user_id: int, block_keyword_id: int
    ) -> BlockKeywordRecord | None:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT b.id, b.user_id, b.keyword, b.normalized_keyword, b.match_type,
                       b.match_scope, b.hit_count, b.last_hit_at, b.name
                FROM block_keywords b
                JOIN users u ON u.id = b.user_id
                WHERE b.id = ? AND u.tg_user_id = ?
                """,
                (block_keyword_id, tg_user_id),
            )
            row = await cursor.fetchone()
        return self._row_to_block(row) if row else None

    async def toggle_block_scope(self, tg_user_id: int, block_keyword_id: int) -> str | None:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT b.match_scope
                FROM block_keywords b
                JOIN users u ON u.id = b.user_id
                WHERE b.id = ? AND u.tg_user_id = ?
                """,
                (block_keyword_id, tg_user_id),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            new_scope = "title" if row[0] != "title" else "all"
            await db.execute(
                "UPDATE block_keywords SET match_scope = ?, updated_at = ? WHERE id = ?",
                (new_scope, utc_now_iso(), block_keyword_id),
            )
            await db.commit()
            return new_scope

    # ── Author Rules (follow / block) ────────────────────────────────

    async def add_author_rule(
        self,
        tg_user_id: int,
        author: str,
        rule_type: str,
    ) -> tuple[bool, AuthorRuleRecord | None]:
        cleaned = author.strip()
        if not cleaned or rule_type not in {"block", "follow"}:
            return False, None
        normalized = cleaned.lower()
        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                "SELECT id FROM users WHERE tg_user_id = ?",
                (tg_user_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return False, None
            user_id = int(row[0])
            cursor = await db.execute(
                """
                INSERT OR IGNORE INTO author_rules (
                    user_id, author, normalized_author, rule_type,
                    hit_count, last_hit_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 0, NULL, ?, ?)
                """,
                (user_id, cleaned, normalized, rule_type, now, now),
            )
            inserted = cursor.rowcount > 0
            await db.commit()
            cursor = await db.execute(
                """
                SELECT id, user_id, author, normalized_author, rule_type, hit_count, last_hit_at
                FROM author_rules
                WHERE user_id = ? AND normalized_author = ? AND rule_type = ?
                """,
                (user_id, normalized, rule_type),
            )
            rule_row = await cursor.fetchone()
        return inserted, AuthorRuleRecord(*rule_row) if rule_row else None

    async def list_author_rules_by_tg_user(self, tg_user_id: int) -> list[AuthorRuleRecord]:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT a.id, a.user_id, a.author, a.normalized_author,
                       a.rule_type, a.hit_count, a.last_hit_at
                FROM author_rules a
                JOIN users u ON u.id = a.user_id
                WHERE u.tg_user_id = ?
                ORDER BY a.rule_type ASC, a.id ASC
                """,
                (tg_user_id,),
            )
            rows = await cursor.fetchall()
        return [AuthorRuleRecord(*row) for row in rows]

    async def delete_author_rule(self, tg_user_id: int, rule_id: int) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                DELETE FROM author_rules
                WHERE id = ?
                  AND user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (rule_id, tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def bump_author_rule_hits(self, user_id: int, rule_ids: Sequence[int]) -> None:
        if not rule_ids:
            return
        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            for rule_id in rule_ids:
                await db.execute(
                    """
                    UPDATE author_rules
                    SET hit_count = hit_count + 1, last_hit_at = ?, updated_at = ?
                    WHERE user_id = ? AND id = ?
                    """,
                    (now, now, user_id, rule_id),
                )
            await db.commit()

    # ── Hit Counters ─────────────────────────────────────────────────

    async def bump_keyword_hits(self, user_id: int, keyword_ids: Sequence[int]) -> None:
        if not keyword_ids:
            return
        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            for kw_id in keyword_ids:
                await db.execute(
                    """
                    UPDATE keywords
                    SET hit_count = hit_count + 1, last_hit_at = ?, updated_at = ?
                    WHERE user_id = ? AND id = ?
                    """,
                    (now, now, user_id, kw_id),
                )
            await db.commit()

    async def bump_block_keyword_hits(self, user_id: int, block_ids: Sequence[int]) -> None:
        if not block_ids:
            return
        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            for blk_id in block_ids:
                await db.execute(
                    """
                    UPDATE block_keywords
                    SET hit_count = hit_count + 1, last_hit_at = ?, updated_at = ?
                    WHERE user_id = ? AND id = ?
                    """,
                    (now, now, user_id, blk_id),
                )
            await db.commit()

    # ── Targets ──────────────────────────────────────────────────────

    async def count_targets_by_user_id(self, user_id: int) -> int:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                "SELECT COUNT(*) FROM targets WHERE user_id = ?",
                (user_id,),
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def count_targets_by_tg_user(self, tg_user_id: int) -> int:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT COUNT(*)
                FROM targets t
                JOIN users u ON u.id = t.user_id
                WHERE u.tg_user_id = ?
                """,
                (tg_user_id,),
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def add_target(
        self,
        user_id: int,
        chat_id: int,
        *,
        chat_title: str | None,
        chat_type: str | None,
    ) -> TargetAddStatus:
        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                "SELECT id, enabled FROM targets WHERE user_id = ? AND chat_id = ?",
                (user_id, chat_id),
            )
            existing = await cursor.fetchone()
            if existing is not None:
                target_id, enabled = existing
                if not enabled:
                    await db.execute(
                        """
                        UPDATE targets
                        SET enabled = 1, chat_title = ?, chat_type = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (chat_title, chat_type, now, target_id),
                    )
                    await db.commit()
                    return "reenabled"
                return "exists"

            await db.execute(
                """
                INSERT INTO targets (
                    user_id, chat_id, chat_title, chat_type, enabled, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (user_id, chat_id, chat_title, chat_type, now, now),
            )
            await db.commit()
            return "created"

    async def add_target_by_tg_user(
        self,
        tg_user_id: int,
        chat_id: int,
        *,
        chat_title: str | None,
        chat_type: str | None,
    ) -> TargetAddStatus:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                "SELECT id FROM users WHERE tg_user_id = ?",
                (tg_user_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return "missing_user"
        return await self.add_target(
            int(row[0]),
            chat_id,
            chat_title=chat_title,
            chat_type=chat_type,
        )

    async def list_targets_by_tg_user(self, tg_user_id: int) -> list[TargetRecord]:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT t.id, t.user_id, t.chat_id, t.chat_title, t.chat_type, t.enabled
                FROM targets t
                JOIN users u ON u.id = t.user_id
                WHERE u.tg_user_id = ?
                ORDER BY t.id ASC
                """,
                (tg_user_id,),
            )
            rows = await cursor.fetchall()
        return [
            TargetRecord(row[0], row[1], row[2], row[3], row[4], bool(row[5]))
            for row in rows
        ]

    async def delete_target(self, tg_user_id: int, target_id: int) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                DELETE FROM targets
                WHERE id = ?
                  AND user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (target_id, tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def set_target_enabled(self, user_id: int, target_id: int, enabled: bool) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                "UPDATE targets SET enabled = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (1 if enabled else 0, utc_now_iso(), target_id, user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def set_target_enabled_by_tg_user(
        self, tg_user_id: int, target_id: int, enabled: bool
    ) -> bool:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                UPDATE targets
                SET enabled = ?, updated_at = ?
                WHERE id = ?
                  AND user_id = (SELECT id FROM users WHERE tg_user_id = ?)
                """,
                (1 if enabled else 0, utc_now_iso(), target_id, tg_user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    # ── Delivery History & Batch Deduplication ───────────────────────

    async def list_history_by_tg_user(self, tg_user_id: int, limit: int) -> list[DeliveryRecord]:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT d.id, d.user_id, d.item_key, d.title, d.link,
                       d.category_slug, d.matched_keywords, d.delivered_at
                FROM delivery_history d
                JOIN users u ON u.id = d.user_id
                WHERE u.tg_user_id = ?
                  AND d.delivery_status = 'sent'
                ORDER BY d.id DESC
                LIMIT ?
                """,
                (tg_user_id, limit),
            )
            rows = await cursor.fetchall()
        return [DeliveryRecord(*row) for row in rows]

    async def get_delivered_keys(self, user_id: int, item_keys: Sequence[str]) -> set[str]:
        if not item_keys:
            return set()
        unique_keys = list(dict.fromkeys(item_keys))
        placeholders = ",".join("?" for _ in unique_keys)
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                f"""
                SELECT item_key
                FROM delivery_history
                WHERE user_id = ? AND item_key IN ({placeholders})
                """,
                [user_id, *unique_keys],
            )
            rows = await cursor.fetchall()
        return {row[0] for row in rows}

    async def is_delivered(self, user_id: int, item_key: str) -> bool:
        return item_key in await self.get_delivered_keys(user_id, [item_key])

    async def mark_delivered(
        self,
        user_id: int,
        item_key: str,
        *,
        title: str,
        link: str,
        category_slug: str | None,
        matched_keywords: Sequence[str],
        delivery_status: str = "sent",
    ) -> None:
        async with self._lock:
            db = await self._ensure_conn()
            await db.execute(
                """
                INSERT OR IGNORE INTO delivery_history (
                    user_id, item_key, title, link, category_slug,
                    matched_keywords, delivery_status, delivered_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    item_key,
                    title,
                    link,
                    category_slug,
                    ",".join(matched_keywords),
                    delivery_status,
                    utc_now_iso(),
                ),
            )
            await db.commit()

    async def mark_many_read(self, user_id: int, entries: Sequence) -> None:
        if not entries:
            return
        now = utc_now_iso()
        async with self._lock:
            db = await self._ensure_conn()
            await db.executemany(
                """
                INSERT OR IGNORE INTO delivery_history (
                    user_id, item_key, title, link, category_slug,
                    matched_keywords, delivery_status, delivered_at
                )
                VALUES (?, ?, ?, ?, ?, '', 'read', ?)
                """,
                [
                    (user_id, e.item_key, e.title, e.link, e.category_slug, now)
                    for e in entries
                ],
            )
            await db.commit()

    async def cleanup_delivery_history(self, retention_days: int) -> int:
        if retention_days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                "DELETE FROM delivery_history WHERE delivered_at < ?",
                (cutoff,),
            )
            await db.commit()
            return cursor.rowcount

    # ── Polling Snapshot ─────────────────────────────────────────────

    async def get_polling_users(self) -> list[PollingUserRecord]:
        async with self._lock:
            db = await self._ensure_conn()
            cursor = await db.execute(
                """
                SELECT u.id, u.tg_user_id, u.chat_id, u.username, u.first_name,
                       us.category_slugs, us.enabled, us.initialized,
                       us.quiet_hours, us.show_summary, us.show_author
                FROM users u
                JOIN user_settings us ON us.user_id = u.id
                WHERE us.enabled = 1
                ORDER BY u.id ASC
                """
            )
            user_rows = await cursor.fetchall()

            results: list[PollingUserRecord] = []
            for row in user_rows:
                user = UserRecord(*row[:5])
                settings = UserSettingsRecord(
                    user_id=user.id,
                    category_slugs=row[5],
                    enabled=bool(row[6]),
                    initialized=bool(row[7]),
                    quiet_hours=row[8] or "",
                    show_summary=bool(row[9]),
                    show_author=bool(row[10]),
                )

                cursor = await db.execute(
                    """
                    SELECT id, user_id, keyword, normalized_keyword, required_keywords,
                           match_type, match_scope, enabled, hit_count, last_hit_at, name
                    FROM keywords
                    WHERE user_id = ? AND enabled = 1
                    ORDER BY id ASC
                    """,
                    (user.id,),
                )
                keyword_rows = await cursor.fetchall()

                cursor = await db.execute(
                    """
                    SELECT id, user_id, author, normalized_author, rule_type, hit_count, last_hit_at
                    FROM author_rules
                    WHERE user_id = ?
                    ORDER BY id ASC
                    """,
                    (user.id,),
                )
                author_rows = await cursor.fetchall()
                author_rules = [AuthorRuleRecord(*item) for item in author_rows]
                has_follow_author = any(a.rule_type == "follow" for a in author_rules)

                if not keyword_rows and not has_follow_author:
                    continue

                cursor = await db.execute(
                    """
                    SELECT id, user_id, keyword, normalized_keyword, match_type,
                           match_scope, hit_count, last_hit_at, name
                    FROM block_keywords
                    WHERE user_id = ?
                    ORDER BY id ASC
                    """,
                    (user.id,),
                )
                block_rows = await cursor.fetchall()

                cursor = await db.execute(
                    """
                    SELECT id, user_id, chat_id, chat_title, chat_type, enabled
                    FROM targets
                    WHERE user_id = ? AND enabled = 1
                    ORDER BY id ASC
                    """,
                    (user.id,),
                )
                target_rows = await cursor.fetchall()
                if not target_rows:
                    continue

                results.append(
                    PollingUserRecord(
                        user=user,
                        settings=settings,
                        keywords=[self._row_to_keyword(item) for item in keyword_rows],
                        block_keywords=[self._row_to_block(item) for item in block_rows],
                        author_rules=author_rules,
                        targets=[
                            TargetRecord(t[0], t[1], t[2], t[3], t[4], bool(t[5]))
                            for t in target_rows
                        ],
                    )
                )

        return results

    # ── Export / Import ──────────────────────────────────────────────

    async def export_user_config(self, tg_user_id: int) -> dict:
        settings = await self.get_user_settings_by_tg_user(tg_user_id)
        keywords = await self.list_keywords_by_tg_user(tg_user_id)
        blocks = await self.list_block_keywords_by_tg_user(tg_user_id)
        authors = await self.list_author_rules_by_tg_user(tg_user_id)

        categories = [
            slug.strip()
            for slug in (settings.category_slugs if settings else "").split(",")
            if slug.strip()
        ]
        return {
            "version": 2,
            "exported_at": utc_now_iso(),
            "categories": categories,
            "quiet_hours": settings.quiet_hours if settings else "",
            "show_summary": settings.show_summary if settings else False,
            "show_author": settings.show_author if settings else False,
            "keywords": [
                {
                    **({"name": kw.name} if kw.name else {}),
                    "keyword": kw.keyword,
                    "match_type": kw.match_type,
                    "match_scope": kw.match_scope,
                    "required_terms": [
                        t for t in kw.required_keywords.split(",") if t
                    ]
                    if kw.match_type == "combo"
                    else None,
                    "enabled": kw.enabled,
                }
                for kw in keywords
            ],
            "block_keywords": [
                {
                    **({"name": blk.name} if blk.name else {}),
                    "keyword": blk.keyword,
                    "match_type": blk.match_type,
                    "match_scope": blk.match_scope,
                }
                for blk in blocks
            ],
            "author_rules": [
                {
                    "author": rule.author,
                    "rule_type": rule.rule_type,
                }
                for rule in authors
            ],
        }
