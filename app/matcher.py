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
    name = (getattr(record, "name", "") or "").strip()
    if name:
        return name
    match_type = _infer_match_type(record)
    if match_type == "regex":
        return f"/{record.keyword}/"
    return record.keyword


def _truncate_term(text: str, max_length: int) -> str:
    cleaned = " ".join(text.split())
    if max_length <= 0 or len(cleaned) <= max_length:
        return cleaned
    return cleaned[: max_length - 1].rstrip() + "…"


def _extract_group_terms(match, max_term_length: int) -> list[str]:
    """Extract concise, deduplicated non-empty capturing group matches ordered left-to-right."""
    groups = match.groups()
    if not groups:
        return []

    raw_items: list[tuple[int, int, str]] = []
    for idx in range(1, len(groups) + 1):
        val = match.group(idx)
        if not val:
            continue
        cleaned = " ".join(val.split())
        if not cleaned:
            continue
        start, end = match.span(idx)
        if start < 0 or end <= start:
            continue
        raw_items.append((start, end, cleaned))

    if not raw_items:
        return []

    # Drop redundant nested captures:
    # - if outer is reasonably short (<= max_term_length), drop inner spans contained in outer;
    # - if outer is too long (> max_term_length) and contains a shorter inner span, drop outer.
    kept: list[tuple[int, int, str]] = []
    for i, (s1, e1, t1) in enumerate(raw_items):
        drop = False
        for j, (s2, e2, t2) in enumerate(raw_items):
            if i == j:
                continue
            if s1 == s2 and e1 == e2:
                if j < i:
                    drop = True
                    break
            elif s2 <= s1 and e1 <= e2:
                # i is inside j
                if len(t2) <= max_term_length:
                    drop = True
                    break
            elif s1 <= s2 and e2 <= e1:
                # j is inside i
                if len(t1) > max_term_length and len(t2) <= max_term_length:
                    drop = True
                    break
        if not drop:
            kept.append((s1, e1, t1))

    kept.sort(key=lambda item: (item[0], item[1]))
    result: list[str] = []
    seen: set[str] = set()
    for _, _, text in kept:
        clipped = _truncate_term(text, max_term_length)
        key = clipped.lower()
        if clipped and key not in seen:
            seen.add(key)
            result.append(clipped)
    return result


def extract_regex_matched_terms(
    pattern: str,
    *,
    title: str,
    full_text: str,
    match_scope: str = "all",
    timeout_seconds: float = 0.05,
    max_term_length: int = 24,
) -> list[str]:
    """Extract short human-readable matched text(s) for a regex rule without exposing raw regex."""
    target = title
    match = _regex_search(pattern, title, timeout_seconds)
    if match is None and match_scope != "title" and full_text and full_text != title:
        target = full_text
        match = _regex_search(pattern, full_text, timeout_seconds)
    if match is None:
        return []

    full_match = " ".join((match.group(0) or "").split())
    group_terms = _extract_group_terms(match, max_term_length)

    if not full_match:
        if group_terms:
            return group_terms
        # Fallback for lookahead regexes using non-capturing groups (?:...)
        if "(?:" in pattern and std_re.search(r"\\[1-9]", pattern) is None:
            capturing_pattern = pattern.replace("(?:", "(")
            alt_match = _regex_search(capturing_pattern, target, timeout_seconds)
            if alt_match is not None:
                alt_terms = _extract_group_terms(alt_match, max_term_length)
                if alt_terms:
                    return alt_terms
        return []

    if len(full_match) <= max_term_length:
        return [full_match]
    if group_terms:
        return group_terms
    return [_truncate_term(full_match, max_term_length)]


def extract_matched_labels(
    *,
    title: str,
    full_text: str,
    matched_rules: Sequence,
    extra_labels: Sequence[str] = (),
    timeout_seconds: float = 0.05,
    max_term_length: int = 24,
) -> list[str]:
    """Build concise display labels for matched rules (short matched words for regex rules)."""
    labels: list[str] = []
    seen: set[str] = set()

    def _add(label: str) -> None:
        cleaned = label.strip()
        if not cleaned:
            return
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            labels.append(cleaned)

    for rule in matched_rules:
        if isinstance(rule, str):
            _add(rule)
            continue
        match_type = _infer_match_type(rule)
        if match_type == "regex":
            scope = getattr(rule, "match_scope", "all") or "all"
            terms = extract_regex_matched_terms(
                rule.keyword,
                title=title,
                full_text=full_text,
                match_scope=scope,
                timeout_seconds=timeout_seconds,
                max_term_length=max_term_length,
            )
            if terms:
                for term in terms:
                    _add(term)
            else:
                _add("正则命中")
        else:
            _add(rule.keyword)

    for label in extra_labels:
        _add(label)

    return labels


def format_primary_match_label(
    *,
    title: str,
    full_text: str,
    matched_rules: Sequence,
    extra_labels: Sequence[str] = (),
    timeout_seconds: float = 0.05,
    max_term_length: int = 24,
) -> str:
    """Format the primary match label for notifications (first matched rule wins).

    - Named rule:   '规则名 · 命中词' (or '规则名' if term duplicates name / unavailable)
    - Unnamed rule: '命中词' (no '·' separator)
    - Author only:  '作者:xxx'
    """
    if matched_rules:
        primary = matched_rules[0]
        if isinstance(primary, str):
            return primary.strip()

        rule_name = (getattr(primary, "name", "") or "").strip()
        match_type = _infer_match_type(primary)
        if match_type == "regex":
            scope = getattr(primary, "match_scope", "all") or "all"
            terms = extract_regex_matched_terms(
                primary.keyword,
                title=title,
                full_text=full_text,
                match_scope=scope,
                timeout_seconds=timeout_seconds,
                max_term_length=max_term_length,
            )
            term_text = "、".join(terms)
        else:
            term_text = (getattr(primary, "keyword", "") or "").strip()

        if rule_name:
            if term_text and term_text.lower() != rule_name.lower():
                return f"{rule_name} · {term_text}"
            return rule_name
        if term_text:
            return term_text
        return "正则命中"

    cleaned_extras = [label.strip() for label in extra_labels if label and label.strip()]
    return "、".join(cleaned_extras)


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
