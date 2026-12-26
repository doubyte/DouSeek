from __future__ import annotations

from dataclasses import dataclass

from app.formatter import MessageFormatter, highlight_title


@dataclass
class FakeRule:
    keyword: str
    match_type: str = "plain"
    required_keywords: str = ""
    name: str = ""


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
    # Default compact card (matches original clean style + Telegram link preview)
    msg_default = formatter.render(
        title="出 DMIT Pro",
        link="https://www.nodeseek.com/post-1-1",
        matched_rules=[FakeRule("dmit", "plain", "dmit")],
        category_name="交易",
        author="alice",
        published_at="2026-12-26 10:00:00",
        summary_preview="明盘 200 元",
    )
    assert msg_default == (
        '<a href="https://www.nodeseek.com/post-1-1">出 DMIT Pro</a>\n'
        "⚡️⚡️⚡️ 关键词：dmit\n"
        "🏷️🏷️🏷️ 版 块：<u>交易</u>"
    )
    assert "👤" not in msg_default
    assert "📝" not in msg_default
    assert "🕒" not in msg_default

    # Explicit author + summary enabled
    msg_verbose = formatter.render(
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
    assert "👤 alice" in msg_verbose
    assert "📝 明盘 200 元" in msg_verbose
    assert "🕒" not in msg_verbose


def test_formatter_regex_displays_short_matched_terms_not_raw_regex():
    formatter = MessageFormatter()
    pattern = (
        r"^(?=.*(美国|美西|美东|洛杉矶|西雅图|圣何塞|纽约|芝加哥|达拉斯|硅谷|"
        r"\b(us|usa|lax|sjc|sea|att)\b|at&t|verizon|comcast))"
        r"(?=.*(家宽|原生|住宅|双\s?isp|商宽|\bisp\b|native|residential|at&t|verizon|comcast))"
    )
    msg = formatter.render(
        title="【NQ】EBSSystems Verizon Business 商宽 $4.99",
        link="https://www.nodeseek.com/post-99-1",
        matched_rules=[FakeRule(pattern, "regex", "")],
        category_name="测评",
    )
    assert "⚡️⚡️⚡️ 关键词：Verizon、商宽" in msg
    assert "(?=" not in msg
    assert "comcast" not in msg
    assert "🏷️🏷️🏷️ 版 块：<u>测评</u>" in msg


def test_formatter_named_rule_and_first_match_priority():
    formatter = MessageFormatter()
    rule_isp = FakeRule(
        r"(?<![a-z0-9])(verizon|cox)(?![a-z0-9])",
        "regex",
        "",
        name="北美家宽运营商",
    )
    rule_region = FakeRule(
        r"^(?=.*(美国|virginia))(?=.*(cox|家宽))",
        "regex",
        "",
        name="北美家宽",
    )
    # Named rule -> '规则名 · 命中短词', and first matched rule wins
    msg = formatter.render(
        title="Bartproxies-Virginia-COX",
        link="https://www.nodeseek.com/post-100-1",
        matched_rules=[rule_isp, rule_region],
        category_name="测评",
    )
    assert "⚡️⚡️⚡️ 关键词：北美家宽运营商 · COX" in msg
    assert "北美家宽 ·" not in msg

    # Unnamed rule -> pure matched term without '·'
    rule_unnamed = FakeRule(r"(?<![a-z0-9])(verizon|cox)(?![a-z0-9])", "regex", "", name="")
    msg_unnamed = formatter.render(
        title="Bartproxies-Virginia-COX",
        link="https://www.nodeseek.com/post-100-1",
        matched_rules=[rule_unnamed],
        category_name="测评",
    )
    assert "⚡️⚡️⚡️ 关键词：COX\n" in msg_unnamed
    assert "·" not in msg_unnamed
