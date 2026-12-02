"""文件级核对：6 个维度、比对口径、脱敏。"""

from __future__ import annotations

from decimal import Decimal

from databridge_core.reconciliation import TargetSpec, norm, reconcile, values_equal
from databridge_core.types import FieldSpec

SPEC = TargetSpec(
    fields=(
        FieldSpec(name="code", type="string"),
        FieldSpec(name="name", type="string"),
        FieldSpec(name="amount", type="decimal"),
    ),
    natural_key=("code",),
)

NOW = "2026-12-02T00:00:00Z"


def check(out, name):
    return next(c for c in out.checks if c["name"] == name)


def test_clean_pair_passes():
    rows = [
        {"code": "C1", "name": "甲", "amount": "100.00"},
        {"code": "C2", "name": "乙", "amount": "200.00"},
    ]
    out = reconcile(rows, rows, SPEC, checked_at=NOW)
    assert out.status == "PASS"
    assert out.differences == []
    assert check(out, "record_count")["status"] == "PASS"
    assert check(out, "field_value")["status"] == "PASS"
    assert check(out, "amount_sum")["status"] == "PASS"


def test_numeric_equality_ignores_formatting():
    """100 / 100.00 / 1e2 在 decimal 字段里必须视为相等。"""
    assert values_equal("decimal", "100", "100.00")
    assert values_equal("decimal", "100.00", Decimal("100"))
    assert values_equal("decimal", "100", 100)
    assert not values_equal("decimal", "100", "100.01")


def test_string_field_keeps_leading_zeros():
    """编码类字段不能做数值归一，00100 与 100 是不同编码。"""
    assert not values_equal("string", "00100", "100")
    assert norm("00100") == "00100"


def test_missing_and_extra_rows():
    expected = [{"code": "C1", "amount": "1"}, {"code": "C2", "amount": "2"}]
    actual = [{"code": "C1", "amount": "1"}, {"code": "C9", "amount": "9"}]
    out = reconcile(expected, actual, SPEC, checked_at=NOW)
    kinds = {(d["dimension"], d["difference_type"]) for d in out.differences}
    assert ("row_count", "MISSING_IN_TARGET") in kinds
    assert ("row_count", "EXTRA_IN_TARGET") in kinds
    assert check(out, "record_count")["details"]["missing"] == 1
    assert check(out, "record_count")["details"]["extra"] == 1


def test_value_mismatch_detected():
    expected = [{"code": "C1", "name": "甲", "amount": "100"}]
    actual = [{"code": "C1", "name": "乙", "amount": "100"}]
    out = reconcile(expected, actual, SPEC, checked_at=NOW)
    assert check(out, "field_value")["status"] == "FAIL"
    assert check(out, "field_value")["details"]["fields_with_mismatch"] == {"name": 1}


def test_amount_sum_difference():
    expected = [{"code": "C1", "amount": "100"}, {"code": "C2", "amount": "200"}]
    actual = [{"code": "C1", "amount": "100"}, {"code": "C2", "amount": "250"}]
    out = reconcile(expected, actual, SPEC, checked_at=NOW)
    amount = check(out, "amount_sum")
    assert amount["status"] == "FAIL"
    assert amount["details"]["fields"][0]["difference"] == "50.00"


def test_amount_sum_skipped_when_no_decimal_fields():
    spec = TargetSpec(fields=(FieldSpec(name="code"),), natural_key=("code",))
    out = reconcile([{"code": "C1"}], [{"code": "C1"}], spec, checked_at=NOW)
    assert check(out, "amount_sum")["status"] == "SKIP"


def test_duplicate_natural_key_in_source():
    expected = [
        {"code": "C1", "amount": "1"},
        {"code": "C1", "amount": "2"},
    ]
    actual = [{"code": "C1", "amount": "2"}]
    out = reconcile(expected, actual, SPEC, checked_at=NOW)
    assert check(out, "uniqueness")["status"] == "FAIL"
    dup = [d for d in out.differences if d["difference_type"] == "DUPLICATE_KEY"]
    assert dup and dup[0]["severity"] == "WARN"


def test_duplicate_in_target_is_counted_once():
    actual = [{"code": "C1", "amount": "1"}, {"code": "C1", "amount": "2"}]
    out = reconcile([{"code": "C1", "amount": "1"}], actual, SPEC, checked_at=NOW)
    assert check(out, "uniqueness")["status"] == "FAIL"
    assert check(out, "record_count")["details"]["actual_keys"] == 1


def test_blank_natural_key():
    expected = [{"code": "", "amount": "1"}]
    out = reconcile(expected, [{"code": "", "amount": "1"}], SPEC, checked_at=NOW)
    assert check(out, "primary_key")["status"] == "FAIL"


def test_relationship_with_injected_lookup():
    spec = TargetSpec(
        fields=(FieldSpec(name="code"), FieldSpec(name="city")),
        natural_key=("code",),
    )
    expected = [{"code": "C1", "city": "上海"}, {"code": "C2", "city": "火星"}]
    actual = [{"code": "C1", "city": "上海"}, {"code": "C2", "city": "火星"}]
    out = reconcile(expected, actual, spec, lookups={"city": {"上海", "北京"}}, checked_at=NOW)
    assert check(out, "relationship")["status"] == "FAIL"
    assert check(out, "relationship")["actual"] == 1


def test_relationship_skipped_without_lookups():
    out = reconcile([{"code": "C1"}], [{"code": "C1"}], SPEC, checked_at=NOW)
    assert check(out, "relationship")["status"] == "SKIP"


def test_unparseable_value_in_numeric_field_is_type_mismatch():
    spec = TargetSpec(
        fields=(FieldSpec(name="code"), FieldSpec(name="amount", type="decimal")),
        natural_key=("code",),
    )
    out = reconcile([{"code": "C1", "amount": "abc"}], [{"code": "C1", "amount": "abc"}], spec, checked_at=NOW)
    details = check(out, "field_value")["details"]
    assert details["type_mismatches"] == 1


def test_pii_masked_in_differences():
    spec = TargetSpec(
        fields=(FieldSpec(name="code"), FieldSpec(name="phone", pii=True)),
        natural_key=("code",),
    )
    out = reconcile(
        [{"code": "C1", "phone": "13800001111"}],
        [{"code": "C1", "phone": "13900002222"}],
        spec,
        checked_at=NOW,
    )
    blob = str(out.differences)
    assert "13800001111" not in blob
    assert "13900002222" not in blob


def test_differences_truncated_but_counted():
    expected = [{"code": f"C{i}", "amount": "1"} for i in range(100)]
    out = reconcile(expected, [], SPEC, max_differences=10, checked_at=NOW)
    # 100 个缺失行 + 1 个金额汇总差额（预期 100，实际 0）
    assert out.summary["differences"] == 101
    assert len(out.differences) == 10
    assert out.summary["truncated"] is True


def test_summary_counts():
    rows = [{"code": "C1", "amount": "1"}]
    out = reconcile(rows, rows, SPEC, checked_at=NOW)
    s = out.summary
    assert s["expected_rows"] == 1
    assert s["actual_rows"] == 1
    assert s["compared_rows"] == 1
    assert s["check_count"] == 6


def test_checked_at_is_the_reproducible_seam():
    rows = [{"code": "C1", "amount": "1"}]
    a = reconcile(rows, rows, SPEC, checked_at="FIXED")
    b = reconcile(rows, rows, SPEC, checked_at="FIXED")
    assert a.as_dict() == b.as_dict()
