"""字段名归一化与相似度。

**关于 D-17**：``normalize`` 先 ``.lower()`` 再匹配 ``[A-Z]``，导致 camelCase
分支永远不触发——``normalize("customerCode")`` 得到 ``"customercode"`` 而不是
``"customer_code"``，进而 ``similarity("customerCode", "customer_code") == 0.96``
而不是 1.0。

这里**刻意保持原行为**：修正它会让所有 camelCase 源列的映射得分上升，改变
Workbench 已有的映射建议结果。是否修正在 Phase 4 由使用者决定。修正方案已写在
``normalize`` 的注释里，改一行即可。
"""

from __future__ import annotations

import difflib
import re

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SPLIT = re.compile(r"[_\-\s./]+")
_UNSAFE = re.compile(r"[^0-9a-z\u4e00-\u9fff_]")


def normalize(name: str) -> str:
    text = (name or "").strip().lower()
    # D-17：下一行在 lower() 之后执行，[A-Z] 永远匹配不到，是死代码。
    # 修正方式：把 lower() 移到这一行之后，例如
    #     text = _CAMEL.sub("_", (name or "").strip())
    #     text = text.lower()
    text = _CAMEL.sub("_", text)
    text = _SPLIT.sub("_", text)
    text = _UNSAFE.sub("", text)
    return text.strip("_")


def tokens(name: str) -> set[str]:
    parts = set()
    for part in normalize(name).split("_"):
        if part:
            parts.add(part)
    return parts


def similarity(a: str, b: str) -> float:
    """0~1 的相似度：序列相似、词元 Jaccard、包含关系三者取最大。"""
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta, tb = tokens(a), tokens(b)
    jaccard = len(ta & tb) / len(ta | tb) if (ta | tb) else 0.0
    # 包含关系按覆盖率加权：「是否主联系人」与「主联系人」应强于与「联系人」
    containment = 0.0
    if (na in nb or nb in na) and min(len(na), len(nb)) >= 3:
        containment = 0.85 + 0.15 * (min(len(na), len(nb)) / max(len(na), len(nb)))
    return round(max(seq, jaccard, containment), 4)


__all__ = ["normalize", "tokens", "similarity"]
