"""表头归一化与去重。

修复 D-06：原 ``dedupe_headers`` 的 ``seen`` 字典只记录**原始名**，
``["a", "a", "a_2"]`` 会被处理成 ``["a", "a_2", "a_2"]``——仍然重复，
后续按列名取值会互相覆盖。

新算法：所有原始名先占位（用户自己写的列名不该被抢），重复项再分配
未被占用的后缀。``["a","a","a_2"]`` → ``["a","a_3","a_2"]``。
"""

from __future__ import annotations

from typing import Any, Sequence

MAX_HEADER_LENGTH = 160


def normalize_header(name: Any, index: int) -> str:
    if name is None:
        return f"column_{index + 1}"
    text = str(name).strip().replace("\ufeff", "")
    if not text:
        return f"column_{index + 1}"
    return text[:MAX_HEADER_LENGTH]


def dedupe_headers(headers: Sequence[str]) -> list[str]:
    """保证输出列名唯一。"""
    result = list(headers)
    seen: set[str] = set()
    duplicates: list[int] = []
    for i, name in enumerate(headers):
        if name in seen:
            duplicates.append(i)
        else:
            seen.add(name)
    if not duplicates:
        return result

    used = set(headers)  # 所有原始名都保留
    for i in duplicates:
        # 用完整原名作 base，不做 rstrip——否则 "订单2024" 会被削成 "订单"，
        # 丢掉区分信息。
        base = headers[i]
        n = 2
        while f"{base}_{n}" in used:
            n += 1
        name = f"{base}_{n}"
        result[i] = name
        used.add(name)
    return result


def trim_trailing_blanks(values: list[str]) -> list[str]:
    """去掉行尾的空单元格（Excel 常见的"幽灵列"）。"""
    out = list(values)
    while out and out[-1] == "":
        out.pop()
    return out


def align_row_ex(values: Sequence[str], width: int) -> tuple[list[str], tuple[str, ...]]:
    """把一行补齐/截断到表头宽度，并返回被截掉的部分。

    返回 ``(对齐后的行, 溢出单元格)``。溢出部分交给调用方决定是告警、隔离还是
    丢弃——**但不要静默丢**：未加引号的千分位（``3,000.00`` 被拆成两列）会让
    金额从 3000 变成 3，而结果看起来完全合法，不告警就没人会发现。
    """
    row = [str(v) for v in values]
    if len(row) < width:
        return row + [""] * (width - len(row)), ()
    return row[:width], tuple(row[width:])


def align_row(values: Sequence[str], width: int) -> list[str]:
    """只要对齐结果、不关心是否溢出时用这个。

    需要判断「这行有没有被截断」请用 :func:`align_row_ex`，否则信息会丢失。
    """
    return align_row_ex(values, width)[0]


__all__ = [
    "MAX_HEADER_LENGTH",
    "normalize_header",
    "dedupe_headers",
    "trim_trailing_blanks",
    "align_row",
    "align_row_ex",
]
