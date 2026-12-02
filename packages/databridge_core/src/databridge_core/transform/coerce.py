"""类型强制转换。

这是修复三个真实缺陷的地方：

1. **布尔**：原 ``bool(value)`` 让 ``"false"``/``"0"``/``"否"`` 全部变成 True。
   现在走 ``to_bool`` 严格词表，无法判定即报错并隔离该行。
2. **整数**：原 ``int(Decimal("2.7"))`` 静默截断成 2。现在默认拒绝非整数值，
   只有显式 ``on_lossy="allow"`` 才截断，且仍然记录 ``lossy=True``。
3. **金额**：原 ``Decimal(str(v))`` 不认千分位，导致 "1,000.00" 在有无转换
   规则时结果不同。现在统一走 ``parse_decimal``。

``legacy_bool=True`` 复刻旧行为，仅供 Workbench 兼容层使用；新代码不要用。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from ..dates import parse_date
from ..exceptions import CoercionError, LossyConversionError, TransformError
from ..types import CoercedValue, FieldSpec
from .expression import to_bool
from .numbers import parse_decimal

ON_LOSSY_CHOICES = ("error", "warn", "allow")


def coerce_value(
    field: FieldSpec,
    value: Any,
    *,
    on_lossy: str = "error",
    legacy_bool: bool = False,
) -> CoercedValue:
    """把值强制成字段声明类型。

    ``on_lossy``:
        - ``"error"``（默认）：有损转换抛 ``LossyConversionError``，该行被隔离
        - ``"warn"``：允许转换，但返回 ``lossy=True`` 供调用方记录
        - ``"allow"``：允许转换，静默（仍然返回 ``lossy=True``）
    """
    if on_lossy not in ON_LOSSY_CHOICES:
        raise ValueError(f"on_lossy 必须是 {ON_LOSSY_CHOICES} 之一")

    name = field.name
    if value is None:
        return CoercedValue(None)
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return CoercedValue(None)

    ftype = field.type or "string"

    if ftype in ("string", "phone", "email", "enum"):
        text = str(value)
        if field.max_length and len(text) > field.max_length:
            raise TransformError(
                f"{name} 长度 {len(text)} 超过上限 {field.max_length}",
                hint="先截断或用 regex_replace 去掉多余内容，或放宽字段 max_length",
            )
        return CoercedValue(text)

    if ftype == "integer":
        return _coerce_int(name, value, on_lossy)

    if ftype == "decimal":
        return _coerce_decimal(name, field, value, on_lossy)

    if ftype == "date":
        parsed = parse_date(value, allow_unix_timestamp=False)
        if parsed is None:
            return CoercedValue(None)
        return CoercedValue(parsed.date() if isinstance(parsed, datetime) else parsed)

    if ftype == "datetime":
        parsed = parse_date(value, as_datetime=True, allow_unix_timestamp=False)
        if parsed is None:
            return CoercedValue(None)
        if isinstance(parsed, datetime):
            return CoercedValue(parsed)
        return CoercedValue(datetime.combine(parsed, datetime.min.time()))

    if ftype == "boolean":
        if legacy_bool:
            # 复刻旧行为：非空字符串一律 True。**这是错的**，只为兼容。
            return CoercedValue(bool(value))
        result = to_bool(value)
        if result is None:
            raise CoercionError(
                f"{name} 不是合法布尔值: {str(value)[:40]}",
                hint="布尔列只接受 true/false/1/0/yes/no/y/n/是/否；" "若源列语义不同，先用 enum_map 映射",
            )
        return CoercedValue(result)

    return CoercedValue(value)


def _coerce_int(name: str, value: Any, on_lossy: str) -> CoercedValue:
    if isinstance(value, bool):
        return CoercedValue(int(value))
    if isinstance(value, int):
        return CoercedValue(value)

    d = value if isinstance(value, Decimal) else parse_decimal(value)
    if d is None:
        raise CoercionError(
            f"{name} 不是合法整数: {str(value)[:40]}",
            hint="先用 regex_replace 去掉单位，或把字段类型改为 decimal/string",
        )

    # 注意：必须用 int() 做**向零截断**，不能用 Decimal.to_integral_value()——
    # 后者遵循当前舍入模式（默认银行家舍入），会把 2.7 变成 3、-2.5 变成 -2，
    # 是"放大误差"而不是"丢弃小数"，比原实现更危险。
    if d == d.to_integral_value():
        return CoercedValue(int(d))

    # 有小数部分：默认拒绝，避免静默截断
    if on_lossy == "error":
        raise LossyConversionError(
            f"{name} 的值 {d} 含小数部分，转整数会丢失精度",
            hint="把字段类型改为 decimal；确需截断请显式设置 on_lossy=allow 并在报告中留痕",
        )
    truncated = int(d)
    return CoercedValue(truncated, lossy=True, note=f"{d} → {truncated}（向零截断）")


def _coerce_decimal(name: str, field: FieldSpec, value: Any, on_lossy: str) -> CoercedValue:
    d = parse_decimal(value) if not isinstance(value, Decimal) else value
    if d is None:
        raise CoercionError(
            f"{name} 不是合法金额: {str(value)[:40]}",
            hint="先用 currency_parse 规则规范化，或把字段类型改为 string",
        )
    scale = field.scale if field.scale is not None else 2
    try:
        quantized = d.quantize(Decimal(1).scaleb(-scale))
    except InvalidOperation as exc:
        raise CoercionError(f"{name} 无法量化到 {scale} 位小数: {d}") from exc

    # 按声明的 scale 量化是目标字段定义的一部分（对应 DECIMAL(p,s) 的存储行为），
    # 不是"截断"。值因此改变时记录 lossy 供审计，但不当作失败——否则所有带 3 位
    # 小数的金额都会让整行被隔离。
    if quantized != d:
        return CoercedValue(quantized, lossy=True, note=f"{d} → {quantized}（量化到 {scale} 位）")
    return CoercedValue(quantized)


__all__ = ["coerce_value", "ON_LOSSY_CHOICES"]
