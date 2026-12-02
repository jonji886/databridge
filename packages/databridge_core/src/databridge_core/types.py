"""输入输出 DTO。

全部使用标准库 ``dataclasses``，不依赖 pydantic。原因：pydantic 的 v2 与
Python 3.13+ 存在版本耦合，且模型校验会引入不必要的运行期开销；core 的
输入来自 JSON 文件或调用方代码，用 ``from_dict`` 显式转换更可控。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Iterator, Mapping, Sequence

Record = Mapping[str, Any]
"""一行数据：列名 → 原始值。值可以是 str / int / float / Decimal / date / datetime / bool / None。"""

Scalar = str | int | float | Decimal | bool | date | datetime | None


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class FieldSpec:
    """目标字段声明。对应 Workbench ``adapters/base.py`` 的 ``f()`` 产物。"""

    name: str
    type: str = "string"
    required: bool = False
    max_length: int | None = None
    precision: int | None = None
    scale: int = 2
    enum: tuple[str, ...] | None = None
    aliases: tuple[str, ...] = ()
    pii: bool = False
    description: str = ""
    currency: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FieldSpec":
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("FieldSpec 缺少 name")
        enum = data.get("enum")
        aliases = data.get("aliases")
        return cls(
            name=name,
            type=str(data.get("type") or "string"),
            required=bool(data.get("required", False)),
            max_length=_opt_int(data.get("max_length")),
            precision=_opt_int(data.get("precision")),
            scale=int(data.get("scale", 2) or 2),
            enum=tuple(str(x) for x in enum) if enum else None,
            aliases=tuple(str(x) for x in aliases) if aliases else (),
            pii=bool(data.get("pii", False)),
            description=str(data.get("description") or ""),
            currency=data.get("currency"),
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "type": self.type, "required": self.required}
        if self.max_length is not None:
            out["max_length"] = self.max_length
        if self.precision is not None:
            out["precision"] = self.precision
        if self.type == "decimal":
            out["scale"] = self.scale
        if self.enum:
            out["enum"] = list(self.enum)
        if self.aliases:
            out["aliases"] = list(self.aliases)
        if self.pii:
            out["pii"] = True
        if self.description:
            out["description"] = self.description
        if self.currency:
            out["currency"] = self.currency
        return out


@dataclass(frozen=True)
class FieldMapping:
    """一条字段映射。``source_field`` 为 None 表示常量或纯表达式生成。"""

    source_field: str | None
    target_field: str

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FieldMapping":
        target = str(data.get("target_field") or "").strip()
        if not target:
            raise ValueError("FieldMapping 缺少 target_field")
        source = data.get("source_field")
        return cls(source_field=str(source).strip() if source else None, target_field=target)


# --------------------------------------------------------------------------- #
# 读取结果
# --------------------------------------------------------------------------- #
@dataclass
class ColumnProfileSeed:
    """读取阶段对列的最小描述，供 build_fields 使用。"""

    name: str
    index: int
    inferred_type: str = "string"
    type_confidence: float = 0.0
    nullable: bool = True


@dataclass
class Table:
    """一次读取的结果。

    ``rows`` 是迭代器：调用方可以流式消费，也可以 ``list(table.rows)`` 全量取出。
    迭代器只能消费一次——需要重复遍历时由调用方自行 ``list()``。

    用 ``with load_table(...) as table:`` 可确保文件句柄在离开作用域时释放；
    直接使用而不消费完迭代器时，句柄会等到垃圾回收才关闭。
    """

    headers: list[str]
    rows: Iterator[tuple[int, list[str]]]
    encoding: str = "utf-8"
    encoding_confidence: float = 1.0
    sheet: str | None = None
    source: str = ""
    width_mismatches: list[tuple[int, int, int]] = field(default_factory=list)
    """列数与表头不符的行：``(行号, 实际列数, 表头列数)``。

    在**消费 ``rows`` 的过程中**逐步累积，所以 ``list(table.rows)`` 之后读才有值。
    只为「被截断/补齐过」的行记录——多出的单元格已经被丢弃，
    不记录的话调用方无从知道数据走形了。
    """

    def materialize(self) -> list[tuple[int, list[str]]]:
        return list(self.rows)

    def close(self) -> None:
        """关闭底层文件句柄（通过关闭生成器触发其 finally）。"""
        closer = getattr(self.rows, "close", None)
        if callable(closer):
            closer()

    def __enter__(self) -> "Table":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


# --------------------------------------------------------------------------- #
# 转换结果
# --------------------------------------------------------------------------- #
@dataclass
class AppliedRule:
    """单条规则的执行痕迹，用于 lineage。"""

    rule_id: str
    rule_type: str
    version: int
    before: Any
    after: Any


@dataclass
class RowResult:
    """一行数据的转换结果。

    ``errors`` 非空即表示该行应当被隔离，对应字段为 None。
    ``warnings`` 是**不阻断**的提示（例如金额按 scale 舍入），会进报告但不隔离该行。
    """

    values: dict[str, Any]
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    lineage: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class CoercedValue:
    """类型强制的产物。

    ``lossy`` 记录"精度被削减"的事实（例如 2.7 → 2、1000.005 → 1000.00），
    即使调用方允许有损转换，也必须留下痕迹供审计。
    """

    value: Any
    lossy: bool = False
    note: str = ""


# --------------------------------------------------------------------------- #
# 映射结果
# --------------------------------------------------------------------------- #
@dataclass
class Candidate:
    target_field: str
    score: float
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"target_field": self.target_field, "score": round(self.score, 3), "reason": self.reason}


@dataclass
class Proposal:
    """一条映射建议。

    ``confidence`` 是**确定性基线**的分数，口径固定为字段名相似度 × 类型兼容系数。
    它不是一个概率，也不等价于"正确率"。
    """

    source_field: str
    target_field: str
    confidence: float
    reason: str
    method: str = "NAME_MATCH"
    requires_confirmation: bool = True
    type_risk: str = ""
    ai_confidence: float | None = None
    ai_reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "source_field": self.source_field,
            "target_field": self.target_field,
            "confidence": round(self.confidence, 3),
            "reason": self.reason,
            "method": self.method,
            "requires_confirmation": self.requires_confirmation,
        }
        if self.type_risk:
            out["type_risk"] = self.type_risk
        if self.ai_confidence is not None:
            out["ai_suggestion"] = {"confidence": round(self.ai_confidence, 3), "reason": self.ai_reason}
        return out


@dataclass
class MappingConflict:
    target_field: str
    source_fields: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {"target_field": self.target_field, "source_fields": sorted(set(self.source_fields))}


# --------------------------------------------------------------------------- #
# 校验结果
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ValidationRuleSpec:
    """一条质量规则。对应 Workbench ``ValidationRule`` ORM 实体的纯数据版。"""

    code: str
    rule_type: str
    target_fields: tuple[str, ...]
    config: Mapping[str, Any] = field(default_factory=dict)
    severity: str = "ERROR"
    message_template: str = ""
    version: int = 1

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ValidationRuleSpec":
        fields = data.get("target_fields") or ()
        return cls(
            code=str(data.get("code") or ""),
            rule_type=str(data.get("rule_type") or ""),
            target_fields=tuple(str(f) for f in fields),
            config=dict(data.get("config") or {}),
            severity=str(data.get("severity") or "ERROR"),
            message_template=str(data.get("message_template") or ""),
            version=int(data.get("version", 1) or 1),
        )


@dataclass
class Failure:
    """一次校验失败。``row_index`` 是调用方传入的行标识（行号或记录 id）。"""

    row_index: Any
    rule_code: str
    field: str
    message: str
    severity: str = "ERROR"
    details: dict[str, Any] = field(default_factory=dict)
    quarantined: bool = True


@dataclass
class ValidationOutcome:
    total: int = 0
    passed: int = 0
    failed: int = 0
    quarantined: int = 0
    failures: list[Failure] = field(default_factory=list)
    failures_by_rule: dict[str, int] = field(default_factory=dict)
    failures_truncated: int = 0
    """超过明细上限后被省略的失败条数。非 0 时报告要提示明细不全。"""

    def summary(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "quarantined": self.quarantined,
            "failures_by_rule": dict(self.failures_by_rule),
            "failures_truncated": self.failures_truncated,
        }


# --------------------------------------------------------------------------- #
# 画像结果
# --------------------------------------------------------------------------- #
@dataclass
class LengthStats:
    min: int = 0
    p50: int = 0
    p95: int = 0
    max: int = 0
    avg: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"min": self.min, "p50": self.p50, "p95": self.p95, "max": self.max, "avg": self.avg}


@dataclass
class ColumnProfile:
    name: str
    inferred_type: str
    nullable: bool
    null_count: int
    null_ratio: float
    unique_count: int
    duplicate_count: int
    duplicate_ratio: float
    top_values: list[dict[str, Any]]
    length: LengthStats
    format_anomalies: dict[str, Any]
    samples: list[Any]
    pii_suspected: bool = False
    type_confidence: float = 0.0
    truncated: bool = False
    """``truncated`` 为 True 表示唯一值样本在 ``max_distinct`` 上限处被截断，
    ``unique_count`` 此时是**下界**而不是精确值。"""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "inferred_type": self.inferred_type,
            "nullable": self.nullable,
            "null_count": self.null_count,
            "null_ratio": self.null_ratio,
            "unique_count": self.unique_count,
            "duplicate_count": self.duplicate_count,
            "duplicate_ratio": self.duplicate_ratio,
            "top_values": self.top_values,
            "length": self.length.as_dict(),
            "format_anomalies": self.format_anomalies,
            "samples": self.samples,
            "type_confidence": self.type_confidence,
            "pii_suspected": self.pii_suspected,
            "truncated": self.truncated,
        }


@dataclass
class Profile:
    total_rows: int
    columns: list[ColumnProfile]

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_rows": self.total_rows,
            "column_count": len(self.columns),
            "columns": [c.as_dict() for c in self.columns],
        }


def _opt_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


__all__ = [
    "Record",
    "Scalar",
    "FieldSpec",
    "FieldMapping",
    "Table",
    "ColumnProfileSeed",
    "RowResult",
    "AppliedRule",
    "CoercedValue",
    "Candidate",
    "Proposal",
    "MappingConflict",
    "ValidationRuleSpec",
    "Failure",
    "ValidationOutcome",
    "ColumnProfile",
    "Profile",
    "LengthStats",
]
