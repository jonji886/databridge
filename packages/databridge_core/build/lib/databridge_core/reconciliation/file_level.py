"""文件级核对：源侧重算结果 vs 目标文件内容。

6 个维度（Workbench 的数据库级 12 维度留在 Workbench，需要实际表：

1. ``record_count``         记录总数与自然键集合
2. ``primary_key``          自然键完整性
3. ``uniqueness``           自然键唯一性
4. ``field_value``          逐字段值一致性
5. ``amount_sum``           金额汇总（Decimal 求和，不用浮点）
6. ``relationship``         引用完整性（lookup 集合由调用方注入）

**比对口径**：两侧都过 ``norm()``，所以 ``100`` / ``100.00`` / ``Decimal("100.00")``
视为相同。这是唯一口径，不要另写一套。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from ..types import FieldSpec
from .common import (
    Collector,
    blank,
    make_check,
    masked,
    natural_key_of,
    norm,
    value_conforms,
    values_equal,
)


@dataclass(frozen=True)
class TargetSpec:
    """目标结构：字段定义 + 自然键。"""

    fields: tuple[FieldSpec, ...]
    natural_key: tuple[str, ...]

    @classmethod
    def build(cls, fields: Sequence[FieldSpec | Mapping[str, Any]], natural_key: Sequence[str]) -> "TargetSpec":
        specs = tuple(f if isinstance(f, FieldSpec) else FieldSpec.from_dict(f) for f in fields)
        return cls(fields=specs, natural_key=tuple(natural_key))

    @property
    def field_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)


@dataclass
class ReconcileOutcome:
    status: str = "PASS"
    checks: list[dict[str, Any]] = field(default_factory=list)
    differences: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "checks": self.checks,
            "differences": self.differences,
            "summary": self.summary,
        }


def reconcile(
    expected: Sequence[Mapping[str, Any]],
    actual: Sequence[Mapping[str, Any]],
    spec: TargetSpec,
    *,
    amount_fields: Sequence[str] | None = None,
    lookups: Mapping[str, set[str]] | None = None,
    max_differences: int = 500,
    checked_at: str | None = None,
) -> ReconcileOutcome:
    """执行文件级核对。

    ``expected`` 应当是用「映射 + 转换规则」重算出的目标值，不是原始源数据——
    直接拿源数据比目标会把转换误差当成通过。

    ``checked_at`` 默认取当前 UTC 时间。这是结果里**唯一**非确定性的字段，
    需要可比对的历史记录时请显式传入。
    """
    now = checked_at or datetime.now(timezone.utc).isoformat()
    collector = Collector(max_differences)
    checks: list[dict[str, Any]] = []
    key_fields = spec.natural_key

    expected_by_key: dict[str, list[Mapping[str, Any]]] = {}
    for row in expected:
        expected_by_key.setdefault(natural_key_of(row, key_fields), []).append(row)

    actual_by_key: dict[str, Mapping[str, Any]] = {}
    duplicate_actual: list[str] = []
    for row in actual:
        key = natural_key_of(row, key_fields)
        if key in actual_by_key:
            duplicate_actual.append(key)
            continue
        actual_by_key[key] = row

    # ---- 1. 记录总数 ----
    missing = [k for k in expected_by_key if k not in actual_by_key]
    extra = [k for k in actual_by_key if k not in expected_by_key]
    for key in missing:
        collector.add(
            "row_count",
            "MISSING_IN_TARGET",
            source_ref={"natural_key": key},
            target_ref={"natural_key": key},
            expected={"natural_key": key},
            detail=f"自然键 {key} 的预期行不在目标文件中",
        )
    for key in extra:
        collector.add(
            "row_count",
            "EXTRA_IN_TARGET",
            target_ref={"natural_key": key},
            actual={"natural_key": key},
            detail=f"目标文件中的自然键 {key} 没有对应的预期行",
        )
    checks.append(
        make_check(
            "record_count",
            "记录总数",
            status="PASS" if not missing and not extra else "FAIL",
            expected=len(expected_by_key),
            actual=len(actual_by_key),
            difference=len(actual_by_key) - len(expected_by_key),
            error_count=len(missing) + len(extra),
            details={
                "expected_keys": len(expected_by_key),
                "actual_keys": len(actual_by_key),
                "missing": len(missing),
                "extra": len(extra),
                "missing_samples": missing[:10],
                "extra_samples": extra[:10],
            },
            checked_at=now,
        )
    )

    # ---- 2. 自然键完整性 ----
    bad_keys = [k for k in expected_by_key if any(not part for part in k.split("|"))]
    for key in bad_keys[:20]:
        collector.add(
            "primary_key",
            "NULL_VIOLATION",
            source_ref={"natural_key": key},
            expected={"natural_key": "非空"},
            actual={"natural_key": key},
            detail=f"自然键 {list(key_fields)} 存在空值，无法作为行身份",
        )
    checks.append(
        make_check(
            "primary_key",
            "自然键完整性",
            status="PASS" if not bad_keys else "FAIL",
            expected=len(expected_by_key),
            actual=len(expected_by_key) - len(bad_keys),
            difference=-len(bad_keys),
            error_count=len(bad_keys),
            details={"natural_key": list(key_fields), "rows_with_blank_key": len(bad_keys)},
            checked_at=now,
        )
    )

    # ---- 3. 自然键唯一性 ----
    dup_expected = {k: len(v) for k, v in expected_by_key.items() if len(v) > 1}
    for key, count in list(dup_expected.items())[:20]:
        collector.add(
            "uniqueness",
            "DUPLICATE_KEY",
            severity="WARN",
            source_ref={"natural_key": key},
            expected={"unique": True},
            actual={"occurrences": count},
            detail=f"{count} 条源记录折叠到同一自然键 {key}，后写会覆盖先写",
        )
    for key in duplicate_actual[:20]:
        collector.add(
            "uniqueness",
            "DUPLICATE_KEY",
            target_ref={"natural_key": key},
            expected={"unique": True},
            actual={"duplicated": True},
            detail=f"目标文件中自然键 {key} 出现了多次",
        )
    checks.append(
        make_check(
            "uniqueness",
            "自然键唯一性",
            status="PASS" if not dup_expected and not duplicate_actual else "FAIL",
            expected=0,
            actual=len(dup_expected) + len(duplicate_actual),
            difference=len(dup_expected) + len(duplicate_actual),
            error_count=len(dup_expected) + len(duplicate_actual),
            details={
                "source_duplicate_keys": list(dup_expected)[:10],
                "target_duplicate_keys": duplicate_actual[:10],
            },
            checked_at=now,
        )
    )

    # ---- 4. 字段值一致性 + 类型一致性 ----
    value_errors = 0
    type_errors = 0
    per_field: dict[str, int] = {}
    common_keys = [k for k in expected_by_key if k in actual_by_key]
    for key in common_keys:
        exp_row = expected_by_key[key][0]
        act_row = actual_by_key[key]
        for spec_field in spec.fields:
            name = spec_field.name
            if values_equal(spec_field.type, exp_row.get(name), act_row.get(name)):
                continue
            value_errors += 1
            per_field[name] = per_field.get(name, 0) + 1
            collector.add(
                "field_value",
                "VALUE_MISMATCH",
                source_ref={"natural_key": key},
                target_ref={"natural_key": key, "field": name},
                expected=masked(name, exp_row.get(name)),
                actual=masked(name, act_row.get(name)),
                detail=f"字段 {name} 与重算结果不一致",
            )
        for spec_field in spec.fields:
            raw = act_row.get(spec_field.name)
            if not value_conforms(spec_field.type, raw):
                type_errors += 1
                collector.add(
                    "field_value",
                    "TYPE_MISMATCH",
                    target_ref={"natural_key": key, "field": spec_field.name},
                    expected={"type": spec_field.type},
                    actual={"python_type": type(raw).__name__},
                    detail=f"字段 {spec_field.name} 声明 {spec_field.type}，实际是 {type(raw).__name__}",
                )
    total_cells = len(common_keys) * len(spec.fields)
    checks.append(
        make_check(
            "field_value",
            "字段值一致性",
            status="PASS" if value_errors == 0 else "FAIL",
            expected=total_cells,
            actual=total_cells - value_errors,
            difference=-value_errors,
            error_count=value_errors,
            details={
                "rows_compared": len(common_keys),
                "fields_checked": len(spec.fields),
                "fields_with_mismatch": {k: v for k, v in per_field.items() if v},
                "type_mismatches": type_errors,
            },
            checked_at=now,
        )
    )

    # ---- 5. 金额汇总 ----
    amount_checks: list[dict[str, Any]] = []
    amount_errors = 0
    fields_to_sum = list(amount_fields) if amount_fields is not None else [f.name for f in spec.fields if f.type == "decimal"]
    for name in fields_to_sum:
        # expected_by_key 的值是 list[行]，同一个自然键可能折叠了多行；求和取第一条
        want = _sum_decimal([rows[0] for rows in expected_by_key.values()], name)
        got = _sum_decimal([actual_by_key[k] for k in common_keys], name, collector=collector, field=name, now=now)
        delta = (got - want).quantize(Decimal("0.01"))
        if delta != 0:
            amount_errors += 1
            collector.add(
                "amount_sum",
                "COUNT_MISMATCH",
                expected=str(want),
                actual=str(got),
                detail=f"金额字段 {name} 汇总差额 {delta}",
            )
        amount_checks.append(
            {
                "field": name,
                "expected_total": str(want.quantize(Decimal("0.01"))),
                "actual_total": str(got.quantize(Decimal("0.01"))),
                "difference": str(delta),
            }
        )
    checks.append(
        make_check(
            "amount_sum",
            "金额汇总",
            status="SKIP" if not amount_checks else ("PASS" if amount_errors == 0 else "FAIL"),
            expected=len(amount_checks),
            actual=len(amount_checks) - amount_errors,
            difference=-amount_errors,
            error_count=amount_errors,
            details={"fields": amount_checks, "note": "同币种内求和，不做跨币种换算"},
            checked_at=now,
        )
    )

    # ---- 6. 引用完整性 ----
    rel_details: list[dict[str, Any]] = []
    orphans = 0
    if lookups:
        for dataset, allowed in lookups.items():
            field_name = dataset
            hit = 0
            for key in common_keys:
                value = actual_by_key[key].get(field_name)
                if blank(value):
                    continue
                if str(value).strip() not in allowed:
                    hit += 1
                    collector.add(
                        "relationship",
                        "ORPHAN_REFERENCE",
                        target_ref={"natural_key": key, "field": field_name},
                        actual=masked(field_name, value),
                        expected={"in": f"{dataset} 的取值集合"},
                        detail=f"{field_name}={value} 不在允许集合内",
                    )
            orphans += hit
            rel_details.append({"field": field_name, "orphans": hit, "pool_size": len(allowed)})
    checks.append(
        make_check(
            "relationship",
            "引用完整性",
            status="SKIP" if not lookups else ("PASS" if orphans == 0 else "FAIL"),
            expected=0,
            actual=orphans,
            difference=orphans,
            error_count=orphans,
            details={"checks": rel_details},
            checked_at=now,
        )
    )

    failed = sum(1 for c in checks if c["status"] == "FAIL")
    skipped = sum(1 for c in checks if c["status"] == "SKIP")
    summary = {
        "status": "PASS" if failed == 0 else "FAIL",
        "check_count": len(checks),
        "passed": len(checks) - failed - skipped,
        "failed": failed,
        "skipped": skipped,
        "differences": collector.total,
        "differences_persisted": len(collector.items),
        "truncated": collector.truncated,
        "expected_rows": len(expected),
        "actual_rows": len(actual),
        "compared_rows": len(common_keys),
        "generated_at": now,
    }

    return ReconcileOutcome(
        status=summary["status"],
        checks=checks,
        differences=collector.items,
        summary=summary,
    )


def _sum_decimal(
    rows: Any,
    name: str,
    *,
    collector: Collector | None = None,
    field: str = "",
    now: str = "",
) -> Decimal:
    """按统一口径求和。用 parse_decimal 而不是裸 Decimal——金额列里 "¥1,000.00"、
    "USD 2,000.00"、"(1,200.00)" 都是正常写法，裸 Decimal 会把它们全判成解析失败。"""
    from ..transform.numbers import parse_decimal

    total = Decimal(0)
    for row in rows:
        raw = row.get(name)
        if blank(raw):
            continue
        value = parse_decimal(raw)
        if value is None:
            if collector is not None:
                collector.add(
                    "amount_sum",
                    "TYPE_MISMATCH",
                    target_ref={"field": field},
                    actual=masked(field, raw),
                    detail=f"金额字段 {field} 存在无法解析的值",
                )
            continue
        total += value
    return total


__all__ = ["TargetSpec", "ReconcileOutcome", "reconcile"]
