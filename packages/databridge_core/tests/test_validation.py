"""质量校验：8 类规则、数量恒等式、错误处理。"""

from __future__ import annotations

import pytest

from databridge_core.exceptions import RuleConfigError
from databridge_core.validation import (
    VALIDATION_TYPES,
    ValidationRuleSpec,
    build_unique_counts,
    identity_check,
    prepare_rules,
    validate_rule_config,
    validate_rows,
    validate_stream,
)


def R(code, rtype, fields, **cfg):
    return ValidationRuleSpec(code=code, rule_type=rtype, target_fields=tuple(fields), config=cfg)


ROWS = [
    (1, {"code": "C1", "name": "甲公司", "amount": "100", "status": "ACTIVE", "phone": "13800001111"}),
    (2, {"code": "C1", "name": "", "amount": "-5", "status": "UNKNOWN", "phone": "1380000"}),
    (3, {"code": "C3", "name": "丙公司", "amount": "0", "status": "ACTIVE", "phone": "13800003333"}),
]


def run(rules, rows=ROWS, **kw):
    return validate_rows(rows, rules, **kw)


def test_eight_rule_types_available():
    assert set(VALIDATION_TYPES) == {"required", "unique", "regex", "range", "enum", "cross_field", "lookup", "expression"}


def test_required():
    out = run([R("REQ", "required", ["name"])])
    assert out.failed == 1
    assert out.failures[0].row_index == 2
    assert "不能为空" in out.failures[0].message


def test_unique_flags_every_occurrence():
    """重复的两行都要报，不能只报后出现的那个。"""
    out = run([R("UNQ", "unique", ["code"])])
    assert out.failed == 2
    assert {f.row_index for f in out.failures} == {1, 2}


def test_regex():
    out = run([R("FMT", "regex", ["phone"], pattern=r"1[3-9]\d{9}")])
    assert out.failed == 1
    assert out.failures[0].row_index == 2


def test_range_min_only():
    out = run([R("RNG", "range", ["amount"], min=0)])
    assert out.failed == 1
    assert out.failures[0].row_index == 2


def test_range_rejects_non_numeric():
    rows = [(1, {"amount": "abc"})]
    out = run([R("RNG", "range", ["amount"], min=0)], rows=rows)
    assert out.failed == 1
    assert "不是数字" in out.failures[0].message


def test_enum():
    out = run([R("ENM", "enum", ["status"], allowed=["ACTIVE", "INACTIVE"])])
    assert out.failed == 1
    assert out.failures[0].row_index == 2


def test_cross_field():
    out = run([R("XFD", "cross_field", ["amount", "status"], expression="Decimal(amount) >= 0")])
    assert out.failed == 1
    assert out.failures[0].row_index == 2


def test_cross_field_skips_row_with_empty_participant():
    """参与字段为空时不判，交给 required，避免误报。"""
    rows = [(1, {"amount": "", "status": "ACTIVE"})]
    out = run([R("XFD", "cross_field", ["amount", "status"], expression="Decimal(amount) >= 0")], rows=rows)
    assert out.failed == 0


def test_lookup_with_injected_dataset():
    rows = [(1, {"city": "上海"}), (2, {"city": "火星"})]
    out = run([R("FK", "lookup", ["city"], dataset="cities", ref_column="name")], rows=rows, lookups={"cities": {"上海", "北京"}})
    assert out.failed == 1
    assert out.failures[0].row_index == 2


def test_lookup_skipped_when_dataset_missing():
    """调用方没提供数据集时跳过，而不是把每一行都判失败。"""
    rows = [(1, {"city": "火星"})]
    out = run([R("FK", "lookup", ["city"], dataset="cities")], rows=rows)
    assert out.failed == 0


def test_expression_rule():
    # amount 分别为 100 / -5 / 0，只有 -5 不满足 >= 0
    out = run([R("EXP", "expression", ["amount"], expression="Decimal(amount) >= 0")])
    assert out.failed == 1
    assert out.failures[0].row_index == 2


def test_warning_severity_does_not_quarantine():
    rule = ValidationRuleSpec(
        code="WARN", rule_type="enum", target_fields=("status",),
        config={"allowed": ["ACTIVE"]}, severity="WARNING",
    )
    out = run([rule])
    assert out.failed == 1
    assert out.quarantined == 0
    assert out.failures[0].quarantined is False


def test_multiple_rules_on_one_row_all_reported():
    out = run([R("REQ", "required", ["name"]), R("ENM", "enum", ["status"], allowed=["ACTIVE"])])
    assert out.failed == 1
    assert out.failures_by_rule == {"REQ": 1, "ENM": 1}


def test_identity_holds():
    out = run([R("REQ", "required", ["name"])])
    ok, diff = identity_check(out)
    assert ok and diff == 0
    assert out.total == out.passed + out.failed


def test_failure_details_are_masked():
    """手机号不合规时，失败详情里的号码必须脱敏。"""
    rows = [(1, {"phone": "1380000777"})]
    out = run([R("FMT", "regex", ["phone"], pattern=r"^1[3-9]\d{9}$")], rows=rows)
    assert out.failed == 1
    shown = str(out.failures[0].details["value"])
    assert "1380000777" not in shown
    assert "*" in shown


def test_config_errors_are_raised_before_running():
    with pytest.raises(RuleConfigError):
        prepare_rules([R("X", "regex", ["a"], pattern="(")])
    with pytest.raises(RuleConfigError):
        prepare_rules([R("X", "range", ["a"])])
    with pytest.raises(RuleConfigError):
        prepare_rules([R("X", "enum", ["a"], allowed=[])])
    with pytest.raises(RuleConfigError):
        prepare_rules([R("X", "unknown", ["a"])])
    with pytest.raises(RuleConfigError):
        prepare_rules([R("X", "unique", ["a", "b"])])
    with pytest.raises(RuleConfigError):
        prepare_rules([])


def test_range_min_greater_than_max_rejected():
    with pytest.raises(RuleConfigError):
        validate_rule_config("range", {"min": 10, "max": 1}, ["a"])


def test_expression_injection_rejected():
    with pytest.raises(RuleConfigError):
        validate_rule_config("expression", {"expression": "__import__('os')"}, ["a"], {"a"})


def test_unknown_field_rejected():
    with pytest.raises(RuleConfigError):
        validate_rule_config("required", {}, ["nope"], {"a"})


def test_generator_rows_rejected_for_unique():
    """unique 需要全量分布，流式迭代器无法保证——宁可早失败。"""
    gen = ((i, {"code": f"C{i}"}) for i in range(3))
    with pytest.raises(TypeError):
        validate_rows(gen, [R("UNQ", "unique", ["code"])])


def test_validate_stream_with_precomputed_counts():
    counts = {"UNQ": build_unique_counts(ROWS, [R("UNQ", "unique", ["code"])])["UNQ"]}
    out = validate_stream(iter(ROWS), [R("UNQ", "unique", ["code"])], unique_counts=counts)
    assert out.total == 3
    assert out.failed == 2


def test_validate_stream_requires_counts_for_unique():
    with pytest.raises(RuleConfigError):
        validate_stream(iter(ROWS), [R("UNQ", "unique", ["code"])])


def test_max_failures_truncates_details_but_keeps_counts():
    rows = [(i, {"name": ""}) for i in range(50)]
    out = validate_rows(rows, [R("REQ", "required", ["name"])], max_failures=5)
    assert out.failed == 50
    assert len(out.failures) == 5
    assert out.failures_truncated == 45
    assert out.failures_by_rule["REQ"] == 50


def test_empty_rows():
    out = validate_rows([], [R("REQ", "required", ["a"])])
    assert out.total == 0 and out.failed == 0


def test_foreign_key_alias_still_works():
    """Workbench 用的是 foreign_key，core 内部归一到 lookup。"""
    rows = [(1, {"city": "火星"})]
    out = run([R("FK", "foreign_key", ["city"], ref_table="cities", ref_column="name")], rows=rows, lookups={"cities": {"上海"}})
    assert out.failed == 1
