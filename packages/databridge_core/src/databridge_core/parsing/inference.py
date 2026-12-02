"""列类型推断与字段描述生成。

推断是**确定性 + 采样**的：只用列名前缀和取值模式，不访问外部数据。
列名线索只用于选择"用哪个校验器判断异常值"，统计证据始终另外记录。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Sequence

from ..dates import DATE_FORMATS, DATETIME_FORMATS, is_date, is_datetime
from ..types import FieldSpec

_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")
_MONEY_RE = re.compile(r"^[+-]?[\$¥€£]?\s?\d{1,3}(,\d{3})*(\.\d+)?$|^[+-]?\d+(\.\d+)?$")
_PHONE_RE = re.compile(r"^(\+?\d{1,3}[\s-]?)?1[3-9]\d{9}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_INT_RE = re.compile(r"^[+-]?\d+$")

# 供画像模块复用的异常检测器，避免两处正则漂移
NUM_RE = _NUM_RE
MONEY_RE = _MONEY_RE
PHONE_RE = _PHONE_RE
EMAIL_RE = _EMAIL_RE
INT_RE = _INT_RE

PHONE_NAME = re.compile(r"(phone|mobile|tel|手机|电话)", re.IGNORECASE)
EMAIL_NAME = re.compile(r"(email|mail|邮箱|邮件)", re.IGNORECASE)
DATE_NAME = re.compile(r"(date|日期|时间)", re.IGNORECASE)
AMOUNT_NAME = re.compile(r"(amount|price|cost|credit|budget|fee|额度|金额|单价|费用|预算)", re.IGNORECASE)

BOOLEAN_VALUES = {"true", "false", "yes", "no", "y", "n", "是", "否", "0", "1"}

PROFILE_SAMPLE_SIZE = 1000
"""类型推断最多看多少非空值。超过这个数量也只采样，保证大文件不拖慢。"""


def cell_to_str(value: Any) -> str:
    """把单元格值统一成字符串，保留语义。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S") if (value.hour or value.minute or value.second) else value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value).strip()


def infer_type(values: Sequence[str], name: str = "") -> tuple[str, float, dict[str, Any]]:
    """返回 ``(type, confidence, evidence)``。"""
    clean = [str(v).strip() for v in values if v is not None and str(v).strip() != ""]
    total = len(values)
    evidence: dict[str, Any] = {
        "sampled": len(clean),
        "total": total,
        "null_ratio": round(1 - len(clean) / total, 4) if total else 1.0,
    }
    if not clean:
        return "string", 0.3, {**evidence, "note": "all empty"}

    # 列名线索优先：这些语义靠取值模式猜不出来（例如额度可能全是整数）
    if PHONE_NAME.search(name or ""):
        return "phone", 0.85, {**evidence, "hint": "column-name"}
    if EMAIL_NAME.search(name or ""):
        return "email", 0.85, {**evidence, "hint": "column-name"}
    if AMOUNT_NAME.search(name or ""):
        return "decimal", 0.8, {**evidence, "hint": "column-name"}
    if DATE_NAME.search(name or ""):
        return "date", 0.8, {**evidence, "hint": "column-name"}

    def ratio(fn) -> float:
        return sum(1 for v in clean if fn(v)) / len(clean)

    if ratio(lambda v: bool(_INT_RE.match(v))) >= 0.98:
        return "integer", round(ratio(lambda v: bool(_INT_RE.match(v))), 3), evidence
    num_ratio = ratio(lambda v: bool(_NUM_RE.match(v) or _MONEY_RE.match(v)))
    if num_ratio >= 0.97:
        return "decimal", round(num_ratio, 3), evidence
    dt_ratio = ratio(is_datetime)
    if dt_ratio >= 0.97:
        return "datetime", round(dt_ratio, 3), evidence
    d_ratio = ratio(is_date)
    if d_ratio >= 0.97:
        return "date", round(d_ratio, 3), evidence
    lower = {v.lower() for v in clean}
    if ratio(lambda v: v.lower() in BOOLEAN_VALUES) >= 0.98 and len(lower) <= 3:
        return "boolean", 0.9, evidence
    email_ratio = ratio(lambda v: bool(_EMAIL_RE.match(v)))
    if email_ratio >= 0.95:
        return "email", round(email_ratio, 3), evidence
    phone_ratio = ratio(lambda v: bool(_PHONE_RE.match(v)))
    if phone_ratio >= 0.9:
        return "phone", round(phone_ratio, 3), evidence

    uniques = set(clean)
    if len(uniques) <= 20 and len(clean) >= 5 and sum(len(v) for v in clean) / len(clean) <= 24:
        return "enum", 0.8, {**evidence, "distinct": len(uniques)}
    return "string", 0.6, {**evidence, "distinct": len(uniques)}


def build_fields(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    sample_size: int = PROFILE_SAMPLE_SIZE,
) -> list[FieldSpec]:
    """按列生成 :class:`FieldSpec`。

    只填 ``name`` 与推断出的 ``type``。``required`` / ``max_length`` / ``enum``
    属于**目标 schema 的业务声明**，不能从源数据猜——源列全部非空不代表业务上必填，
    采样出现的最大长度也不代表不会再出现更长的值。
    """
    fields: list[FieldSpec] = []
    for idx, name in enumerate(headers):
        column = [row[idx] if idx < len(row) else "" for row in rows]
        non_empty = [c for c in column if c is not None and str(c).strip() != ""]
        sample = [str(c) for c in non_empty[:sample_size]]
        inferred, _confidence, _evidence = infer_type(sample, name)
        fields.append(FieldSpec(name=name, type=inferred))
    return fields


def build_field_details(headers: Sequence[str], rows: Sequence[Sequence[str]], *, sample_size: int = PROFILE_SAMPLE_SIZE) -> list[dict[str, Any]]:
    """生成带推断证据的字段描述，用于 ``inspect`` 输出。"""
    out: list[dict[str, Any]] = []
    for idx, name in enumerate(headers):
        column = [row[idx] if idx < len(row) else "" for row in rows]
        non_empty = [c for c in column if c is not None and str(c).strip() != ""]
        sample = [str(c) for c in non_empty[:sample_size]]
        inferred, confidence, evidence = infer_type(sample, name)
        out.append(
            {
                "name": name,
                "index": idx,
                "inferred_type": inferred,
                "nullable": len(non_empty) < len(column),
                "type_confidence": confidence,
                "type_evidence": evidence,
                "samples": sample[:5],
            }
        )
    return out


__all__ = [
    "PROFILE_SAMPLE_SIZE",
    "BOOLEAN_VALUES",
    "PHONE_NAME",
    "EMAIL_NAME",
    "DATE_NAME",
    "AMOUNT_NAME",
    "cell_to_str",
    "infer_type",
    "build_fields",
    "build_field_details",
]
