"""质量规则目录与配置校验。

8 类规则，与 Workbench ``services/validation.py`` 的 ``VALIDATION_TYPES`` 一一对应。
``foreign_key`` 在 core 里改名为 ``lookup``：core 不知道"表"和"列"，只知道
"这个值必须在给定的集合里"。集合由调用方查库或读文件后注入。
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from ..exceptions import RuleConfigError, SandboxError
from ..transform.expression import CompiledExpression

VALIDATION_TYPES: dict[str, str] = {
    "required": "必填",
    "unique": "唯一",
    "regex": "格式",
    "range": "范围",
    "enum": "枚举",
    "cross_field": "跨字段一致性",
    "lookup": "关联完整性",
    "expression": "自定义表达式",
}

# 兼容 Workbench 的命名：同一套实现，两个入口
ALIASES = {"foreign_key": "lookup"}


def canonical_rule_type(rule_type: str) -> str:
    return ALIASES.get(rule_type, rule_type)


def validate_rule_config(
    rule_type: str,
    config: Mapping[str, Any],
    target_fields: list[str] | tuple[str, ...],
    allowed: set[str] | None = None,
) -> None:
    """静态校验一条规则。不执行、不访问数据。"""
    rtype = canonical_rule_type(rule_type)
    if rtype not in VALIDATION_TYPES:
        raise RuleConfigError(
            f"未知校验类型 {rule_type}",
            hint=f"可用类型: {', '.join(sorted(VALIDATION_TYPES))}",
        )
    if not target_fields:
        raise RuleConfigError("至少需要一个目标字段")

    fields = list(target_fields)
    if allowed:
        unknown = [f for f in fields if f not in allowed]
        if unknown:
            raise RuleConfigError(
                f"目标字段不存在: {unknown}",
                hint=f"可用字段: {', '.join(sorted(allowed))}",
            )

    if not isinstance(config, Mapping):
        raise RuleConfigError("规则的 config 必须是对象")

    if rtype == "unique":
        if len(fields) != 1:
            raise RuleConfigError("unique 规则只能作用于一个字段")

    if rtype == "regex":
        pattern = config.get("pattern")
        if not pattern:
            raise RuleConfigError("regex 规则需要 pattern")
        try:
            re.compile(str(pattern))
        except re.error as exc:
            raise RuleConfigError(f"正则非法: {exc}", hint="检查转义与括号配对") from exc

    if rtype == "range":
        if "min" not in config and "max" not in config:
            raise RuleConfigError("range 规则至少需要 min 或 max")
        for key in ("min", "max"):
            if key in config:
                try:
                    Decimal(str(config[key]))
                except InvalidOperation as exc:
                    raise RuleConfigError(f"{key} 必须是数字") from exc
        lo, hi = config.get("min"), config.get("max")
        if lo is not None and hi is not None and Decimal(str(lo)) > Decimal(str(hi)):
            raise RuleConfigError(f"range 的 min({lo}) 大于 max({hi})")

    if rtype == "enum":
        allowed_values = config.get("allowed")
        if not isinstance(allowed_values, (list, tuple)) or not allowed_values:
            raise RuleConfigError("enum 规则需要非空 allowed 列表")

    if rtype in ("cross_field", "expression"):
        expr = config.get("expression") or config.get("expr")
        if not isinstance(expr, str) or not expr.strip():
            raise RuleConfigError(f"{rtype} 需要 expression")
        try:
            CompiledExpression(expr, allowed or set(fields))
        except SandboxError as exc:
            raise RuleConfigError(f"表达式未通过沙箱校验: {exc}") from exc

    if rtype == "lookup":
        dataset = config.get("dataset") or config.get("ref_table")
        if not dataset:
            raise RuleConfigError(
                "lookup 需要 dataset",
                hint='形如 {"dataset": "cities", "ref_column": "name"}，数据由调用方注入',
            )


def rule_expression(rule_type: str, config: Mapping[str, Any], allowed: set[str]) -> CompiledExpression | None:
    """取出该规则需要编译的表达式（没有则返回 None）。"""
    rtype = canonical_rule_type(rule_type)
    if rtype not in ("cross_field", "expression"):
        return None
    expr = config.get("expression") or config.get("expr")
    return CompiledExpression(str(expr), allowed)


__all__ = [
    "VALIDATION_TYPES",
    "ALIASES",
    "canonical_rule_type",
    "validate_rule_config",
    "rule_expression",
]
