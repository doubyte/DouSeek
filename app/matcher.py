from __future__ import annotations

import logging
import re as std_re
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable, Sequence

try:
    import regex as re_engine

    SUPPORTS_TIMEOUT = True
except ImportError:  # pragma: no cover - fallback when optional regex pkg unavailable
    re_engine = std_re
    SUPPORTS_TIMEOUT = False

logger = logging.getLogger(__name__)


@lru_cache(maxsize=512)
def compile_regex(pattern: str):
    return re_engine.compile(pattern, re_engine.IGNORECASE)


def validate_regex(pattern: str, max_length: int = 200) -> tuple[bool, str | None]:
    cleaned = pattern.strip()
    if not cleaned:
        return False, "正则表达式不能为空。"
    if len(cleaned) > max_length:
        return False, f"正则表达式过长（当前 {len(cleaned)} 字符，上限 {max_length} 字符）。"
    try:
        compile_regex(cleaned)
    except Exception as exc:
        return False, f"正则表达式语法错误：{exc}"
    return True, None


def _regex_search(pattern: str, text: str, timeout_seconds: float):
    try:
        compiled = compile_regex(pattern)
    except Exception as exc:
        logger.warning("Invalid regex pattern %r skipped: %s", pattern, exc)
        return None
    try:
        if SUPPORTS_TIMEOUT:
            return compiled.search(text, timeout=timeout_seconds)
        return compiled.search(text)
    except TimeoutError:
        logger.warning("Regex pattern %r timed out after %.3fs", pattern, timeout_seconds)
        return None
    except Exception as exc:
        logger.warning("Regex search failed for %r: %s", pattern, exc)
        return None


def _regex_finditer(pattern: str, text: str, timeout_seconds: float):
    try:
        compiled = compile_regex(pattern)
    except Exception:
        return []
    try:
        if SUPPORTS_TIMEOUT:
            return list(compiled.finditer(text, timeout=timeout_seconds))
        return list(compiled.finditer(text))
    except TimeoutError:
        logger.warning("Regex highlight timed out for %r", pattern)
        return []
    except Exception:
        return []


def _required_terms(record) -> list[str]:
    stored_terms = (
        getattr(record, "required_keywords", "")
        or getattr(record, "normalized_keyword", "")
    )
    return [term.strip().lower() for term in stored_terms.split(",") if term.strip()]


def _infer_match_type(record) -> str:
    match_type = getattr(record, "match_type", None)
    if match_type in {"plain", "combo", "regex"}:
        return match_type
    terms = _required_terms(record)
    return "combo" if len(terms) > 1 else "plain"


def _select_text(record, title: str, full_text: str) -> str:
    scope = getattr(record, "match_scope", "all") or "all"
    return title if scope == "title" else full_text


def match_keyword_rules(
    *,
    title: str,
    full_text: str,
    keyword_records: Sequence,
    timeout_seconds: float = 0.05,
) -> list:
    title_lower = title.lower()
    full_lower = full_text.lower()
    matched = []
    for record in keyword_records:
        match_type = _infer_match_type(record)
        scope = getattr(record, "match_scope", "all") or "all"
        if match_type == "regex":
            target = title if scope == "title" else full_text
            if _regex_search(record.keyword, target, timeout_seconds) is not None:
                matched.append(record)
        else:
            target_lower = title_lower if scope == "title" else full_lower
            terms = _required_terms(record)
            if terms and all(term in target_lower for term in terms):
                matched.append(record)
    return matched


def match_block_rules(
    *,
    title: str,
    full_text: str,
    block_records: Sequence,
    timeout_seconds: float = 0.05,
) -> list:
    title_lower = title.lower()
    full_lower = full_text.lower()
    matched = []
    for record in block_records:
        match_type = getattr(record, "match_type", "plain") or "plain"
        scope = getattr(record, "match_scope", "all") or "all"
        if match_type == "regex":
            target = title if scope == "title" else full_text
            if _regex_search(record.keyword, target, timeout_seconds) is not None:
                matched.append(record)
        else:
            target_lower = title_lower if scope == "title" else full_lower
            needle = (record.keyword or "").strip().lower()
            if needle and needle in target_lower:
                matched.append(record)
    return matched


def _merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted((s, e) for s, e in spans if e > s)
    if not ordered:
        return []
    merged: list[tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def find_highlight_spans(
    title: str,
    matched_rules: Sequence,
    timeout_seconds: float = 0.05,
) -> list[tuple[int, int]]:
    """Find merged (start, end) character spans in title for plain, combo, and regex rules."""
    if not title or not matched_rules:
        return []
    spans: list[tuple[int, int]] = []
    for rule in matched_rules:
        if isinstance(rule, str):
            for m in std_re.finditer(std_re.escape(rule), title, std_re.IGNORECASE):
                spans.append(m.span())
            continue

        match_type = _infer_match_type(rule)
        if match_type == "regex":
            for m in _regex_finditer(rule.keyword, title, timeout_seconds):
                spans.append(m.span())
        elif match_type == "combo":
            for term in _required_terms(rule):
                for m in std_re.finditer(std_re.escape(term), title, std_re.IGNORECASE):
                    spans.append(m.span())
        else:
            keyword = getattr(rule, "keyword", "")
            if keyword:
                for m in std_re.finditer(std_re.escape(keyword), title, std_re.IGNORECASE):
                    spans.append(m.span())
    return _merge_spans(spans)


def format_rule_display(record) -> str:
    match_type = _infer_match_type(record)
    if match_type == "regex":
        return f"/{record.keyword}/"
    return record.keyword


@dataclass(slots=True)
class TestEvaluationResult:
    matched_blocks: list
    matched_keywords: list
    would_push: bool
    reason: str


def evaluate_test_text(
    *,
    title: str,
    body: str,
    keyword_records: Sequence,
    block_records: Sequence,
    timeout_seconds: float = 0.05,
) -> TestEvaluationResult:
    full_text = f"{title} {body}".strip() if body else title
    enabled_keywords = [r for r in keyword_records if getattr(r, "enabled", True)]
    matched_blocks = match_block_rules(
        title=title,
        full_text=full_text,
        block_records=block_records,
        timeout_seconds=timeout_seconds,
    )
    matched_keywords = match_keyword_rules(
        title=title,
        full_text=full_text,
        keyword_records=enabled_keywords,
        timeout_seconds=timeout_seconds,
    )
    if matched_blocks:
        return TestEvaluationResult(
            matched_blocks=matched_blocks,
            matched_keywords=matched_keywords,
            would_push=False,
            reason="命中屏蔽规则，不会推送",
        )
    if matched_keywords:
        return TestEvaluationResult(
            matched_blocks=[],
            matched_keywords=matched_keywords,
            would_push=True,
            reason="命中监控规则，将会推送",
        )
    return TestEvaluationResult(
        matched_blocks=[],
        matched_keywords=[],
        would_push=False,
        reason="未命中任何启用规则，不会推送",
    )
