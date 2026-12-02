"""规则链执行与整行转换。

与原 ``pipeline.transform_row`` 的差异：

- 入参用 ``FieldMapping`` / ``FieldSpec`` DTO，不依赖 ORM 实体
- 只捕获 ``DataBridgeError``。原实现写的是 ``except (TransformError, Exception)``，
  等价于吞掉**所有**异常——编程错误会被伪装成"字段转换失败"，很难排查。
  现在未知异常直接冒泡。
"""

from __future__ import annotations

from typing import Any

from ..exceptions import DataBridgeError, TransformError
from ..types import FieldMapping, FieldSpec, Record, RowResult
from .coerce import coerce_value
from .context import TransformContext
from .operators import apply_rule, safe_preview


def run_chain(
    value: Any,
    rules: list[dict[str, Any]],
    row: dict[str, Any],
    ctx: TransformContext,
) -> tuple[Any, list[dict[str, Any]]]:
    """依次执行规则链，返回最终值与每一步的痕迹。"""
    applied: list[dict[str, Any]] = []
    current = value
    for rule in rules:
        before = current
        current = apply_rule(rule["rule_type"], rule.get("config") or {}, current, row, ctx)
        applied.append(
            {
                "rule_id": str(rule.get("id", "")),
                "rule_type": rule["rule_type"],
                "version": rule.get("version", 1),
                "before": safe_preview(before),
                "after": safe_preview(current),
            }
        )
    return current, applied


def transform_row(
    data: Record,
    mappings: dict[str, FieldMapping],
    rules: dict[str, list[dict[str, Any]]],
    ctx: TransformContext,
    target_fields: list[FieldSpec],
    *,
    on_lossy: str = "error",
    legacy_bool: bool = False,
) -> RowResult:
    """把一行源数据转成目标结构。

    ``mappings`` 以目标字段名为键。没有映射的目标字段取 None，再交给规则链
    （例如 ``default`` 或 ``concat`` 可以从整行取值）。
    """
    values: dict[str, Any] = {}
    lineage_rules: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []

    for field in target_fields:
        name = field.name
        mapping = mappings.get(name)
        raw = data.get(mapping.source_field) if mapping and mapping.source_field else None
        chain = rules.get(name, [])

        try:
            current, applied = run_chain(raw, chain, dict(data), ctx)
        except DataBridgeError as exc:
            errors.append(f"{name}: {exc}")
            values[name] = None
            continue

        lineage_rules.extend({"target_field": name, **a} for a in applied)

        try:
            coerced = coerce_value(field, current, on_lossy=on_lossy, legacy_bool=legacy_bool)
        except DataBridgeError as exc:
            errors.append(f"{name}: {exc}")
            values[name] = None
            continue

        values[name] = coerced.value
        if coerced.lossy:
            warnings.append(f"{name}: 有损转换 {coerced.note}")

    return RowResult(values=values, errors=errors, warnings=warnings, lineage=lineage_rules)


def test_rule(
    rule_type: str,
    config: dict[str, Any],
    values: list[Any],
    allowed_fields: set[str] | None = None,
) -> list[dict[str, Any]]:
    """对一组样例值试跑单条规则，供 dry-run 与规则调试使用。"""
    from .operators import validate_config

    validate_config(rule_type, config, allowed_fields)
    ctx = TransformContext(allowed_fields=allowed_fields or set())
    out: list[dict[str, Any]] = []
    for v in values:
        try:
            result = apply_rule(rule_type, config, v, {}, ctx)
            out.append({"input": v, "output": safe_preview(result), "ok": True, "error": None})
        except DataBridgeError as exc:
            out.append({"input": v, "output": None, "ok": False, "error": str(exc)})
    return out


__all__ = ["run_chain", "transform_row", "test_rule"]
