from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.db import Database


async def test_db_keywords_regex_targets_and_cleanup(tmp_path: Path):
    db = Database(tmp_path / "bot.db")
    await db.init()

    user = await db.ensure_user_profile(
        tg_user_id=1001,
        chat_id=1001,
        username="u1",
        first_name="User1",
        chat_title="User1",
        chat_type="private",
    )

    # Add plain, combo, and regex keywords (even with same text, regex uses re: prefix)
    ok1, kw1 = await db.add_keyword(1001, "dmit", match_type="plain", match_scope="all")
    ok2, kw2 = await db.add_keyword(1001, "dmit", match_type="regex", match_scope="title")
    ok3, kw3 = await db.add_keyword(
        1001, "dmit + eb", required_terms=["dmit", "eb"], match_type="combo", match_scope="title"
    )
    assert ok1 and ok2 and ok3
    assert kw1 and kw2 and kw3
    assert kw2.match_type == "regex" and kw2.match_scope == "title"

    # Toggle scope & enabled
    assert await db.toggle_keyword_scope(1001, kw1.id) == "title"
    assert await db.toggle_keyword_enabled(1001, kw1.id) is False

    # Block keyword scope toggle
    ok_blk, blk = await db.add_block_keyword(1001, r"求购|收", match_type="regex", match_scope="all")
    assert ok_blk and blk is not None
    assert await db.toggle_block_scope(1001, blk.id) == "title"
    assert await db.toggle_block_scope(1001, blk.id) == "all"

    # Target disable & re-enable via add_target
    targets = await db.list_targets_by_tg_user(1001)
    assert len(targets) == 1 and targets[0].enabled is True
    await db.set_target_enabled(user.id, targets[0].id, False)
    status = await db.add_target_by_tg_user(1001, 1001, chat_title="User1", chat_type="private")
    assert status == "reenabled"
    targets = await db.list_targets_by_tg_user(1001)
    assert targets[0].enabled is True

    # Batch dedup & cleanup
    await db.mark_delivered(
        user.id, "k1", title="t1", link="l1", category_slug="trade", matched_keywords=["dmit"]
    )
    await db.mark_delivered(
        user.id, "k2", title="t2", link="l2", category_slug="trade", matched_keywords=["dmit"]
    )
    delivered = await db.get_delivered_keys(user.id, ["k1", "k2", "k3"])
    assert delivered == {"k1", "k2"}

    # Backdate k1 to 40 days ago and cleanup >30 days
    old_iso = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    async with db._lock:
        conn = await db._ensure_conn()
        await conn.execute(
            "UPDATE delivery_history SET delivered_at = ? WHERE item_key = 'k1'",
            (old_iso,),
        )
        await conn.commit()

    deleted = await db.cleanup_delivery_history(30)
    assert deleted == 1
    assert await db.get_delivered_keys(user.id, ["k1", "k2"]) == {"k2"}

    # Export snapshot
    exported = await db.export_user_config(1001)
    assert exported["version"] == 2
    assert len(exported["keywords"]) == 3

    await db.close()
