"""整行转换：映射 + 规则链 + 类型强制的组合，以及异常边界。"""

from __future__ import annotations

from decimal import Decimal

from databridge_core.exceptions import CoercionError, DataBridgeError
from databridge_core.transform import TransformContext, transform_row
from databridge_core.types import FieldMapping, FieldSpec


def _target_fields() -> list[FieldSpec]:
    return [
        FieldSpec(name="customer_code", type="string", required=True, max_length=10),
        FieldSpec(name="customer_tier", type="string"),
        FieldSpec(name="phone", type="phone"),
        FieldSpec(name="credit_limit", type="decimal", scale=2),
        FieldSpec(name="is_active", type="boolean"),
        FieldSpec(name="created_date", type="date"),
    ]


def _mappings() -> dict[str, FieldMapping]:
    return {
        "customer_code": FieldMapping("客户编号", "customer_code"),
        "customer_tier": FieldMapping("客户等级", "customer_tier"),
        "phone": FieldMapping("联系电话", "phone"),
        "credit_limit": FieldMapping("信用额度", "credit_limit"),
        "is_active": FieldMapping("是否有效", "is_active"),
        "created_date": FieldMapping("创建日期", "created_date"),
    }


def test_transform_row_happy_path():
    data = {
        "客户编号": "C1",
        "客户等级": "KA",
        "联系电话": "+86 138-0000-1111",
        "信用额度": "¥1,000.00",
        "是否有效": "否",
        "创建日期": "2024-01-01",
    }
    result = transform_row(data, _mappings(), {}, TransformContext(), _target_fields())

    assert result.ok, result.errors
    assert result.values["customer_code"] == "C1"
    assert result.values["phone"] == "+86 138-0000-1111"
    assert result.values["credit_limit"] == Decimal("1000.00")
    assert result.values["is_active"] is False
    assert str(result.values["created_date"]) == "2024-01-01"


def test_transform_row_isolates_only_failing_field():
    data = {"客户编号": "C1", "是否有效": "maybe", "信用额度": "100"}
    result = transform_row(data, _mappings(), {}, TransformContext(), _target_fields())

    assert not result.ok
    assert any("is_active" in e for e in result.errors)
    # 其他字段仍然被转换
    assert result.values["customer_code"] == "C1"
    assert result.values["credit_limit"] == Decimal("100.00")
    assert result.values["is_active"] is None


def test_transform_row_applies_rule_chain_before_coercion():
    rules = {"customer_tier": [{"id": "r1", "rule_type": "upper", "config": {}, "version": 1}]}
    data = {"客户编号": "C1", "客户等级": "ka"}
    result = transform_row(data, _mappings(), rules, TransformContext(), _target_fields())

    assert result.values["customer_tier"] == "KA"
    assert [x["rule_type"] for x in result.lineage] == ["upper"]
    assert result.lineage[0]["target_field"] == "customer_tier"


def test_transform_row_records_lossy_as_warning_not_error():
    data = {"客户编号": "C1", "信用额度": "100.456"}
    result = transform_row(data, _mappings(), {}, TransformContext(), _target_fields())

    assert result.ok, result.errors
    assert result.values["credit_limit"] == Decimal("100.46")
    assert any("有损转换" in w for w in result.warnings)


def test_transform_row_unmapped_field_is_null():
    data = {"客户编号": "C1"}
    result = transform_row(data, _mappings(), {}, TransformContext(), _target_fields())
    assert result.values["customer_tier"] is None
    assert result.ok


def test_transform_row_unknown_exception_is_not_swallowed(monkeypatch):
    """回归 D-04：原实现 ``except (TransformError, Exception)`` 会吞掉编程错误。"""

    def boom(*args, **kwargs):
        raise RuntimeError("programmer error")

    monkeypatch.setattr("databridge_core.transform.chain.run_chain", boom)

    try:
        transform_row({"客户编号": "C1"}, _mappings(), {}, TransformContext(), _target_fields())
    except RuntimeError:
        pass
    else:
        raise AssertionError("RuntimeError 被吞掉了，这正是 D-04 的老问题")


def test_transform_row_legacy_bool_matches_old_behaviour():
    data = {"客户编号": "C1", "是否有效": "false"}
    result = transform_row(data, _mappings(), {}, TransformContext(), _target_fields(), legacy_bool=True)
    assert result.values["is_active"] is True


def test_data_row_errors_are_catchable_as_one_type():
    """调用方应能用一个 except 捕获所有可隔离的行级错误。"""
    data = {"客户编号": "C1", "是否有效": "maybe"}
    result = transform_row(data, _mappings(), {}, TransformContext(), _target_fields())
    assert result.errors
    assert issubclass(CoercionError, DataBridgeError)
