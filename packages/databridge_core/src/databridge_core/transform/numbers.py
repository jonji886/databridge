"""数值解析。

统一口径：``parse_decimal`` 是 core 内**唯一**的字符串→Decimal 入口。
Workbench 历史上存在三份不同实现（``transform._to_decimal`` 处理货币符号、
``expression._to_decimal`` 只去逗号、``pipeline.coerce_value`` 直接
``Decimal(str(v))`` 不处理千分位），导致同一个 "1,000.00" 在有无转换规则时
结果不同。core 只保留语义最完整的这一份。

为了不破坏既有行为，caret 之类的宽松处理全部在这里，调用方拿到的是
"能解析就解析、不能解析返回 None"，不抛异常——是否报错由调用方决定。
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_CURRENCY_PREFIX = re.compile(r"^[¥$€£]|^[A-Z]{3}\s?", re.IGNORECASE)

_QUANTITY_UNITS = {
    "万": 10_000,
    "萬": 10_000,
    "千": 1_000,
    "亿": 100_000_000,
    "k": 1_000,
    "m": 1_000_000,
    "b": 1_000_000_000,
}
_QUANTITY_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(万|萬|千|亿|k|m|b)\s*$", re.IGNORECASE)


def expand_quantity(text: str) -> str:
    """把 "12.5万" / "1.2k" / "3M" 展开成纯数字字符串。

    只在整个字符串完全匹配时生效，避免把 "10米"、"1月" 这类文本误当数量。
    """
    match = _QUANTITY_RE.match(text)
    if not match:
        return text
    number, unit = match.groups()
    scaled = Decimal(number) * Decimal(_QUANTITY_UNITS[unit.lower()])
    return format(scaled.normalize(), "f")


def parse_decimal(value: object) -> Decimal | None:
    """解析成 Decimal。支持：千分位、货币符号/代码、负括号、百分比、中文数量单位。

    无法解析返回 None。**不做四舍五入**，量化由调用方决定。
    """
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(1 if value else 0)
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None

    text = str(value).strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = text.replace(",", "").replace(" ", "").replace("\u00a0", "")
    text = expand_quantity(text)
    text = _CURRENCY_PREFIX.sub("", text)

    if text.endswith("%"):
        try:
            return Decimal(text[:-1]) / Decimal(100)
        except InvalidOperation:
            return None
    try:
        parsed = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return -parsed if negative else parsed


def parse_percent(value: object) -> Decimal | None:
    """百分比专用：``"12%"`` → 0.12，``"0.12"`` → 0.12（不重复除以 100）。"""
    if value is None or value == "":
        return None
    text = str(value).strip()
    if text.endswith("%"):
        return parse_decimal(text)
    return parse_decimal(text)


__all__ = ["expand_quantity", "parse_decimal", "parse_percent"]
