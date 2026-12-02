"""核对的公共构件：归一化、差异收集、类型判定、规则符合性。

这些原本散在 Workbench ``services/reconciliation.py`` 的 625 行主函数里，
现在抽成可复用的纯件。Workbench 的 12 维度核对与 core 的文件级核对共用同一套。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Mapping

from ..security.pii import is_pii_field, jsonable, mask_value

# 12 个维度（Workbench 全量核对用；文件级只实现其中 6 个）
DIMENSIONS: list[tuple[str, str]] = [
    ("row_count", "目标行数"),
    ("identity_accounting", "计数恒等式"),
    ("primary_key_completeness", "自然键完整性"),
    ("unexpected_rows", "非预期目标行"),
    ("duplicate_natural_key", "自然键唯一性"),
    ("required_field_null", "必填字段空值"),
    ("type_conformance", "字段类型一致性"),
    ("field_value", "字段值一致性"),
    ("transform_rule_compliance", "转换规则符合性"),
    ("amount_reconciliation", "金额汇总"),
    ("relationship_integrity", "引用完整性"),
    ("lineage_traceability", "溯源可追溯性"),
]

DIFFERENCE_TYPES = (
    "MISSING_IN_TARGET",
    "EXTRA_IN_TARGET",
    "VALUE_MISMATCH",
    "TYPE_MISMATCH",
    "DUPLICATE_KEY",
    "NULL_VIOLATION",
    "ORPHAN_REFERENCE",
    "COUNT_MISMATCH",
)

TYPE_EXPECT: dict[str, tuple[type, ...]] = {
    "decimal": (Decimal, int, float),
    "int": (int,),
    "integer": (int,),
    "bigint": (int,),
    "date": (date,),
    "datetime": (datetime,),
    "timestamp": (datetime,),
    "bool": (bool,),
    "boolean": (bool,),
    "text": (str,),
    "string": (str,),
}


def norm(value: Any) -> str:
    """归一化成可比较的字符串。

    这是核对口径的唯一来源——比对两侧都必须走这里，否则 "100" 与 "100.00"
    会被判成不一致。
    """
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def masked(field: str, value: Any) -> Any:
    if value is None:
        return None
    if is_pii_field(field):
        return mask_value(field, value)
    return jsonable(value)


def natural_key_of(values: Mapping[str, Any], key_fields: tuple[str, ...]) -> str:
    return "|".join(norm(values.get(k)) for k in key_fields)


def type_ok(field_type: str, value: Any) -> bool:
    """Python 类型检查。用于**数据库读出**的值（Decimal/date/bool 都是原生对象）。"""
    if value is None:
        return True
    allowed = TYPE_EXPECT.get((field_type or "text").lower())
    if not allowed:
        return True
    if isinstance(value, bool) and bool not in allowed:
        return False
    return isinstance(value, allowed)


def value_conforms(field_type: str, value: Any) -> bool:
    """语义检查：这个值能否被声明类型接受。

    文件级核对必须用这个而不是 ``type_ok``——从 CSV/Excel 读出来的**永远是字符串**，
    用 Python 类型判断会把每个 decimal 字段都报成 "声明 decimal 实际 str"。
    这里问的是"能不能解析成该类型"。
    """
    if blank(value):
        return True
    if value is None:
        return True
    ftype = (field_type or "text").lower()

    if ftype in ("decimal", "int", "integer", "bigint"):
        from ..transform.numbers import parse_decimal

        d = parse_decimal(value)
        if d is None:
            return False
        if ftype != "decimal" and d != d.to_integral_value():
            return False
        return True
    if ftype in ("date", "datetime", "timestamp"):
        from ..dates import is_date, is_datetime

        text = str(value).strip()
        return is_datetime(text) if ftype in ("datetime", "timestamp") else (is_date(text) or is_datetime(text))
    if ftype in ("bool", "boolean"):
        from ..transform.expression import to_bool

        return to_bool(value, extended=True) is not None
    return True


def values_equal(field_type: str, left: Any, right: Any) -> bool:
    """比对两个值是否相等，按字段类型决定口径。

    - 数值字段：按 Decimal 数值比，``100`` == ``100.00`` == ``1e2``
    - 其他字段：按 ``norm`` 字符串比（保留前导零等编码特征）

    这一步很关键：不按类型区分的话，从文件读到的 ``"100"`` 与重算出的
    ``Decimal("100.00")`` 会被判成不一致，核对结果全是假阳性。
    """
    if (field_type or "").lower() in ("decimal", "int", "integer", "bigint"):
        from ..transform.numbers import parse_decimal

        a, b = parse_decimal(left), parse_decimal(right)
        if a is not None and b is not None:
            return a == b
    return norm(left) == norm(right)


def rule_violation(rule: Mapping[str, Any], field: str, value: Any) -> str | None:
    """返回违规原因；None 表示符合。只校验"规则声明的输出形状"，不重算值。"""
    if value is None:
        return None
    rtype = rule.get("rule_type")
    config = rule.get("config") or {}

    if rtype == "enum_map":
        allowed = {str(v) for v in (config.get("mapping") or {}).values()}
        if config.get("default") is not None:
            allowed.add(str(config["default"]))
        if allowed and str(value) not in allowed:
            return f"枚举映射输出 {value!r} 不在允许集合 {sorted(allowed)[:8]}"
    elif rtype == "date_parse":
        if not isinstance(value, (date, datetime)):
            return f"日期解析输出不是日期类型（{type(value).__name__}）"
    elif rtype in ("number_parse", "currency_parse"):
        if not isinstance(value, (Decimal, int, float)) or isinstance(value, bool):
            return f"数值解析输出不是数值类型（{type(value).__name__}）"
    elif rtype == "boolean_parse":
        if not isinstance(value, bool):
            return f"布尔解析输出不是布尔类型（{type(value).__name__}）"
    elif rtype == "phone_normalize":
        import re

        digits = re.sub(r"\D", "", str(value))
        if not (6 <= len(digits) <= 15):
            return f"手机号标准化输出位数异常（{len(digits)}）"
    elif rtype in ("upper", "lower") and isinstance(value, str):
        expected = value.upper() if rtype == "upper" else value.lower()
        if value != expected:
            return f"{rtype} 规则未被应用"
    return None


def make_check(
    name: str,
    label: str,
    *,
    status: str,
    expected: Any,
    actual: Any,
    difference: Any,
    error_count: int,
    details: Mapping[str, Any],
    checked_at: str,
) -> dict[str, Any]:
    return {
        "name": name,
        "label": label,
        "status": status,
        "expected": jsonable(expected),
        "actual": jsonable(actual),
        "difference": jsonable(difference),
        "error_count": int(error_count),
        "details": jsonable(dict(details)),
        "checked_at": checked_at,
    }


class Collector:
    """按维度收集差异，超过上限只计数不存储，避免一次核对把内存写爆。"""

    def __init__(self, max_differences: int = 500) -> None:
        self.items: list[dict[str, Any]] = []
        self.total = 0
        self.truncated = False
        self.max_differences = max_differences

    def add(
        self,
        dimension: str,
        difference_type: str,
        *,
        severity: str = "ERROR",
        source_ref: Mapping[str, Any] | None = None,
        target_ref: Mapping[str, Any] | None = None,
        expected: Any = None,
        actual: Any = None,
        detail: str = "",
    ) -> None:
        if difference_type not in DIFFERENCE_TYPES:
            raise ValueError(f"未知差异类型: {difference_type}")
        self.total += 1
        if len(self.items) >= self.max_differences:
            self.truncated = True
            return
        self.items.append(
            {
                "dimension": dimension,
                "difference_type": difference_type,
                "severity": severity,
                "source_ref": jsonable(dict(source_ref or {})),
                "target_ref": jsonable(dict(target_ref or {})),
                "expected": {"value": jsonable(expected)},
                "actual": {"value": jsonable(actual)},
                "detail": detail[:1000],
            }
        )


__all__ = [
    "DIMENSIONS",
    "DIFFERENCE_TYPES",
    "TYPE_EXPECT",
    "norm",
    "blank",
    "masked",
    "natural_key_of",
    "type_ok",
    "value_conforms",
    "values_equal",
    "rule_violation",
    "make_check",
    "Collector",
]
