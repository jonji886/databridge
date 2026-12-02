"""受控表达式沙箱与布尔词表。"""

from __future__ import annotations

import pytest

from databridge_core.exceptions import SandboxError
from databridge_core.transform import (
    FUNCS,
    CompiledExpression,
    to_bool,
    validate_expression,
)


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os').system('echo hacked')",
        "open('/etc/passwd').read()",
        "value.__class__",
        "value[0]",
        "(lambda: 1)()",
        "[x for x in range(10)]",
        "value and __builtins__",
        "a.b.c",
    ],
)
def test_sandbox_rejects_dangerous_expressions(expr):
    with pytest.raises(SandboxError):
        validate_expression(expr, {"value"})


def test_sandbox_allows_conditional_expression():
    """IfExp 是白名单内的语法，应当允许。"""
    assert validate_expression("1 if value else 2", {"value"}) is not None


def test_sandbox_allows_whitelisted_functions():
    compiled = CompiledExpression("upper(strip(value)) + norm_code(value)", {"value"})
    assert compiled.evaluate({"value": " 12 "}) == "12C000012"


def test_unknown_field_rejected():
    with pytest.raises(SandboxError):
        CompiledExpression("unknown_field + 1", {"value"})


def test_func_catalog_does_not_expose_eval():
    assert "eval" not in FUNCS and "exec" not in FUNCS and "open" not in FUNCS


def test_int_strict_rejects_fractional():
    compiled = CompiledExpression("int_strict(value)", {"value"})
    with pytest.raises(SandboxError):
        compiled.evaluate({"value": "2.7"})
    assert compiled.evaluate({"value": "3"}) == 3


def test_legacy_int_still_truncates():
    """``int`` 保持历史语义，避免破坏既有 Workbench 规则。"""
    assert CompiledExpression("int(value)", {"value"}).evaluate({"value": "2.7"}) == 2


def test_to_bool_strict_vocabulary():
    for token in ("true", "1", "yes", "y", "是"):
        assert to_bool(token) is True
    for token in ("false", "0", "no", "n", "否"):
        assert to_bool(token) is False
    assert to_bool("有") is None  # 严格模式不认
    assert to_bool("maybe") is None
    assert to_bool("") is None


def test_to_bool_extended_vocabulary():
    assert to_bool("有", extended=True) is True
    assert to_bool("无", extended=True) is False


def test_expression_length_limit():
    with pytest.raises(SandboxError):
        validate_expression("1+" * 300 + "1", {"value"})


def test_cache_reuses_compiled_expression():
    from databridge_core.transform import TransformContext

    ctx = TransformContext(allowed_fields={"value"})
    assert ctx.expression("value + 1") is ctx.expression("value + 1")
