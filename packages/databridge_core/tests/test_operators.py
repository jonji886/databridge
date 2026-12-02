"""转换算子与规则链。用例移植自 Workbench 的 ``tests/test_transform.py``，
并补充严格布尔与有损转换的行为差异。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from databridge_core.exceptions import RuleConfigError, TransformError
from databridge_core.transform import (
    RULE_CATALOG,
    TransformContext,
    apply_rule,
    run_chain,
    validate_config,
)
from databridge_core.transform import test_rule as simulate_rule


def test_catalog_size_is_stable():
    """算子数量变更必须是有意的：这里锁住 16 个。"""
    assert len(RULE_CATALOG) == 16


def test_currency_parse_handles_symbols_thousands_and_negative():
    ctx = TransformContext()
    assert apply_rule("currency_parse", {"quantize": "0.01"}, "USD 1,000.00", {}, ctx) == Decimal("1000.00")
    assert apply_rule("currency_parse", {}, "¥12,345.67", {}, ctx) == Decimal("12345.67")
    assert apply_rule("currency_parse", {}, "(1,200.00)", {}, ctx) == Decimal("-1200.00")
    assert apply_rule("currency_parse", {"default": "0"}, "", {}, ctx) == Decimal("0.00")


def test_currency_parse_rejects_garbage():
    with pytest.raises(TransformError):
        apply_rule("currency_parse", {}, "abc", {}, TransformContext())


def test_enum_map_case_insensitive_and_unknown_policy():
    config = {"case_insensitive": True, "mapping": {"KA": "KEY_ACCOUNT", "normal": "STANDARD"}}
    ctx = TransformContext()
    assert apply_rule("enum_map", config, "ka", {}, ctx) == "KEY_ACCOUNT"
    assert apply_rule("enum_map", config, "Normal", {}, ctx) == "STANDARD"
    assert apply_rule("enum_map", config, "黑金", {}, ctx) == "黑金"
    with pytest.raises(TransformError):
        apply_rule("enum_map", {**config, "on_unknown": "error"}, "黑金", {}, ctx)


def test_enum_map_default_for_empty():
    assert apply_rule("enum_map", {"mapping": {"A": "X"}, "default": "UNKNOWN"}, "", {}, TransformContext()) == "UNKNOWN"


def test_date_parse_formats_and_invalid():
    assert str(apply_rule("date_parse", {"formats": ["%Y/%m/%d"]}, "2024/02/03", {}, TransformContext())) == "2024-02-03"
    with pytest.raises(TransformError):
        apply_rule("date_parse", {"formats": ["%Y-%m-%d"]}, "2024-13-45", {}, TransformContext())


def test_date_parse_can_be_told_not_to_read_timestamps():
    """10 位编号在默认配置下会被当时间戳，显式关闭后报错。"""
    assert apply_rule("date_parse", {}, "1380000111", {}, TransformContext()) is not None
    with pytest.raises(TransformError):
        apply_rule("date_parse", {"allow_unix_timestamp": False}, "1380000111", {}, TransformContext())


def test_phone_normalize_and_code_normalize():
    ctx = TransformContext()
    assert apply_rule("phone_normalize", {}, "+86 138-0000-1111", {}, ctx) == "13800001111"
    assert apply_rule("phone_normalize", {}, "008613800001111", {}, ctx) == "13800001111"
    assert apply_rule("normalize_code", {"prefix": "C", "width": 6}, "c-12", {}, ctx) == "C000012"
    assert apply_rule("normalize_code", {"prefix": "C", "width": 6}, "CUST000031", {}, ctx) == "C000031"


def test_multi_value_split_and_concat():
    ctx = TransformContext()
    assert apply_rule("multi_value_split", {"separator": "|", "join": " / "}, "红|M|棉", {}, ctx) == "红 / M / 棉"
    assert apply_rule("multi_value_split", {"separator": "|", "index": 1}, "红|M", {}, ctx) == "M"
    row = {"省": "上海", "市": "上海市"}
    assert apply_rule("concat", {"fields": ["省", "市"], "separator": "-"}, None, row, ctx) == "上海-上海市"


def test_expression_rule_sees_row_fields():
    ctx = TransformContext(allowed_fields={"first", "last"})
    out = apply_rule("expression", {"expr": "upper(first) + '.' + upper(last)"}, None, {"first": "a", "last": "b"}, ctx)
    assert out == "A.B"


def test_lookup_only_if_empty_and_fallback():
    ctx = TransformContext(lookups={"ds": {"C1": "KA"}})
    cfg = {"dataset": "ds", "key_field": "code", "value_field": "tier", "only_if_empty": True, "fallback_to_value": True}
    assert apply_rule("lookup", cfg, "", {"code": "C1"}, ctx) == "KA"
    assert apply_rule("lookup", cfg, "VIP", {"code": "C1"}, ctx) == "VIP"
    assert apply_rule("lookup", cfg, "", {"code": "C9"}, ctx) == ""


def test_run_chain_records_versions():
    ctx = TransformContext()
    rules = [
        {"id": "1", "rule_type": "trim", "config": {}, "version": 2},
        {"id": "2", "rule_type": "upper", "config": {}, "version": 1},
    ]
    value, applied = run_chain(" ab ", rules, {}, ctx)
    assert value == "AB"
    assert [a["version"] for a in applied] == [2, 1]
    assert applied[0]["before"] == " ab " and applied[0]["after"] == "ab"


def test_config_validation_errors():
    with pytest.raises(RuleConfigError):
        validate_config("regex_replace", {"pattern": "("})
    with pytest.raises(RuleConfigError):
        validate_config("enum_map", {"mapping": {}})
    with pytest.raises(RuleConfigError):
        validate_config("expression", {"expr": "__import__('os')"})
    with pytest.raises(RuleConfigError):
        validate_config("unknown_rule", {})
    with pytest.raises(RuleConfigError):
        validate_config("lookup", {"dataset": "x"})
    with pytest.raises(RuleConfigError):
        validate_config("concat", {"fields": ["nope"]}, allowed_fields={"a"})


def test_test_rule_reports_per_value_errors():
    results = simulate_rule("currency_parse", {}, ["10.00", "abc"])
    assert results[0]["ok"] and results[1]["ok"] is False
    assert results[1]["error"]


def test_boolean_parse_rejects_unknown_value():
    with pytest.raises(TransformError):
        apply_rule("boolean_parse", {}, "maybe", {}, TransformContext())
    assert apply_rule("boolean_parse", {}, "否", {}, TransformContext()) is False
    assert apply_rule("boolean_parse", {}, "否", {}, TransformContext(allow_unix_timestamp=False)) is False


def test_boolean_parse_strict_mode_rejects_you_wu():
    with pytest.raises(TransformError):
        apply_rule("boolean_parse", {"strict": True}, "有", {}, TransformContext())
