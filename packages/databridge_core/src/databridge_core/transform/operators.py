"""转换算子目录、配置校验与执行。

规则执行是**确定性**的：同一输入 + 同一规则链 → 同一输出，无随机、无时间依赖。
不执行任意 Python 代码；表达式走 ``expression`` 的 AST 白名单。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from ..dates import parse_date
from ..exceptions import RuleConfigError, SandboxError, TransformError
from .context import TransformContext
from .expression import CompiledExpression, _norm_code, _phone_norm, to_bool
from .numbers import parse_decimal

MAX_VALUE_LENGTH = 2000

RULE_CATALOG: dict[str, dict[str, Any]] = {
    "trim": {"label": "去空格", "config": {}},
    "lower": {"label": "转小写", "config": {}},
    "upper": {"label": "转大写", "config": {}},
    "default": {"label": "空值默认", "config": {"value": "any"}},
    "regex_replace": {"label": "正则替换", "config": {"pattern": "str", "replacement": "str"}},
    "enum_map": {
        "label": "枚举映射",
        "config": {"mapping": "object", "case_insensitive": "bool", "default": "str|null", "on_unknown": "keep|error"},
    },
    "date_parse": {
        "label": "日期解析",
        "config": {"formats": "list", "as_datetime": "bool", "allow_unix_timestamp": "bool"},
    },
    "number_parse": {"label": "数字解析", "config": {"quantize": "str", "default": "str", "percent": "bool"}},
    "currency_parse": {"label": "金额规范化", "config": {"quantize": "str", "default": "str"}},
    "boolean_parse": {"label": "布尔解析", "config": {"strict": "bool"}},
    "phone_normalize": {"label": "手机号标准化", "config": {}},
    "normalize_code": {"label": "编码标准化", "config": {"prefix": "str", "width": "int"}},
    "multi_value_split": {"label": "多值拆分", "config": {"separator": "str", "join": "str", "index": "int"}},
    "concat": {"label": "字段合并", "config": {"fields": "list", "separator": "str"}},
    "lookup": {
        "label": "关联查找",
        "config": {"dataset": "str", "key_field": "str", "value_field": "str", "fallback": "str"},
    },
    "expression": {"label": "受控表达式", "config": {"expr": "str"}},
}

NUMERIC_RULES = {"number_parse", "currency_parse"}


def validate_config(rule_type: str, config: dict[str, Any], allowed_fields: set[str] | None = None) -> None:
    """校验单条规则配置。**不执行**，只做静态检查。"""
    if rule_type not in RULE_CATALOG:
        raise RuleConfigError(
            f"未知的规则类型: {rule_type}",
            hint=f"可用规则: {', '.join(sorted(RULE_CATALOG))}",
        )
    if not isinstance(config, dict):
        raise RuleConfigError("规则 config 必须是对象")

    if rule_type == "regex_replace":
        pattern = config.get("pattern")
        if not pattern or not isinstance(pattern, str):
            raise RuleConfigError("regex_replace 需要 pattern")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise RuleConfigError(f"正则表达式非法: {exc}", hint="检查转义与括号配对") from exc

    if rule_type == "enum_map":
        mapping = config.get("mapping")
        if not isinstance(mapping, dict) or not mapping:
            raise RuleConfigError("enum_map 需要非空 mapping")
        on_unknown = config.get("on_unknown", "keep")
        if on_unknown not in ("keep", "error"):
            raise RuleConfigError("enum_map.on_unknown 只能是 keep 或 error")

    if rule_type == "concat":
        fields = config.get("fields")
        if not isinstance(fields, list) or not fields:
            raise RuleConfigError("concat 需要 fields 列表")
        if allowed_fields:
            unknown = [f for f in fields if f not in allowed_fields]
            if unknown:
                raise RuleConfigError(
                    f"concat 引用了不存在的字段: {unknown}",
                    hint="fields 必须使用源表的列名",
                )

    if rule_type == "expression":
        expr = config.get("expr")
        if not isinstance(expr, str) or not expr.strip():
            raise RuleConfigError("expression 需要 expr")
        try:
            CompiledExpression(expr, (allowed_fields or set()) | {"value"})
        except SandboxError as exc:
            raise RuleConfigError(f"表达式未通过沙箱校验: {exc}") from exc

    if rule_type == "lookup":
        for key in ("dataset", "key_field", "value_field"):
            if not config.get(key):
                raise RuleConfigError(f"lookup 缺少 {key}")

    if rule_type == "normalize_code":
        width = config.get("width", 6)
        if not isinstance(width, int) or width < 1 or width > 20:
            raise RuleConfigError("normalize_code.width 必须在 1-20")

    if rule_type in NUMERIC_RULES:
        q = config.get("quantize", "0.01")
        try:
            Decimal(str(q))
        except Exception as exc:  # noqa: BLE001
            raise RuleConfigError("quantize 必须是合法小数") from exc


def apply_rule(
    rule_type: str,
    config: dict[str, Any],
    value: Any,
    row: dict[str, Any],
    ctx: TransformContext,
) -> Any:
    """对单个值执行一条规则。失败抛 ``TransformError``（可隔离）。"""
    if rule_type == "trim":
        return value.strip() if isinstance(value, str) else value
    if rule_type == "lower":
        return value.lower() if isinstance(value, str) else value
    if rule_type == "upper":
        return value.upper() if isinstance(value, str) else value
    if rule_type == "default":
        return config.get("value") if value in (None, "") else value

    if rule_type == "regex_replace":
        if value is None:
            return None
        return re.sub(str(config["pattern"]), str(config.get("replacement", "")), str(value))

    if rule_type == "enum_map":
        if value is None or value == "":
            fallback = config.get("default")
            return fallback if fallback not in (None, "") else value
        mapping: dict[str, Any] = config["mapping"]
        text = str(value).strip()
        if config.get("case_insensitive"):
            lowered = {str(k).strip().lower(): v for k, v in mapping.items()}
            if text.lower() in lowered:
                return lowered[text.lower()]
        if text in mapping:
            return mapping[text]
        fallback = config.get("default")
        if fallback not in (None, ""):
            return fallback
        if config.get("on_unknown", "keep") == "error":
            raise TransformError(
                f"枚举值未映射: {text[:40]}",
                hint=f"在 mapping 中补充该值，或把 on_unknown 改为 keep",
            )
        return text

    if rule_type == "date_parse":
        allow_unix = config.get("allow_unix_timestamp", ctx.allow_unix_timestamp)
        return parse_date(
            value,
            config.get("formats"),
            as_datetime=bool(config.get("as_datetime")),
            allow_unix_timestamp=bool(allow_unix),
        )

    if rule_type in NUMERIC_RULES:
        if value is None or value == "":
            default = config.get("default")
            if default in (None, ""):
                return None
            d = parse_decimal(default)
        else:
            d = parse_decimal(value)
            if d is None:
                raise TransformError(
                    f"无法解析数字: {str(value)[:40]}",
                    hint="先用 regex_replace 清除单位或文本，或把该列标为文本类型",
                )
            if config.get("percent") and isinstance(value, str) and not value.strip().endswith("%"):
                d = d / Decimal(100)
        if d is None:
            return None
        quant = Decimal(str(config.get("quantize", "0.01")))
        return d.quantize(quant)

    if rule_type == "boolean_parse":
        # strict=True 使用严格词表（true/1/yes/y/是）；默认扩展词表额外认「有/无」，
        # 与既有 Workbench 数据兼容。两种模式下"无法判定"都返回 None 并报错，
        # 绝不把任意非空字符串当 True。
        result = to_bool(value, extended=not config.get("strict", False))
        if result is None and value not in (None, ""):
            raise TransformError(
                f"无法解析布尔值: {str(value)[:40]}",
                hint="布尔列只接受 true/false/1/0/yes/no/y/n/是/否",
            )
        return result

    if rule_type == "phone_normalize":
        return _phone_norm(value)

    if rule_type == "normalize_code":
        return _norm_code(value, config.get("prefix", "C"), int(config.get("width", 6)))

    if rule_type == "multi_value_split":
        if value is None or value == "":
            return None
        sep = config.get("separator", "|")
        parts = [p.strip() for p in str(value).split(sep) if p.strip()]
        if "index" in config:
            idx = int(config["index"])
            return parts[idx] if 0 <= idx < len(parts) else None
        return config.get("join", " / ").join(parts)

    if rule_type == "concat":
        fields = config.get("fields", [])
        sep = config.get("separator", "")
        parts = [str(row.get(f)).strip() for f in fields if row.get(f) not in (None, "")]
        return sep.join(parts) if parts else None

    if rule_type == "lookup":
        if config.get("only_if_empty") and value not in (None, ""):
            return value
        dataset = str(config["dataset"])
        table = ctx.lookups.get(dataset, {})
        key_field = config.get("key_field")
        key_value = row.get(key_field) if key_field and key_field in row else value
        if key_value in (None, ""):
            return value if config.get("fallback_to_value") else config.get("fallback")
        found = table.get(str(key_value).strip())
        if found is None:
            return value if config.get("fallback_to_value") else config.get("fallback")
        return found

    if rule_type == "expression":
        return ctx.expression(str(config["expr"])).evaluate({"value": value, **row})

    raise TransformError(f"未知规则类型 {rule_type}")


def safe_preview(value: Any, limit: int = 80) -> Any:
    """把值截断成可写日志/可序列化的形式。"""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…"
    return value


__all__ = [
    "MAX_VALUE_LENGTH",
    "RULE_CATALOG",
    "NUMERIC_RULES",
    "validate_config",
    "apply_rule",
    "safe_preview",
]
