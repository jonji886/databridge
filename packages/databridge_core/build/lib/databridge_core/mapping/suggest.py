"""映射建议、冲突检测、覆盖率。

全部是纯函数：输入源字段/目标字段/已审批映射，输出建议与冲突，不碰任何存储。

**LLM 与确定性基线分离**：``suggest_mappings`` 只产出确定性结果。
如果调用方要接 LLM，应把 ``ai_confidence`` / ``ai_reason`` 单独填进
:class:`Proposal`，并保持 ``confidence`` 仍是确定性分数——**不要把模型自报的
置信度当作真实概率**，也不要用它直接排序。

字段可以是 :class:`~databridge_core.types.FieldSpec`，也可以是 Workbench 那样的
普通 dict（含 ``name`` / ``type`` 或 ``inferred_type`` / ``samples``）。
两种都支持，取值统一走下面的辅助函数。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..types import FieldMapping, FieldSpec, MappingConflict, Proposal
from .scoring import HIGH_CONFIDENCE, competitive_margin, rank_candidates, type_risk

COMPETITIVE_MARGIN_THRESHOLD = 0.1
"""第一名领先不到 0.1 分时视为竞争，必须人工确认。"""


def _name_of(obj: Any) -> str:
    if isinstance(obj, Mapping):
        return str(obj.get("name") or "")
    return str(getattr(obj, "name", "") or "")


def _source_type_of(obj: Any) -> str:
    if isinstance(obj, Mapping):
        return str(obj.get("inferred_type") or obj.get("type") or "string")
    return str(getattr(obj, "type", "") or "string")


def _target_type_of(obj: Any) -> str:
    if isinstance(obj, Mapping):
        return str(obj.get("type") or "string")
    return str(getattr(obj, "type", "") or "string")


def suggest_mappings(
    source_fields: Sequence[Any],
    target_fields: Sequence[Any],
    synonyms: Mapping[str, Sequence[str]] | None = None,
    *,
    business_context: str = "",
    exclude_targets: Sequence[str] = (),
) -> list[Proposal]:
    """为每个源字段给出最佳目标字段建议。

    ``exclude_targets`` 是已被人工审批占用的目标字段，不会再被建议。
    """
    excluded = set(exclude_targets)
    proposals: list[Proposal] = []
    claimed: dict[str, list[str]] = {}

    for source in source_fields:
        src_name = _name_of(source)
        if not src_name:
            continue
        ranked = [c for c in rank_candidates(source, target_fields, synonyms, business_context) if c.target_field not in excluded]
        if not ranked:
            continue

        top = ranked[0]
        margin = competitive_margin(ranked)
        src_type = _source_type_of(source)
        target = next((t for t in target_fields if _name_of(t) == top.target_field), None)
        tgt_type = _target_type_of(target) if target is not None else "string"

        reasons = [top.reason]
        if len(ranked) > 1 and margin < COMPETITIVE_MARGIN_THRESHOLD:
            reasons.append(f"与「{ranked[1].target_field}」分差仅 {margin:.2f}，需人工决策")
        if top.score < HIGH_CONFIDENCE:
            reasons.append(f"置信度 {top.score:.2f} 未达 {HIGH_CONFIDENCE}")

        proposals.append(
            Proposal(
                source_field=src_name,
                target_field=top.target_field,
                confidence=top.score,
                reason="；".join(r for r in reasons if r),
                method="NAME_MATCH",
                requires_confirmation=True,
                type_risk=type_risk(src_type, tgt_type),
            )
        )
        claimed.setdefault(top.target_field, []).append(src_name)

    # 多个源字段抢同一个目标：全部标为需确认
    for proposal in proposals:
        rivals = claimed.get(proposal.target_field, [])
        if len(rivals) > 1:
            proposal.requires_confirmation = True
            proposal.reason = f"{proposal.reason}；多个源字段竞争同一目标（{', '.join(sorted(rivals))}），需人工决策"
    return proposals


def detect_conflicts(mappings: Sequence[FieldMapping]) -> list[MappingConflict]:
    """找出"同一目标字段被多个源字段占用"的冲突。

    这是真实踩过的坑：「是否主联系人」被建议到 ``contact_name``，与「联系人姓名」
    同时审批通过，清洗时后写的覆盖先写的，16 行联系人姓名变成布尔值。
    """
    grouped: dict[str, list[str]] = {}
    for m in mappings:
        grouped.setdefault(m.target_field, []).append(m.source_field or "(常量)")
    return [
        MappingConflict(target_field=field, source_fields=sources)
        for field, sources in sorted(grouped.items())
        if len(sources) > 1
    ]


def compute_coverage(
    target_fields: Sequence[Any],
    approved_targets: Sequence[str],
    pending_count: int = 0,
    rejected_count: int = 0,
) -> dict[str, Any]:
    """计算映射覆盖率与是否可进入下一步。"""
    approved = set(approved_targets)
    names = [n for n in (_name_of(f) for f in target_fields) if n]
    required = [n for n, f in ((_name_of(f), f) for f in target_fields) if n and _is_required(f)]
    missing_required = [f for f in required if f not in approved]
    return {
        "target_fields": len(names),
        "mapped": len([n for n in names if n in approved]),
        "required": required,
        "missing_required": missing_required,
        "pending": pending_count,
        "rejected": rejected_count,
        "ready": not missing_required,
    }


def _is_required(obj: Any) -> bool:
    if isinstance(obj, Mapping):
        return bool(obj.get("required"))
    return bool(getattr(obj, "required", False))


def unmapped_source_fields(
    source_fields: Sequence[Any],
    proposals: Sequence[Proposal],
) -> list[str]:
    """既没有候选、也没有被使用到的源字段——通常是脏列或需要人工处理。"""
    suggested = {p.source_field for p in proposals}
    return [n for n in (_name_of(s) for s in source_fields) if n and n not in suggested]


def unmapped_target_fields(
    target_fields: Sequence[Any],
    proposals: Sequence[Proposal],
) -> list[str]:
    """没有任何源字段指向的目标字段。必填项缺席时会阻塞后续步骤。"""
    claimed = {p.target_field for p in proposals}
    return [n for n in (_name_of(f) for f in target_fields) if n and n not in claimed]


__all__ = [
    "COMPETITIVE_MARGIN_THRESHOLD",
    "suggest_mappings",
    "detect_conflicts",
    "compute_coverage",
    "unmapped_source_fields",
    "unmapped_target_fields",
]
