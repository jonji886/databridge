"""输出安全：路径校验与 CSV 公式注入。

路径校验的目标是"写出的文件必须落在调用方指定的目录内"，防止
``--output ../../.ssh/authorized_keys`` 这类路径穿越。

公式注入检测的是 Excel/Sheets 打开 CSV 时会**执行**的单元格内容。
难点是不能把 ``-100`` 这种负数误判成公式，所以只有"以危险前缀开头且不是纯数字"
才算可疑。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Sequence

from ..exceptions import UnsafePathError

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# 去掉首字符与千分位/电话里的横线之后，只剩数字与分隔符的就是数字，不是公式。
# 这一条很关键：否则 "+86 138-0000-2222" 和 "-100" 都会被误报成公式注入，
# 而 "-1+1" 必须仍然被判为公式。
_PLAIN_NUMBER = re.compile(r"^[\d\s,.()%]*$")


def looks_like_formula(value: object) -> bool:
    """判断一个单元格内容是否会被表格软件当公式执行。

    判定规则（按误报率从低到高）：

    - ``=`` 开头：Excel/WPS 一定当公式，最高危
    - ``@`` 开头：会被当函数调用（如 ``@SUM(A1)``）
    - ``\\t`` / ``\\r`` 开头：CSV 拆分后可能把后续内容推到公式位置
    - ``+`` / ``-`` 开头：**只有当它不是数字/电话形态时**才算可疑
    """
    if value is None:
        return False
    text = str(value)
    if not text:
        return False
    head = text[0]
    if head not in FORMULA_PREFIXES:
        return False
    if head == "=":
        return True
    if head == "@":
        return True
    if head in "\t\r":
        return True
    # +/- 开头：去掉首字符与内嵌横线后若是纯数字，就是 -100 / +86 138-0000-2222
    body = text[1:].replace("-", "")
    return not _PLAIN_NUMBER.match(body)


def find_formula_injection(rows: Sequence[Sequence[object]], *, limit: int = 20) -> list[dict[str, object]]:
    """扫描若干行，返回可疑单元格样本（行号从 1 开始）。"""
    hits: list[dict[str, object]] = []
    for row_no, row in enumerate(rows, start=1):
        for col_no, cell in enumerate(row, start=1):
            if looks_like_formula(cell):
                hits.append({"row": row_no, "column": col_no, "preview": str(cell)[:60]})
                if len(hits) >= limit:
                    return hits
    return hits


def escape_formula(value: str, *, prefix: str = "'") -> str:
    """给危险内容加前缀，使其在表格软件中被当作文本。

    注意：这会**改变单元格的原始内容**（多一个前缀字符）。是否启用必须由调用方
    显式决定，不能默认开启。
    """
    if looks_like_formula(value):
        return prefix + value
    return value


def ensure_within(base_dir: str | Path, target: str | Path) -> Path:
    """确认 ``target`` 落在 ``base_dir`` 之内，返回解析后的绝对路径。"""
    base = Path(base_dir).resolve()
    path = Path(target).resolve()
    if path != base and base not in path.parents:
        raise UnsafePathError(
            f"输出路径 {path} 不在允许目录 {base} 内",
            hint="输出必须写到 --output-dir 指定的目录下，不允许写到目录之外",
        )
    return path


def ensure_not_overwrite(path: str | Path, *, allow: bool = False) -> Path:
    """默认拒绝覆盖已存在的文件。"""
    p = Path(path)
    if p.exists() and not allow:
        raise UnsafePathError(
            f"输出文件已存在: {p}",
            hint="换一个文件名，或显式加 --overwrite 允许覆盖",
        )
    return p


def ensure_input_preserved(input_path: str | Path, output_path: str | Path) -> None:
    """输出绝不能与输入是同一个文件——原始文件只读。"""
    a = Path(input_path).resolve()
    b = Path(output_path).resolve()
    if a == b:
        raise UnsafePathError(
            f"输出路径与输入相同: {a}",
            hint="原始文件不允许被覆盖，请指定不同的输出名",
        )


__all__ = [
    "FORMULA_PREFIXES",
    "looks_like_formula",
    "find_formula_injection",
    "escape_formula",
    "ensure_within",
    "ensure_not_overwrite",
    "ensure_input_preserved",
]
