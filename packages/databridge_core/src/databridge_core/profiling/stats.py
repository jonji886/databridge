"""列画像统计。

**内存有界是硬要求**（审计缺陷 D-09）。原实现里每个非空值都往
``Counter`` 和 ``lengths: list`` 里塞一份，10 万行 × 20 列会吃掉数百 MB 且随行数
线性增长。这里做了三处改造：

1. **唯一值**：``Counter`` 最多记录 ``max_distinct`` 个不同值，超出后只累计
   "未记录的出现次数"。此时 ``unique_count`` 是**下界**，``truncated=True``。
2. **长度统计**：改成"长度值 → 次数"的直方图，桶数取决于字符串长度的取值个数，
   与行数无关。超长值归入 ``over_limit`` 桶。
3. **样例**：固定上限，且去重。

统计口径在输出里显式写出，避免调用方把"下界"当成精确值。
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Mapping, Sequence

from ..security.pii import is_pii_field, mask_value
from ..types import ColumnProfile, FieldSpec, LengthStats, Profile
from .anomaly import anomaly_check

MAX_DISTINCT_DEFAULT = 1000
"""单列最多记录多少个不同值。超过即转为下界统计。"""

LENGTH_HISTOGRAM_LIMIT = 4096
"""长度超过此值的字符串统一归入溢出桶，保证直方图桶数有界。"""

TOP_N_DEFAULT = 5
SAMPLE_LIMIT = 5
ANOMALY_SAMPLE_LIMIT = 3


def _field_name(field: Any) -> str:
    if isinstance(field, Mapping):
        return str(field.get("name") or "")
    return str(getattr(field, "name", "") or "")


def _field_type(field: Any) -> str:
    if isinstance(field, Mapping):
        return str(field.get("inferred_type") or field.get("type") or "string")
    return str(getattr(field, "type", "") or "string")


def _field_confidence(field: Any) -> float:
    """推断置信度。dict 形式（Workbench）带 ``type_confidence``，FieldSpec 没有。"""
    if isinstance(field, Mapping):
        try:
            return float(field.get("type_confidence") or 0.0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _percentile(histogram: Mapping[int, int], total: int, p: float) -> int:
    """从长度直方图取分位数（整数，向下取）。"""
    if total <= 0:
        return 0
    target = max(1, int(round(total * p)))
    seen = 0
    for length in sorted(histogram):
        seen += histogram[length]
        if seen >= target:
            return length
    return max(histogram) if histogram else 0


def profile_records(
    fields: Sequence[Any],
    records: Iterable[Mapping[str, Any]],
    *,
    max_distinct: int = MAX_DISTINCT_DEFAULT,
    top_n: int = TOP_N_DEFAULT,
    mask_pii: bool = True,
) -> Profile:
    """对记录流做列画像。

    ``records`` 可以是生成器，函数只遍历一次。
    """
    names = [_field_name(f) for f in fields]
    types = {_field_name(f): _field_type(f) for f in fields}

    null_counts = dict.fromkeys(names, 0)
    counters: dict[str, Counter] = {n: Counter() for n in names}
    omitted: dict[str, int] = dict.fromkeys(names, 0)
    histograms: dict[str, Counter] = {n: Counter() for n in names}
    overflow: dict[str, int] = dict.fromkeys(names, 0)
    # min/max/avg 精确累加，O(1) 内存——直方图只用于分位数，不能拿它算均值
    length_sum: dict[str, int] = dict.fromkeys(names, 0)
    length_min: dict[str, int] = {}
    length_max: dict[str, int] = {}
    length_total: dict[str, int] = dict.fromkeys(names, 0)
    samples: dict[str, list[str]] = {n: [] for n in names}
    anomalies: dict[str, int] = dict.fromkeys(names, 0)
    anomaly_samples: dict[str, list[str]] = {n: [] for n in names}

    total = 0
    for record in records:
        total += 1
        for name in names:
            raw = record.get(name)
            value = "" if raw is None else str(raw).strip()
            if value == "":
                null_counts[name] += 1
                continue

            counter = counters[name]
            if value in counter or len(counter) < max_distinct:
                counter[value] += 1
            else:
                omitted[name] += 1

            length = len(value)
            if length > LENGTH_HISTOGRAM_LIMIT:
                overflow[name] += 1
            else:
                histograms[name][length] += 1
            length_sum[name] += length
            length_total[name] += 1
            if name not in length_min or length < length_min[name]:
                length_min[name] = length
            if name not in length_max or length > length_max[name]:
                length_max[name] = length

            if len(samples[name]) < SAMPLE_LIMIT and value not in samples[name]:
                samples[name].append(value)

            if anomaly_check(types[name], value):
                anomalies[name] += 1
                if len(anomaly_samples[name]) < ANOMALY_SAMPLE_LIMIT:
                    anomaly_samples[name].append(value[:80])

    columns: list[ColumnProfile] = []
    for field in fields:
        name = _field_name(field)
        pii = is_pii_field(name) or types[name] in ("phone", "email")
        counter = counters[name]
        truncated = omitted[name] > 0

        unique_count = len(counter) + (1 if truncated else 0)
        duplicate_count = sum(c - 1 for c in counter.values() if c > 1)
        hist = dict(histograms[name])
        recorded_lengths = sum(hist.values())

        top_values = [
            {"value": mask_value(name, v) if (mask_pii and pii) else v, "count": c}
            for v, c in counter.most_common(top_n)
        ]

        _mask = (lambda s: mask_value(name, s)) if (mask_pii and pii) else (lambda s: s)
        n_lengths = length_total[name]
        columns.append(
            ColumnProfile(
                name=name,
                inferred_type=types[name],
                nullable=null_counts[name] > 0,
                null_count=null_counts[name],
                null_ratio=round(null_counts[name] / total, 4) if total else 0.0,
                unique_count=unique_count,
                duplicate_count=duplicate_count,
                duplicate_ratio=round(duplicate_count / total, 4) if total else 0.0,
                top_values=top_values,
                length=LengthStats(
                    min=length_min.get(name, 0),
                    p50=_percentile(hist, recorded_lengths, 0.5),
                    p95=_percentile(hist, recorded_lengths, 0.95),
                    max=length_max.get(name, 0),
                    avg=round(length_sum[name] / n_lengths, 2) if n_lengths else 0.0,
                ),
                format_anomalies={
                    "count": anomalies[name],
                    "ratio": round(anomalies[name] / total, 4) if total else 0.0,
                    "samples": [_mask(s) for s in anomaly_samples[name]],
                },
                samples=[_mask(s) for s in samples[name]],
                pii_suspected=pii,
                truncated=truncated,
                type_confidence=_field_confidence(field),
            )
        )

    return Profile(total_rows=total, columns=columns)


def profile_columns_summary(profile: Profile) -> dict[str, Any]:
    """给 CLI 输出的精简摘要。"""
    return {
        "total_rows": profile.total_rows,
        "column_count": len(profile.columns),
        "columns_with_nulls": sum(1 for c in profile.columns if c.null_count),
        "columns_with_anomalies": sum(1 for c in profile.columns if c.format_anomalies["count"]),
        "columns_truncated": sum(1 for c in profile.columns if c.truncated),
        "pii_columns": [c.name for c in profile.columns if c.pii_suspected],
    }


__all__ = [
    "MAX_DISTINCT_DEFAULT",
    "LENGTH_HISTOGRAM_LIMIT",
    "profile_records",
    "profile_columns_summary",
]
