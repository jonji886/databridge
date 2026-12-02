"""质量校验：8 类规则，纯函数执行。

对外主入口：

    from databridge_core.validation import validate_rows, prepare_rules
"""

from __future__ import annotations

from ..types import Failure, ValidationOutcome, ValidationRuleSpec
from .catalog import (
    ALIASES,
    VALIDATION_TYPES,
    canonical_rule_type,
    rule_expression,
    validate_rule_config,
)
from .rules import build_unique_counts, check_rule, detail, is_empty
from .runner import (
    DEFAULT_MAX_FAILURES,
    identity_check,
    prepare_rules,
    validate_rows,
    validate_stream,
)

__all__ = [
    "VALIDATION_TYPES",
    "ALIASES",
    "canonical_rule_type",
    "validate_rule_config",
    "rule_expression",
    "is_empty",
    "detail",
    "check_rule",
    "build_unique_counts",
    "prepare_rules",
    "validate_rows",
    "validate_stream",
    "identity_check",
    "DEFAULT_MAX_FAILURES",
    "ValidationRuleSpec",
    "ValidationOutcome",
    "Failure",
]
