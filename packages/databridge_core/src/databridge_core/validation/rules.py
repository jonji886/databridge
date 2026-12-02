"""单条规则的检查实现。

设计约束：

- 每个函数只判断"这一行是否违规"，返回失败原因或 None
- 一行对一条规则只报**第一个**失败，不把同一规则的多字段失败全列出来（避免噪音）
- 详情里的值必须脱敏，质量报告会被人看到
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

from ..security.pii import is_pii_field, mask_value
from ..transform.expression import CompiledExpression
from ..types import ValidationRuleSpec
from .catalog import canonical_rule_type


def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def detail(field: str, value: Any, expected: str = "") -> dict[str, Any]:
    shown = mask_value(field, value) if is_pii_field(field) else value
    if isinstance(shown, (date, datetime)):
        shown = shown.isoformat()
    if isinstance(shown, Decimal):
        shown = str(shown)
    return {"field": field, "value": shown, "expected": expected}


def check_rule(
    rule: ValidationRuleSpec,
    row: Mapping[str, Any],
    *,
    unique_counts: Mapping[str, Counter] | None = None,
    lookups: Mapping[str, set[str]] | None = None,
    compiled: CompiledExpression | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """返回 ``(失败消息, 详情)`` 或 ``None``（通过）。"""
    rtype = canonical_rule_type(rule.rule_type)
    config = dict(rule.config)
    fields = list(rule.target_fields)
    tpl = rule.message_template

    if rtype == "required":
        for field in fields:
            if is_empty(row.get(field)):
                return tpl or f"{field} 不能为空", detail(field, None, "非空")

    elif rtype == "unique":
        field = fields[0]
        value = row.get(field)
        if not is_empty(value) and unique_counts is not None:
            counter = unique_counts.get(rule.code) or unique_counts.get(field)
            if counter is not None and counter[str(value)] > 1:
                return tpl or f"{field} 重复: {mask_value(field, value)}", detail(field, value, "唯一值")

    elif rtype == "regex":
        import re

        pattern = re.compile(str(config["pattern"]))
        for field in fields:
            value = row.get(field)
            if is_empty(value):
                continue
            if not pattern.fullmatch(str(value)):
                return tpl or f"{field} 格式不合法", detail(field, value, str(config["pattern"]))

    elif rtype == "range":
        from ..transform.numbers import parse_decimal

        for field in fields:
            value = row.get(field)
            if is_empty(value):
                continue
            # 用统一的金额解析而不是裸 Decimal：源数据里的 "¥1,000.00" / "USD 2,000.00"
            # 是同一列的正常写法，用 Decimal(str()) 会把它们全判成"不是数字"。
            num = parse_decimal(value)
            if num is None:
                return f"{field} 不是数字，无法比较范围", detail(field, value, "数字")
            lo, hi = config.get("min"), config.get("max")
            if (lo is not None and num < Decimal(str(lo))) or (hi is not None and num > Decimal(str(hi))):
                return tpl or f"{field} 超出范围 [{lo}, {hi}]", detail(field, value, f"{lo} ~ {hi}")

    elif rtype == "enum":
        allowed = {str(v) for v in config["allowed"]}
        for field in fields:
            value = row.get(field)
            if is_empty(value):
                continue
            if str(value) not in allowed:
                return (
                    tpl or f"{field} 不在允许枚举内: {value}",
                    detail(field, value, ", ".join(sorted(allowed))),
                )

    elif rtype == "cross_field":
        # 任一参与字段为空时无法比较：交给 required 判，跨字段规则不误报
        if any(is_empty(row.get(f)) for f in fields):
            return None
        if compiled is None:
            return None
        try:
            ok = bool(compiled.evaluate({**row}))
        except Exception as exc:  # noqa: BLE001
            return f"跨字段表达式执行失败: {exc}", {"fields": fields, "expression": config.get("expression")}
        if not ok:
            return (
                tpl or "跨字段一致性校验失败",
                {"fields": fields, "expression": config.get("expression")},
            )

    elif rtype == "lookup":
        dataset = str(config.get("dataset") or config.get("ref_table"))
        ref = str(config.get("ref_column") or "value")
        pool = (lookups or {}).get(dataset)
        if pool is None:
            return None  # 调用方没提供该数据集，跳过而不是全判失败
        key_field = config.get("key_field")
        for field in fields:
            value = row.get(field)
            if is_empty(value):
                continue
            probe = row.get(key_field) if key_field and key_field in row else value
            if str(probe) not in pool:
                return (
                    tpl or f"{field}={value} 在 {dataset}.{ref} 中不存在",
                    detail(field, value, f"存在于 {dataset}.{ref}"),
                )

    elif rtype == "expression":
        if compiled is None:
            return None
        try:
            ok = bool(compiled.evaluate({**row}))
        except Exception as exc:  # noqa: BLE001
            return f"表达式执行失败: {exc}", {"expression": config.get("expression")}
        if not ok:
            return tpl or "自定义校验失败", {"expression": config.get("expression")}

    return None


def build_unique_counts(
    rows: Iterable[tuple[Any, Mapping[str, Any]]],
    rules: list[ValidationRuleSpec],
) -> dict[str, Counter]:
    """为所有 unique 规则一次性统计值分布（单次遍历）。

    必须在校验前完整遍历一遍——只有拿到全量分布，才能判定"先出现的那行也重复"。
    返回 ``{rule.code: Counter}``。
    """
    targets: dict[str, str] = {}
    for rule in rules:
        if canonical_rule_type(rule.rule_type) == "unique":
            targets[rule.target_fields[0]] = rule.code or rule.target_fields[0]
    if not targets:
        return {}

    counters: dict[str, Counter] = {code: Counter() for code in targets.values()}
    for _row_id, values in rows:
        for field, code in targets.items():
            value = values.get(field)
            if not is_empty(value):
                counters[code][str(value)] += 1
    return counters


__all__ = ["is_empty", "detail", "check_rule", "build_unique_counts"]
