from __future__ import annotations

from typing import Sequence

from app.matcher import find_highlight_spans, format_rule_display
from app.utils import escape_html


def highlight_title(
    title: str,
    matched_rules: Sequence,
    *,
    timeout_seconds: float = 0.05,
) -> str:
    """Highlight matched keywords/regex spans in HTML using <u>...</u> safely."""
    spans = find_highlight_spans(title, matched_rules, timeout_seconds=timeout_seconds)
    if not spans:
        return escape_html(title)

    parts: list[str] = []
    last_end = 0
    for start, end in spans:
        if start > last_end:
            parts.append(escape_html(title[last_end:start]))
        parts.append(f"<u>{escape_html(title[start:end])}</u>")
        last_end = end
    if last_end < len(title):
        parts.append(escape_html(title[last_end:]))
    return "".join(parts)


class MessageFormatter:
    def __init__(self, *, regex_timeout_seconds: float = 0.05) -> None:
        self.regex_timeout_seconds = regex_timeout_seconds

    def render(
        self,
        *,
        title: str,
        link: str,
        matched_rules: Sequence,
        category_name: str,
        author: str = "",
        published_at: str = "",
        summary_preview: str = "",
        extra_labels: Sequence[str] = (),
        show_author: bool = True,
        show_summary: bool = True,
    ) -> str:
        highlighted = highlight_title(
            title,
            matched_rules,
            timeout_seconds=self.regex_timeout_seconds,
        )
        labels = [format_rule_display(rule) for rule in matched_rules]
        labels.extend(extra_labels)
        matched_text = escape_html("  ".join(labels) if labels else "未命中")
        category_text = escape_html(category_name)
        link_text = escape_html(link)

        lines = [
            f'<a href="{link_text}"><b>{highlighted}</b></a>',
            f"⚡️ 命中：{matched_text}",
        ]

        meta_parts = [f"🏷️ 版块：<code>{category_text}</code>"]
        if show_author and author:
            meta_parts.append(f"👤 {escape_html(author)}")
        lines.append("   ".join(meta_parts))

        if published_at and published_at != "未知":
            lines.append(f"🕒 时间：{escape_html(published_at)}")

        if show_summary and summary_preview:
            lines.append(f"📝 {escape_html(summary_preview)}")

        return "\n".join(lines).strip()
