from __future__ import annotations

from dataclasses import dataclass

from app.matcher import (
    SUPPORTS_TIMEOUT,
    evaluate_test_text,
    extract_matched_labels,
    find_highlight_spans,
    match_block_rules,
    match_keyword_rules,
    validate_regex,
)


@dataclass
class FakeKeyword:
    id: int
    keyword: str
    normalized_keyword: str = ""
    required_keywords: str = ""
    match_type: str = "plain"
    match_scope: str = "all"
    enabled: bool = True


@dataclass
class FakeBlock:
    id: int
    keyword: str
    match_type: str = "plain"
    match_scope: str = "all"


def test_validate_regex():
    ok, err = validate_regex(r"dmit.*(36\.9|eb)")
    assert ok and err is None

    ok, err = validate_regex("")
    assert not ok and err

    ok, err = validate_regex("[unclosed")
    assert not ok and "语法错误" in (err or "")

    ok, err = validate_regex("a" * 201, max_length=200)
    assert not ok and "过长" in (err or "")


def test_plain_combo_and_regex_matching():
    rules = [
        FakeKeyword(1, "oracle", "oracle", "oracle", "plain", "all"),
        FakeKeyword(2, "dmit + corona", "corona + dmit", "dmit,corona", "combo", "all"),
        FakeKeyword(3, r"dmit.*(36\.9|eb)", "re:dmit.*(36\\.9|eb)", "", "regex", "title"),
        FakeKeyword(4, r"dmit(?!.*求购)", "re:dmit(?!.*求购)", "", "regex", "title"),
    ]

    matched = match_keyword_rules(
        title="出售 DMIT LAX EB 36.9刀",
        full_text="出售 DMIT LAX EB 36.9刀 续费同价",
        keyword_records=rules,
    )
    assert [r.id for r in matched] == [3, 4]

    # Title-only regex should NOT match if pattern is only in body
    matched_body_only = match_keyword_rules(
        title="出瓦工小鸡",
        full_text="出瓦工小鸡，比不上 DMIT EB 36.9",
        keyword_records=rules,
    )
    assert matched_body_only == []

    # Combo matches across title + body
    matched_combo = match_keyword_rules(
        title="出个 DMIT",
        full_text="出个 DMIT 机房是 Corona",
        keyword_records=rules,
    )
    assert [r.id for r in matched_combo] == [2, 4]


def test_block_plain_and_regex():
    blocks = [
        FakeBlock(1, "求购", "plain", "title"),
        FakeBlock(2, r"收(一台|一个)|蹲一个", "regex", "all"),
    ]
    assert [
        b.id
        for b in match_block_rules(
            title="出 DMIT",
            full_text="出 DMIT 不是求购",
            block_records=blocks,
        )
    ] == []  # title-only block does not match body

    assert [
        b.id
        for b in match_block_rules(
            title="收一台 DMIT",
            full_text="收一台 DMIT",
            block_records=blocks,
        )
    ] == [2]


def test_highlight_spans_merged():
    rules = [
        FakeKeyword(1, "dmit", "dmit", "dmit", "plain"),
        FakeKeyword(2, r"dmit\s+lax", "re:dmit\\s+lax", "", "regex"),
    ]
    title = "出售 DMIT LAX Pro"
    spans = find_highlight_spans(title, rules)
    assert spans == [(3, 11)]
    assert title[3:11] == "DMIT LAX"


def test_evaluate_test_text():
    rules = [
        FakeKeyword(1, r"dmit.*pro", "re:dmit.*pro", "", "regex", "title"),
    ]
    blocks = [FakeBlock(1, r"求购|收", "regex", "title")]

    res_push = evaluate_test_text(
        title="出售 DMIT LAX Pro",
        body="",
        keyword_records=rules,
        block_records=blocks,
    )
    assert res_push.would_push is True
    assert len(res_push.matched_keywords) == 1

    res_block = evaluate_test_text(
        title="求购 DMIT LAX Pro",
        body="",
        keyword_records=rules,
        block_records=blocks,
    )
    assert res_block.would_push is False
    assert len(res_block.matched_blocks) == 1


def test_redos_timeout_protection():
    if not SUPPORTS_TIMEOUT:
        return
    evil = FakeKeyword(1, r"(a+)+b", "re:(a+)+b", "", "regex", "all")
    text = "a" * 35 + "c"
    matched = match_keyword_rules(
        title=text,
        full_text=text,
        keyword_records=[evil],
        timeout_seconds=0.02,
    )
    assert matched == []


def test_extract_matched_labels_for_regex_variants():
    # 1. Lookahead capturing regex (real-world multi-condition rule)
    lookahead = FakeKeyword(
        1,
        r"^(?=.*(美国|verizon|\b(us|lax)\b))(?=.*(家宽|商宽|verizon))",
        "re:lookahead",
        "",
        "regex",
        "title",
    )
    assert extract_matched_labels(
        title="【NQ】EBSSystems Verizon Business 商宽 $4.99",
        full_text="【NQ】EBSSystems Verizon Business 商宽 $4.99",
        matched_rules=[lookahead],
    ) == ["Verizon", "商宽"]

    # Nested capture \b(us|lax)\b should deduplicate cleanly
    assert extract_matched_labels(
        title="LAX 家宽测评",
        full_text="LAX 家宽测评",
        matched_rules=[lookahead],
    ) == ["LAX", "家宽"]

    # 2. Lookahead non-capturing regex (?:...) fallback
    non_cap = FakeKeyword(
        2,
        r"^(?=.*(?:新加坡|sg))(?=.*(?:家宽|原生))",
        "re:noncap",
        "",
        "regex",
        "all",
    )
    assert extract_matched_labels(
        title="新加坡原生IP测速",
        full_text="新加坡原生IP测速",
        matched_rules=[non_cap],
    ) == ["新加坡", "原生"]

    # 3. Long match spanning body should pick short capturing groups instead of whole body
    long_span = FakeKeyword(
        3,
        r"(新加坡|香港).*(家宽|原生)",
        "re:longspan",
        "",
        "regex",
        "all",
    )
    body = "新加坡" + "测试内容" * 30 + "家宽"
    assert extract_matched_labels(
        title="测速帖",
        full_text=body,
        matched_rules=[long_span],
    ) == ["新加坡", "家宽"]
