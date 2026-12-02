"""日期与时间解析。

放在顶层而不是 ``parsing`` 下，是为了让 ``transform`` 不依赖表格读取模块
（后者需要 openpyxl）。parsing 与 transform 共用这里的格式表与校验函数。
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from .exceptions import TransformError

DATE_FORMATS: tuple[str, ...] = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d", "%d/%m/%Y", "%m/%d/%Y")
DATETIME_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
)

# Unix 时间戳的合理区间：2000-01-01 ~ 2100-01-01
_UNIX_MIN = 946684800
_UNIX_MAX = 4102444800


def is_date(value: str) -> bool:
    text = value.strip()
    if not text:
        return False
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(text, fmt)
            return True
        except ValueError:
            continue
    return False


def is_datetime(value: str) -> bool:
    text = value.strip()
    for fmt in DATETIME_FORMATS:
        try:
            datetime.strptime(text, fmt)
            return True
        except ValueError:
            continue
    return False


def parse_date(
    value: Any,
    formats: list[str] | tuple[str, ...] | None = None,
    *,
    as_datetime: bool = False,
    allow_unix_timestamp: bool = True,
) -> date | datetime | None:
    """解析日期。空值返回 None；无法解析抛 ``TransformError``。

    ``allow_unix_timestamp`` 默认 True 以兼容既有 Workbench 行为，但这有一个
    真实风险：10 位纯数字业务编号（如 ``1380000111``）会落在合理年份区间内
    被静默转成日期（实测得到 2013-09-24）。不需要时间戳支持时应显式传 False。
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if as_datetime else value.date()
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time()) if as_datetime else value

    text = str(value).strip()
    if allow_unix_timestamp and text.isdigit() and len(text) in (10, 13):
        seconds = int(text) / (1000 if len(text) == 13 else 1)
        if _UNIX_MIN <= seconds <= _UNIX_MAX:
            parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
            return parsed if as_datetime else parsed.date()

    fmts = formats or (DATETIME_FORMATS if as_datetime else DATE_FORMATS)
    for fmt in fmts:
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed if as_datetime else parsed.date()
        except ValueError:
            continue
    raise TransformError(
        f"无法解析日期: {text[:40]}",
        hint="在规则配置里补充 formats（如 ['%d/%m/%Y']），或先清洗该列格式",
    )


__all__ = ["DATE_FORMATS", "DATETIME_FORMATS", "is_date", "is_datetime", "parse_date"]
