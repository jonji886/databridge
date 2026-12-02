"""格式异常检测。

只对"声明了类型"的列做检查：一个 ``string`` 列里出现任何内容都不算异常，
否则所有文本列都会满屏告警。
"""

from __future__ import annotations

from ..dates import is_date, is_datetime
from ..parsing.inference import EMAIL_RE, INT_RE, MONEY_RE, NUM_RE, PHONE_RE


def anomaly_check(field_type: str, value: str) -> bool:
    """返回 True 表示该值不符合 ``field_type`` 的格式。"""
    v = value.strip()
    if not v:
        return False
    if field_type == "phone":
        return not bool(PHONE_RE.match(v))
    if field_type == "email":
        return not bool(EMAIL_RE.match(v))
    if field_type == "date":
        return not is_date(v)
    if field_type == "datetime":
        return not (is_datetime(v) or is_date(v))
    if field_type == "integer":
        return not bool(INT_RE.match(v))
    if field_type == "decimal":
        return not bool(NUM_RE.match(v) or MONEY_RE.match(v))
    if field_type == "boolean":
        return v.lower() not in {"true", "false", "1", "0", "yes", "no", "y", "n", "是", "否"}
    return False


__all__ = ["anomaly_check"]
