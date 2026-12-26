from __future__ import annotations

from typing import Sequence

from app.matcher import find_highlight_spans, format_primary_match_label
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
        matched_labels: Sequence[str] | None = None,
        full_text: str = "",
        show_author: bool = False,
        show_summary: bool = False,
    ) -> str:
        if matched_labels is not None:
            matched_raw = "、".join(label.strip() for label in matched_labels if label and label.strip())
        else:
            matched_raw = format_primary_match_label(
                title=title,
                full_text=full_text or title,
                matched_rules=matched_rules,
                extra_labels=extra_labels,
                timeout_seconds=self.regex_timeout_seconds,
            )
        title_text = escape_html(title)
        link_text = escape_html(link)
        category_text = escape_html(category_name)

        lines = [f'<a href="{link_text}">{title_text}</a>']
        if matched_raw:
            matched_text = escape_html(matched_raw)
            lines.append(f"⚡️⚡️⚡️ 关键词：{matched_text}")

        meta_parts = [f"🏷️🏷️🏷️ 版 块：<u>{category_text}</u>"]
        if show_author and author:
            meta_parts.append(f"👤 {escape_html(author)}")
        lines.append("   ".join(meta_parts))

        if show_summary and summary_preview:
            lines.append(f"📝 {escape_html(summary_preview)}")

        return "\n".join(lines).strip()
