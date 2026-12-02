"""核对：文件级 6 维度 + 可复用的差异构件。

对外主入口：

    from databridge_core.reconciliation import reconcile, TargetSpec
"""

from __future__ import annotations

from .common import (
    DIMENSIONS,
    DIFFERENCE_TYPES,
    Collector,
    blank,
    make_check,
    masked,
    natural_key_of,
    norm,
    rule_violation,
    type_ok,
    value_conforms,
    values_equal,
)
from .file_level import ReconcileOutcome, TargetSpec, reconcile

__all__ = [
    "reconcile",
    "TargetSpec",
    "ReconcileOutcome",
    "Collector",
    "DIMENSIONS",
    "DIFFERENCE_TYPES",
    "norm",
    "blank",
    "masked",
    "natural_key_of",
    "type_ok",
    "value_conforms",
    "values_equal",
    "rule_violation",
    "make_check",
]
