"""类型强制：严格布尔、整数不截断、金额认千分位。

这些用例对应审计报告的 D-01 / D-02 / D-03，是 Workbench 现有实现会失败的地方。
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from databridge_core.exceptions import CoercionError, LossyConversionError, TransformError
from databridge_core.transform import coerce_value
from databridge_core.types import FieldSpec


def _field(type_: str, **kw) -> FieldSpec:
    return FieldSpec(name="f", type=type_, **kw)


# --------------------------------------------------------------------------- #
# D-01 布尔：原实现 bool("false") == True
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw", ["true", "1", "yes", "y", "是", "TRUE", " Yes "])
def test_boolean_true_tokens(raw):
    assert coerce_value(_field("boolean"), raw).value is True


@pytest.mark.parametrize("raw", ["false", "0", "no", "n", "否", "FALSE", " No "])
def test_boolean_false_tokens(raw):
    assert coerce_value(_field("boolean"), raw).value is False


@pytest.mark.parametrize("raw", ["maybe", "待定", "2", "-1", "Y/N"])
def test_boolean_unknown_is_rejected_not_truthy(raw):
    """关键回归：任何模糊值都必须报错，绝不能被当成 True。"""
    with pytest.raises(CoercionError):
        coerce_value(_field("boolean"), raw)


def test_boolean_accepts_native_types():
    assert coerce_value(_field("boolean"), True).value is True
    assert coerce_value(_field("boolean"), False).value is False
    assert coerce_value(_field("boolean"), 1).value is True
    assert coerce_value(_field("boolean"), 0).value is False


def test_boolean_empty_is_none():
    assert coerce_value(_field("boolean"), "").value is None
    assert coerce_value(_field("boolean"), None).value is None


def test_legacy_bool_reproduces_the_old_bug():
    """兼容开关必须真的复刻旧行为，否则 Workbench 会静默改变结果。"""
    assert coerce_value(_field("boolean"), "false", legacy_bool=True).value is True
    assert coerce_value(_field("boolean"), "0", legacy_bool=True).value is True
    assert coerce_value(_field("boolean"), "否", legacy_bool=True).value is True


# --------------------------------------------------------------------------- #
# D-02 整数：原实现 int(Decimal("2.7")) == 2
# --------------------------------------------------------------------------- #
def test_integer_accepts_exact_values():
    assert coerce_value(_field("integer"), "42").value == 42
    assert coerce_value(_field("integer"), "-7").value == -7
    assert coerce_value(_field("integer"), "10.0").value == 10
    assert coerce_value(_field("integer"), Decimal("10.00")).value == 10
    assert coerce_value(_field("integer"), 42).value == 42


@pytest.mark.parametrize("raw", ["2.7", "-3.99", "0.1", Decimal("1.5")])
def test_integer_rejects_fractional_by_default(raw):
    with pytest.raises(LossyConversionError):
        coerce_value(_field("integer"), raw)


def test_integer_lossy_can_be_allowed_and_is_recorded():
    result = coerce_value(_field("integer"), "2.7", on_lossy="allow")
    assert result.value == 2
    assert result.lossy is True
    assert "2.7" in result.note


def test_integer_garbage_still_errors():
    with pytest.raises(CoercionError):
        coerce_value(_field("integer"), "abc")


# --------------------------------------------------------------------------- #
# D-03 金额：原实现 Decimal("1,000.00") 直接报错
# --------------------------------------------------------------------------- #
def test_decimal_accepts_thousands_separator():
    assert coerce_value(_field("decimal"), "1,000.00").value == Decimal("1000.00")


def test_decimal_accepts_currency_symbol_and_negative_parens():
    assert coerce_value(_field("decimal"), "¥12,345.67").value == Decimal("12345.67")
    assert coerce_value(_field("decimal"), "(1,200.00)").value == Decimal("-1200.00")
    assert coerce_value(_field("decimal"), "USD 2,000.00").value == Decimal("2000.00")


def test_decimal_accepts_quantity_unit():
    assert coerce_value(_field("decimal"), "12.5万").value == Decimal("125000.00")


def test_decimal_quantizes_to_scale():
    assert coerce_value(_field("decimal", scale=2), "100.456").value == Decimal("100.46")


# --------------------------------------------------------------------------- #
# 金额按 scale 量化属于字段定义，不算失败，但要留痕
# --------------------------------------------------------------------------- #
def test_decimal_quantization_is_recorded_not_rejected():
    """1000.005 量化到 2 位会改变值：允许，但 lossy 必须为 True。"""
    result = coerce_value(_field("decimal", scale=2), "1000.005")
    assert result.value == Decimal("1000.00")
    assert result.lossy is True
    assert "1000.005" in result.note


def test_decimal_exact_value_is_not_lossy():
    result = coerce_value(_field("decimal", scale=2), "1000.00")
    assert result.lossy is False


def test_decimal_garbage_errors():
    with pytest.raises(CoercionError):
        coerce_value(_field("decimal"), "abc")


# --------------------------------------------------------------------------- #
# 字符串 / 长度 / 日期
# --------------------------------------------------------------------------- #
def test_string_max_length_enforced():
    with pytest.raises(TransformError):
        coerce_value(_field("string", max_length=3), "abcd")
    assert coerce_value(_field("string", max_length=4), "abcd").value == "abcd"


def test_string_values_are_stripped():
    assert coerce_value(_field("string"), "  x  ").value == "x"
    assert coerce_value(_field("string"), "   ").value is None


def test_date_parses_multiple_formats():
    assert str(coerce_value(_field("date"), "2024/02/03").value) == "2024-02-03"
    assert str(coerce_value(_field("date"), "2024-02-03").value) == "2024-02-03"


def test_date_does_not_misread_10_digit_code_as_timestamp():
    """coerce 路径必须关闭 Unix 时间戳：1380000111 是编号不是日期。"""
    with pytest.raises(TransformError):
        coerce_value(_field("date"), "1380000111")


def test_on_lossy_rejects_unknown_mode():
    with pytest.raises(ValueError):
        coerce_value(_field("integer"), "1", on_lossy="whatever")
