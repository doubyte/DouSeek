from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.utils import (
    extract_scope_prefix,
    format_iso_datetime,
    is_in_quiet_hours,
    normalize_quiet_hours,
    parse_interactive_rule_input,
    split_named_rule_input,
    strip_html,
)


def test_quiet_hours_parsing_and_window():
    assert normalize_quiet_hours("01:00-07:00") == "01:00-07:00"
    assert normalize_quiet_hours("23：30～07：00") == "23:30-07:00"
    assert normalize_quiet_hours("25:00-07:00") is None
    assert normalize_quiet_hours("07:00-07:00") is None

    tz = ZoneInfo("Asia/Shanghai")
    # Normal range 01:00-07:00
    assert is_in_quiet_hours("01:00-07:00", "Asia/Shanghai", datetime(2026, 12, 26, 2, 30, tzinfo=tz))
    assert not is_in_quiet_hours("01:00-07:00", "Asia/Shanghai", datetime(2026, 12, 26, 7, 0, tzinfo=tz))

    # Cross-midnight 23:00-07:00
    assert is_in_quiet_hours("23:00-07:00", "Asia/Shanghai", datetime(2026, 12, 26, 23, 30, tzinfo=tz))
    assert is_in_quiet_hours("23:00-07:00", "Asia/Shanghai", datetime(2026, 12, 26, 6, 59, tzinfo=tz))
    assert not is_in_quiet_hours("23:00-07:00", "Asia/Shanghai", datetime(2026, 12, 26, 12, 0, tzinfo=tz))


def test_extract_scope_prefix():
    assert extract_scope_prefix("title:dmit.*eb") == ("title", "dmit.*eb")
    assert extract_scope_prefix("标题:免费鸡") == ("title", "免费鸡")
    assert extract_scope_prefix("all:oracle") == ("all", "oracle")
    assert extract_scope_prefix("dmit") == ("all", "dmit")


def test_parse_interactive_rule_input():
    assert parse_interactive_rule_input("re:dmit.*(36\\.9|eb)") == ("regex", "all", "dmit.*(36\\.9|eb)")
    assert parse_interactive_rule_input("title:re:dmit.*eb") == ("regex", "title", "dmit.*eb")
    assert parse_interactive_rule_input("re:title:dmit.*eb") == ("regex", "title", "dmit.*eb")
    assert parse_interactive_rule_input("正则：^(出|出售).*瓦工") == ("regex", "all", "^(出|出售).*瓦工")
    assert parse_interactive_rule_input("title:dmit + corona") == ("combo", "title", "dmit + corona")
    assert parse_interactive_rule_input("oracle,免费鸡") == ("plain", "all", "oracle,免费鸡")


def test_format_iso_datetime():
    assert format_iso_datetime("2026-12-26T03:20:01.123456+00:00", "Asia/Shanghai") == "2026-12-26 11:20:01"


def test_strip_html_removes_ansi_codes():
    raw = "<p>\x1b[1mIP质量体检报告：\x1b[36m108.7.*.*\x1b[0m</p>"
    assert strip_html(raw) == "IP质量体检报告：108.7.*.*"


def test_split_named_rule_input():
    assert split_named_rule_input("北美家宽运营商 :: verizon|cox") == (
        "北美家宽运营商",
        "verizon|cox",
    )
    assert split_named_rule_input("北美家宽运营商\nverizon|cox") == (
        "北美家宽运营商",
        "verizon|cox",
    )
    assert split_named_rule_input(r"^(?=.*美国)(?=.*家宽)") == ("", r"^(?=.*美国)(?=.*家宽)")
