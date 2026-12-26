from __future__ import annotations

from dataclasses import dataclass

from app.formatter import MessageFormatter, highlight_title


@dataclass
class FakeRule:
    keyword: str
    match_type: str = "plain"
    required_keywords: str = ""


def test_highlight_title_plain_and_regex_html_safe():
    title = "出 <DMIT> & LAX EB 36.9"
    rules = [
        FakeRule("dmit", "plain", "dmit"),
        FakeRule(r"EB\s+\d+\.\d+", "regex", ""),
    ]
    rendered = highlight_title(title, rules)
    assert "<u>DMIT</u>" in rendered
    assert "<u>EB 36.9</u>" in rendered
    assert "&lt;<u>DMIT</u>&gt;" in rendered
    assert "&amp;" in rendered


def test_formatter_render_card_options():
    formatter = MessageFormatter()
    msg = formatter.render(
        title="出 DMIT Pro",
        link="https://www.nodeseek.com/post-1-1",
        matched_rules=[FakeRule("dmit", "plain", "dmit")],
        category_name="交易",
        author="alice",
        published_at="2026-12-26 10:00:00",
        summary_preview="明盘 200 元",
        show_author=True,
        show_summary=True,
    )
    assert '<a href="https://www.nodeseek.com/post-1-1"><b>出 <u>DMIT</u> Pro</b></a>' in msg
    assert "👤 alice" in msg
    assert "📝 明盘 200 元" in msg
    assert "🕒 时间：2026-12-26 10:00:00" in msg

    msg_minimal = formatter.render(
        title="出 DMIT Pro",
        link="https://www.nodeseek.com/post-1-1",
        matched_rules=[FakeRule("dmit", "plain", "dmit")],
        category_name="交易",
        author="alice",
        published_at="2026-12-26 10:00:00",
        summary_preview="明盘 200 元",
        show_author=False,
        show_summary=False,
    )
    assert "👤" not in msg_minimal
    assert "📝" not in msg_minimal
