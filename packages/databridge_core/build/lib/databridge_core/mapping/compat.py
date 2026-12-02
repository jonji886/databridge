"""类型兼容矩阵。

``TYPE_COMPAT[(source, target)]`` 返回一个系数：

- ``1.0``：同族类型，无损
- ``0.7 ~ 0.95``：需要转换，通常可接受
- ``2.0``：源是结构化类型、目标是文本，**无损转字符串**（用 2.0 标记是为了把它
  与"需要转换"区分开，实际得分会被压到 0.9 而不是乘以 2）
- 缺省（返回 None）：不完全兼容，给 0.75 并标记风险
"""

from __future__ import annotations

from typing import Any

TYPE_COMPAT: dict[tuple[str, str], float] = {
    ("string", "string"): 1.0,
    ("enum", "string"): 1.0,
    ("string", "phone"): 0.8,
    ("phone", "phone"): 1.0,
    ("phone", "string"): 1.0,
    ("string", "email"): 0.8,
    ("email", "email"): 1.0,
    ("email", "string"): 1.0,
    ("integer", "integer"): 1.0,
    ("integer", "decimal"): 0.95,
    ("integer", "string"): 2.0,
    ("decimal", "decimal"): 1.0,
    ("decimal", "string"): 2.0,
    ("decimal", "integer"): 0.7,
    ("date", "date"): 1.0,
    ("date", "datetime"): 0.95,
    ("date", "string"): 2.0,
    ("datetime", "datetime"): 1.0,
    ("datetime", "date"): 0.85,
    ("datetime", "string"): 2.0,
    ("boolean", "boolean"): 1.0,
    ("boolean", "string"): 2.0,
    ("enum", "enum"): 1.0,
    # 枚举列常承载布尔/日期/电话语义（如「是否主联系人」只有 是/否/Y/N）
    ("enum", "boolean"): 0.9,
    ("string", "boolean"): 0.85,
    ("enum", "date"): 0.9,
    ("enum", "phone"): 0.9,
    ("enum", "email"): 0.9,
    ("enum", "decimal"): 0.9,
    ("enum", "integer"): 0.9,
}

BOOL_VALUES = {"true", "false", "yes", "no", "y", "n", "是", "否", "1", "0", "t", "f"}

LOSSY_TARGETS = {"integer"}
"""目标为整数时，decimal/string 源有可能被截断，需在建议里标风险。"""


def type_factor(source_type: str, target_type: str) -> tuple[float, str]:
    """返回 ``(系数, 说明)``。说明为空表示无需提示。"""
    factor = TYPE_COMPAT.get((source_type, target_type))
    if factor is None:
        return 0.75, "类型不完全兼容"
    if factor >= 2.0:
        return 0.9, "源为结构化类型、目标为文本，可无损转字符串"
    if factor < 1.0:
        return factor, "类型需要转换"
    return 1.0, ""


def type_risk(source_type: str, target_type: str) -> str:
    """给出面向用户的类型风险提示，空字符串表示无风险。"""
    if target_type == "integer" and source_type in ("decimal", "string", "enum"):
        return "转整数会丢弃小数部分，需要显式允许有损转换"
    if target_type == "date" and source_type in ("string", "enum"):
        return "需要日期解析规则，格式不一致的行会被隔离"
    if target_type == "boolean" and source_type not in ("boolean", "enum"):
        return "布尔解析只接受 true/false/1/0/yes/no/y/n/是/否"
    if target_type == "decimal" and source_type in ("string", "enum"):
        return "金额列可能含货币符号/千分位，建议同时配置 currency_parse"
    return ""


def infer_boolean_from_samples(samples: list[Any]) -> bool:
    """样例值是否全是布尔词——值语义应优先于列名推断。"""
    cleaned = [str(s).strip().lower() for s in samples if str(s).strip()]
    return bool(cleaned) and set(cleaned) <= BOOL_VALUES


__all__ = [
    "TYPE_COMPAT",
    "BOOL_VALUES",
    "LOSSY_TARGETS",
    "type_factor",
    "type_risk",
    "infer_boolean_from_samples",
]
