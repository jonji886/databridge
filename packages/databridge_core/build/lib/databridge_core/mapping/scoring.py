"""候选评分与排序。

评分公式（确定性，不含随机）：

    score = 名称相似度 × 类型兼容系数  (+ 枚举命中加成 0.05，上限 1.0)

名称相似度取「目标名 + 别名 + 同义词」里的最高值。类型系数见 ``compat``。

**置信度的口径**：这个分数是"字段名像不像 + 类型能不能直接放"，不是正确率。
0.9 不代表 90% 概率映射正确。因此低于阈值或存在竞争候选时必须人工确认。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..types import Candidate, FieldSpec
from .compat import BOOL_VALUES, infer_boolean_from_samples, type_factor, type_risk
from .similarity import similarity

MIN_CANDIDATE_SCORE = 0.35
"""低于此分数的候选不返回——噪音太多，反而干扰人工判断。"""

HIGH_CONFIDENCE = 0.85
"""达到此分数可视为"字段名高度吻合"，仍需确认但优先级最高。"""


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _field_name(obj: Any) -> str:
    return str(_get(obj, "name") or "")


def score_field(
    source_field: Mapping[str, Any] | Any,
    target_field: FieldSpec | Mapping[str, Any],
    synonyms: Mapping[str, Sequence[str]] | None = None,
    business_context: str = "",
) -> Candidate | None:
    """给一个（源字段, 目标字段）对打分。不相关时返回 None。"""
    synonyms = synonyms or {}
    name = _field_name(source_field)
    tname = _field_name(target_field)
    if not name or not tname:
        return None

    aliases: list[str] = [tname]
    aliases.extend(str(a) for a in (_get(target_field, "aliases") or ()))
    aliases.extend(str(a) for a in synonyms.get(tname, ()))

    best = 0.0
    best_alias = ""
    for alias in aliases:
        if not alias:
            continue
        s = similarity(name, alias)
        if s > best:
            best, best_alias = s, alias

    if best >= 0.999:
        reason = f"字段名与目标字段「{best_alias}」标准化后完全一致"
    elif best >= HIGH_CONFIDENCE:
        reason = f"字段名与目标字段「{best_alias}」高度相似（{best:.2f}）"
    elif best >= 0.6:
        reason = f"字段名与目标字段「{best_alias}」存在部分语义重合（{best:.2f}）"
    else:
        reason = ""

    src_type = str(_get(source_field, "inferred_type", "string") or "string")
    samples = [str(x) for x in (_get(source_field, "samples") or ()) if str(x).strip()]
    # 值语义优先于列名推断：全是 是/否/Y/N 就该按布尔比较兼容性
    if src_type in ("string", "enum") and infer_boolean_from_samples(samples):
        src_type = "boolean"

    target_type = str(_get(target_field, "type", "string") or "string")
    factor, type_note = type_factor(src_type, target_type)
    score = best * factor
    if type_note and best >= 0.6:
        reason = f"{reason}；{type_note}"

    enum = _get(target_field, "enum")
    if samples and enum:
        hits = sum(1 for s in samples if s in enum)
        if hits:
            score = min(1.0, score + 0.05)
            reason = f"{reason}；样例值命中目标枚举（{hits}/{len(samples)}）"

    if not reason:
        return None
    return Candidate(tname, min(score, 1.0), reason)


def rank_candidates(
    source_field: Mapping[str, Any] | Any,
    target_fields: Sequence[FieldSpec | Mapping[str, Any]],
    synonyms: Mapping[str, Sequence[str]] | None = None,
    business_context: str = "",
    *,
    limit: int | None = None,
) -> list[Candidate]:
    """按分数降序返回候选。同分时按目标字段名排序，保证结果稳定。"""
    scored: list[Candidate] = []
    for target in target_fields:
        cand = score_field(source_field, target, synonyms, business_context)
        if cand and cand.score > MIN_CANDIDATE_SCORE:
            scored.append(cand)
    scored.sort(key=lambda c: (-c.score, c.target_field))
    return scored[:limit] if limit else scored


def competitive_margin(candidates: Sequence[Candidate]) -> float:
    """第一名与第二名的分差。差值小说明存在竞争，必须人工确认。"""
    if len(candidates) < 2:
        return 1.0
    return round(candidates[0].score - candidates[1].score, 4)


__all__ = [
    "MIN_CANDIDATE_SCORE",
    "HIGH_CONFIDENCE",
    "BOOL_VALUES",
    "score_field",
    "rank_candidates",
    "competitive_margin",
    "type_risk",
]
