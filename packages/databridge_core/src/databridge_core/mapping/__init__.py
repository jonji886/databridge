"""字段映射：相似度、类型兼容、候选排序、冲突检测。

对外主入口：

    from databridge_core.mapping import suggest_mappings, detect_conflicts, compute_coverage
"""

from __future__ import annotations

from ..types import Candidate, FieldMapping, FieldSpec, MappingConflict, Proposal
from .compat import (
    BOOL_VALUES,
    LOSSY_TARGETS,
    TYPE_COMPAT,
    infer_boolean_from_samples,
    type_factor,
    type_risk,
)
from .scoring import (
    HIGH_CONFIDENCE,
    MIN_CANDIDATE_SCORE,
    competitive_margin,
    rank_candidates,
    score_field,
)
from .similarity import normalize, similarity, tokens
from .suggest import (
    COMPETITIVE_MARGIN_THRESHOLD,
    compute_coverage,
    detect_conflicts,
    suggest_mappings,
    unmapped_source_fields,
    unmapped_target_fields,
)

__all__ = [
    "normalize",
    "tokens",
    "similarity",
    "TYPE_COMPAT",
    "BOOL_VALUES",
    "LOSSY_TARGETS",
    "type_factor",
    "type_risk",
    "infer_boolean_from_samples",
    "score_field",
    "rank_candidates",
    "competitive_margin",
    "MIN_CANDIDATE_SCORE",
    "HIGH_CONFIDENCE",
    "suggest_mappings",
    "detect_conflicts",
    "compute_coverage",
    "unmapped_source_fields",
    "unmapped_target_fields",
    "COMPETITIVE_MARGIN_THRESHOLD",
    "Candidate",
    "Proposal",
    "FieldMapping",
    "FieldSpec",
    "MappingConflict",
]
