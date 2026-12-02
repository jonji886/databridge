"""质量校验执行器。

输入是「已转换的目标行」，输出是 :class:`ValidationOutcome`。不做任何 IO。

**关于 unique 规则**：判定一行是否重复需要知道全量分布，所以要求 ``rows`` 可重复遍历
（list 或 tuple）。传生成器会抛 ``TypeError``——宁可早失败，也不要给出"漏判了重复"
的错误结果。大数据请分批，或在调用方自行维护索引后用 ``validate_stream``。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping, Sequence

from ..exceptions import RuleConfigError
from ..transform.expression import CompiledExpression
from ..types import Failure, ValidationOutcome, ValidationRuleSpec
from .catalog import canonical_rule_type, rule_expression, validate_rule_config
from .rules import build_unique_counts, check_rule, detail, is_empty

DEFAULT_MAX_FAILURES = 10_000
"""失败明细上限。超出只计数，避免把内存打满——报告里会标 ``truncated``。"""


def prepare_rules(
    rules: Sequence[ValidationRuleSpec],
    allowed_fields: set[str] | None = None,
) -> tuple[list[ValidationRuleSpec], dict[str, CompiledExpression]]:
    """校验所有规则配置并预编译表达式。配置错在这里就抛，不要等到跑一半。"""
    prepared: list[ValidationRuleSpec] = []
    compiled: dict[str, CompiledExpression] = {}
    for rule in rules:
        validate_rule_config(rule.rule_type, rule.config, list(rule.target_fields), allowed_fields)
        expr = rule_expression(rule.rule_type, rule.config, allowed_fields or set(rule.target_fields))
        if expr is not None:
            compiled[rule.code] = expr
        prepared.append(rule)
    if not prepared:
        raise RuleConfigError("没有启用的质量规则", hint="至少要有一条规则才能执行校验")
    return prepared, compiled


def validate_rows(
    rows: Sequence[tuple[Any, Mapping[str, Any]]],
    rules: Sequence[ValidationRuleSpec],
    *,
    lookups: Mapping[str, set[str]] | None = None,
    allowed_fields: set[str] | None = None,
    max_failures: int = DEFAULT_MAX_FAILURES,
) -> ValidationOutcome:
    """逐行执行全部规则。

    ``rows`` 是 ``[(row_id, {字段: 值}), ...]``。``row_id`` 由调用方定义（行号或记录 id），
    会原样带回 ``Failure.row_index``。

    ``lookups`` 是 ``{dataset: {允许值}}``，用于 lookup 规则；没提供的 dataset 会被跳过。
    """
    prepared, compiled = prepare_rules(rules, allowed_fields)

    if not isinstance(rows, Sequence):
        raise TypeError(
            "validate_rows 需要可重复遍历的 rows（list/tuple）。"
            "unique 规则要先统计全量分布，流式迭代器无法做到。"
        )

    unique_counts = build_unique_counts(rows, prepared)

    outcome = ValidationOutcome(total=len(rows))
    rule_failures: Counter = Counter()
    suppressed = 0

    for row_id, values in rows:
        row_failed = False
        row_quarantined = False

        for rule in prepared:
            hit = check_rule(
                rule,
                values,
                unique_counts=unique_counts,
                lookups=lookups,
                compiled=compiled.get(rule.code),
            )
            if hit is None:
                continue

            message, details = hit
            severity = (rule.severity or "ERROR").upper()
            quarantined = severity == "ERROR"
            row_failed = True
            row_quarantined = row_quarantined or quarantined
            rule_failures[rule.code or canonical_rule_type(rule.rule_type)] += 1

            if len(outcome.failures) < max_failures:
                outcome.failures.append(
                    Failure(
                        row_index=row_id,
                        rule_code=rule.code,
                        field=str(details.get("field") or (rule.target_fields[0] if rule.target_fields else "")),
                        message=message,
                        severity=severity,
                        details=details,
                        quarantined=quarantined,
                    )
                )
            else:
                suppressed += 1

        if row_failed:
            outcome.failed += 1
        else:
            outcome.passed += 1
        if row_quarantined:
            outcome.quarantined += 1

    outcome.failures_by_rule = dict(rule_failures)
    outcome.failures_truncated = suppressed
    return outcome


def validate_stream(
    rows: Iterable[tuple[Any, Mapping[str, Any]]],
    rules: Sequence[ValidationRuleSpec],
    *,
    unique_counts: Mapping[str, Counter] | None = None,
    lookups: Mapping[str, set[str]] | None = None,
    allowed_fields: set[str] | None = None,
    max_failures: int = DEFAULT_MAX_FAILURES,
) -> ValidationOutcome:
    """单遍流式校验。unique 规则的分布由调用方预先算好并通过 ``unique_counts`` 传入。

    没有传 ``unique_counts`` 时，unique 规则会被跳过（而不是把每一行都判成重复）。
    """
    prepared, compiled = prepare_rules(rules, allowed_fields)
    has_unique = any(canonical_rule_type(r.rule_type) == "unique" for r in prepared)
    if has_unique and unique_counts is None:
        raise RuleConfigError(
            "有 unique 规则但没传 unique_counts",
            hint="用 build_unique_counts 先统计一遍，或改用 validate_rows（需要 list）",
        )

    outcome = ValidationOutcome()
    rule_failures: Counter = Counter()
    suppressed = 0

    for row_id, values in rows:
        outcome.total += 1
        row_failed = False
        row_quarantined = False
        for rule in prepared:
            hit = check_rule(
                rule,
                values,
                unique_counts=unique_counts,
                lookups=lookups,
                compiled=compiled.get(rule.code),
            )
            if hit is None:
                continue
            message, details = hit
            severity = (rule.severity or "ERROR").upper()
            quarantined = severity == "ERROR"
            row_failed = True
            row_quarantined = row_quarantined or quarantined
            rule_failures[rule.code or canonical_rule_type(rule.rule_type)] += 1
            if len(outcome.failures) < max_failures:
                outcome.failures.append(
                    Failure(
                        row_index=row_id,
                        rule_code=rule.code,
                        field=str(details.get("field") or ""),
                        message=message,
                        severity=severity,
                        details=details,
                        quarantined=quarantined,
                    )
                )
            else:
                suppressed += 1
        if row_failed:
            outcome.failed += 1
        else:
            outcome.passed += 1
        if row_quarantined:
            outcome.quarantined += 1

    outcome.failures_by_rule = dict(rule_failures)
    outcome.failures_truncated = suppressed
    return outcome


def identity_check(outcome: ValidationOutcome) -> tuple[bool, int]:
    """数量恒等式：total = passed + failed。返回 ``(是否成立, 差值)``。"""
    accounted = outcome.passed + outcome.failed
    return accounted == outcome.total, outcome.total - accounted


__all__ = [
    "DEFAULT_MAX_FAILURES",
    "prepare_rules",
    "validate_rows",
    "validate_stream",
    "identity_check",
]
