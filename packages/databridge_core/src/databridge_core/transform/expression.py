"""受控表达式求值。

安全模型：**白名单 AST** + 空 ``__builtins__`` + 函数名白名单。

表达式先解析成 AST，逐节点检查类型；只允许算术/比较/布尔运算、条件表达式、
字面量列表/元组、以及 ``FUNCS`` 里的函数调用。属性访问、下标、推导式、lambda、
赋值、import 一律拒绝。通过校验后才 ``compile`` 并 ``eval``，globals 里没有
任何内置函数，locals 只有白名单函数与调用方传入的字段值。

这不是"限制版的 Python"，而是"一个只支持四则运算和固定函数的小语言"。
"""

from __future__ import annotations

import ast
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from ..exceptions import SandboxError

MAX_EXPRESSION_LENGTH = 500

# 布尔词表：严格集合是 DataBridge 对外承诺的口径；扩展集合多认「有/无」，
# 用于兼容既有 Workbench 数据。新代码应使用严格集合。
STRICT_TRUE_TOKENS = frozenset({"true", "1", "yes", "y", "是"})
STRICT_FALSE_TOKENS = frozenset({"false", "0", "no", "n", "否"})
EXTENDED_TRUE_TOKENS = STRICT_TRUE_TOKENS | {"有"}
EXTENDED_FALSE_TOKENS = STRICT_FALSE_TOKENS | {"无"}


def _to_decimal(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, bool):
        return Decimal(1 if v else 0)
    try:
        return Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _regex_extract(value: Any, pattern: str, group: int = 0) -> str | None:
    m = re.search(pattern, str(value or ""))
    if not m:
        return None
    try:
        return m.group(group)
    except IndexError:
        return None


def _datefmt(value: Any, formats: Any = None, out: str = "%Y-%m-%d") -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, (date, datetime)):
        return value.strftime(out)
    fmts = formats if isinstance(formats, (list, tuple)) else ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"]
    text = str(value).strip()
    for fmt in fmts:
        try:
            return datetime.strptime(text, fmt).strftime(out)
        except ValueError:
            continue
    return None


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _norm_code(value: Any, prefix: str = "C", width: int = 6) -> str | None:
    if value in (None, ""):
        return None
    digits = _digits(value)
    if not digits:
        return str(value).strip().upper()
    return f"{prefix}{digits.lstrip('0').zfill(width)}"


def _phone_norm(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    text = re.sub(r"[\s\-\(\)]", "", text)
    if text.startswith("+86"):
        text = text[3:]
    elif text.startswith("0086"):
        text = text[4:]
    elif text.startswith("86") and len(text) == 13:
        text = text[2:]
    return text


def to_bool(value: Any, *, extended: bool = False) -> bool | None:
    """布尔解析。无法判定时返回 None，**绝不**把非空字符串当 True。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    text = str(value).strip().lower()
    true_tokens = EXTENDED_TRUE_TOKENS if extended else STRICT_TRUE_TOKENS
    false_tokens = EXTENDED_FALSE_TOKENS if extended else STRICT_FALSE_TOKENS
    if text in true_tokens:
        return True
    if text in false_tokens:
        return False
    return None


def _to_bool(value: Any) -> bool | None:
    """兼容既有 Workbench 语义（多认「有/无」）。"""
    return to_bool(value, extended=True)


def _percent(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    text = str(value).strip()
    is_pct = text.endswith("%")
    text = text.rstrip("%").replace(",", "")
    d = _to_decimal(text)
    if d is None:
        return None
    return d / Decimal(100) if is_pct else d


def _coalesce(*args: Any) -> Any:
    for a in args:
        if a is not None and a != "":
            return a
    return None


def _int_strict(v: Any) -> int | None:
    """严格取整：只接受整数值，拒绝 2.7 这类会被静默截断的输入。"""
    d = _to_decimal(v)
    if d is None:
        return None
    if d != d.to_integral_value():
        raise ValueError(f"不是整数: {v}")
    return int(d)


FUNCS: dict[str, Any] = {
    "len": lambda v: len(str(v or "")),
    "upper": lambda v: str(v).upper() if v is not None else None,
    "lower": lambda v: str(v).lower() if v is not None else None,
    "strip": lambda v: str(v).strip() if v is not None else None,
    "replace": lambda v, a, b: str(v).replace(a, b) if v is not None else None,
    "split": lambda v, sep=None: str(v).split(sep) if v is not None else [],
    # 注意：``int`` 保持历史语义（截断），因为已有 Workbench 规则依赖它。
    # 需要严格行为请用 ``int_strict``，它会对 2.7 抛错而不是返回 2。
    "int": lambda v: int(_to_decimal(v)) if _to_decimal(v) is not None else None,
    "int_strict": _int_strict,
    "float": lambda v: float(_to_decimal(v)) if _to_decimal(v) is not None else None,
    "str": lambda v: None if v is None else str(v),
    "Decimal": _to_decimal,
    "abs": lambda v: abs(v) if isinstance(v, (int, float, Decimal)) else None,
    "min": min,
    "max": max,
    "round": round,
    "coalesce": _coalesce,
    "regex_extract": _regex_extract,
    "datefmt": _datefmt,
    "digits": _digits,
    "norm_code": _norm_code,
    "phone_norm": _phone_norm,
    "to_bool": _to_bool,
    "to_bool_strict": to_bool,
    "percent": _percent,
    "zfill": lambda v, w: str(v).zfill(int(w)) if v is not None else None,
    "concat": lambda *args: "".join(str(a) for a in args if a not in (None, "")),
}

_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.Call,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.IfExp,
    ast.List,
    ast.Tuple,
    ast.And,
    ast.Or,
    ast.Not,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
    ast.FloorDiv,
    ast.USub,
    ast.UAdd,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.Is,
    ast.IsNot,
)

_SAFE_GLOBALS = {"__builtins__": {}, "None": None, "True": True, "False": False}


def validate_expression(expr: str, allowed_names: set[str] | None = None) -> ast.Expression:
    if not expr or len(expr) > MAX_EXPRESSION_LENGTH:
        raise SandboxError("表达式为空或过长", hint=f"表达式长度需在 1~{MAX_EXPRESSION_LENGTH} 字符之间")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise SandboxError(f"表达式语法错误: {exc.msg}", hint="检查括号与运算符是否配对") from exc

    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise SandboxError(
                f"表达式包含不允许的语法: {type(node).__name__}",
                hint="只支持四则运算、比较、布尔运算与白名单函数",
            )
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCS:
                raise SandboxError("表达式调用了未授权的函数", hint=f"可用函数: {', '.join(sorted(FUNCS))}")
            if node.keywords:
                raise SandboxError("函数调用不允许关键字参数")
        if isinstance(node, ast.Name) and node.id not in FUNCS and node.id not in {"None", "True", "False"}:
            if allowed_names is not None and node.id not in allowed_names:
                raise SandboxError(f"表达式引用了未知字段: {node.id}", hint="字段名必须与目标字段完全一致")
        if isinstance(node, ast.Attribute):
            raise SandboxError("不允许属性访问")
    return tree


class CompiledExpression:
    """编译一次、多次求值。同一实例可跨行复用。"""

    __slots__ = ("expr", "tree", "code")

    def __init__(self, expr: str, allowed_names: set[str] | None = None):
        self.expr = expr
        self.tree = validate_expression(expr, allowed_names)
        self.code = compile(self.tree, "<rule>", "eval")

    def evaluate(self, context: dict[str, Any]) -> Any:
        scope = {**FUNCS, **context, "None": None, "True": True, "False": False}
        try:
            return eval(self.code, _SAFE_GLOBALS, scope)  # noqa: S307 - AST 已白名单校验
        except Exception as exc:  # noqa: BLE001
            raise SandboxError(f"表达式执行失败: {exc}") from exc

    def __repr__(self) -> str:
        return f"CompiledExpression({self.expr!r})"


__all__ = [
    "MAX_EXPRESSION_LENGTH",
    "STRICT_TRUE_TOKENS",
    "STRICT_FALSE_TOKENS",
    "EXTENDED_TRUE_TOKENS",
    "EXTENDED_FALSE_TOKENS",
    "FUNCS",
    "to_bool",
    "validate_expression",
    "CompiledExpression",
]
