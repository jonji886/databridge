"""转换引擎：算子、规则链、类型强制。

对外主入口：

    from databridge_core.transform import transform_row, coerce_value, apply_rule
"""

from __future__ import annotations

from .chain import run_chain, test_rule, transform_row
from .coerce import ON_LOSSY_CHOICES, coerce_value
from .context import TransformContext
from .expression import (
    EXTENDED_FALSE_TOKENS,
    EXTENDED_TRUE_TOKENS,
    FUNCS,
    STRICT_FALSE_TOKENS,
    STRICT_TRUE_TOKENS,
    CompiledExpression,
    to_bool,
    validate_expression,
)
from .numbers import expand_quantity, parse_decimal, parse_percent
from .operators import NUMERIC_RULES, RULE_CATALOG, apply_rule, safe_preview, validate_config

__all__ = [
    "TransformContext",
    "transform_row",
    "run_chain",
    "test_rule",
    "coerce_value",
    "ON_LOSSY_CHOICES",
    "apply_rule",
    "validate_config",
    "safe_preview",
    "RULE_CATALOG",
    "NUMERIC_RULES",
    "CompiledExpression",
    "validate_expression",
    "to_bool",
    "FUNCS",
    "STRICT_TRUE_TOKENS",
    "STRICT_FALSE_TOKENS",
    "EXTENDED_TRUE_TOKENS",
    "EXTENDED_FALSE_TOKENS",
    "parse_decimal",
    "parse_percent",
    "expand_quantity",
]
