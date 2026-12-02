"""输出写入：CSV / JSON / JSONL / XLSX。

全部流式写入，不把结果集攒在内存里。写之前由命令层做路径安全检查
（不覆盖输入、默认不覆盖已有文件），这里只负责格式。
"""

from __future__ import annotations

import csv
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from databridge_core.exceptions import UnsupportedFormatError
from databridge_core.security.paths import escape_formula, looks_like_formula

WRITE_EXTENSIONS = (".csv", ".json", ".jsonl", ".xlsx")


def _scalar(value: Any) -> Any:
    """转成可写出的标量。Decimal 保留精度，日期转 ISO。"""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def write_records(
    path: str | Path,
    headers: Sequence[str],
    records: Iterable[Mapping[str, Any]],
    *,
    escape_formulas: bool = False,
    sheet_name: str = "data",
) -> Path:
    """把记录写成文件，返回实际路径。

    ``escape_formulas=True`` 会给以 ``= + - @`` 开头的文本加 ``'`` 前缀，代价是
    **改变单元格原始内容**。默认关闭，由调用方显式开启。
    """
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in WRITE_EXTENSIONS:
        raise UnsupportedFormatError(
            f"不支持写出 {ext or '(无扩展名)'}",
            hint=f"支持: {', '.join(WRITE_EXTENSIONS)}",
        )

    if ext == ".csv":
        _write_csv(p, headers, records, escape_formulas)
    elif ext == ".json":
        _write_json(p, headers, records, escape_formulas)
    elif ext == ".jsonl":
        _write_jsonl(p, headers, records, escape_formulas)
    else:
        _write_xlsx(p, headers, records, escape_formulas, sheet_name)
    return p


def _cell_text(value: Any, escape: bool) -> str:
    text = "" if value is None else str(_scalar(value))
    if escape and isinstance(value, str) and looks_like_formula(value):
        return escape_formula(text)
    return text


def _write_csv(path: Path, headers: Sequence[str], records: Iterable[Mapping[str, Any]], escape: bool) -> None:
    # utf-8-sig：Excel 打开中文不乱码
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        for rec in records:
            writer.writerow([_cell_text(rec.get(h), escape) for h in headers])


def _write_json(path: Path, headers: Sequence[str], records: Iterable[Mapping[str, Any]], escape: bool) -> None:
    with path.open("w", encoding="utf-8") as fh:
        fh.write("[")
        first = True
        for rec in records:
            if not first:
                fh.write(",")
            first = False
            row = {h: (_cell_text(rec.get(h), escape) if escape else _scalar(rec.get(h))) for h in headers}
            fh.write("\n  " + json.dumps(row, ensure_ascii=False, default=str))
        fh.write("\n]\n")


def _write_jsonl(path: Path, headers: Sequence[str], records: Iterable[Mapping[str, Any]], escape: bool) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            row = {h: (_cell_text(rec.get(h), escape) if escape else _scalar(rec.get(h))) for h in headers}
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def _write_xlsx(
    path: Path,
    headers: Sequence[str],
    records: Iterable[Mapping[str, Any]],
    escape: bool,
    sheet_name: str,
) -> None:
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise UnsupportedFormatError(
            "写出 Excel 需要 openpyxl，当前环境未安装",
            hint="运行 pip install openpyxl 后重试，或把 --output 改成 .csv / .jsonl",
        ) from exc

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title=sheet_name[:31] or "data")
    ws.append(list(headers))
    for rec in records:
        ws.append([_cell_text(rec.get(h), escape) if escape else _scalar(rec.get(h)) for h in headers])
    wb.save(str(path))


def write_records_with_errors(
    path: str | Path,
    headers: Sequence[str],
    failures: Iterable[tuple[Mapping[str, Any], list[str]]],
) -> Path:
    """把隔离行连同错误原因写成 CSV，方便用户直接打开修数据。"""
    p = Path(path)
    rows = []
    for record, errors in failures:
        row = {h: _cell_text(record.get(h), False) for h in headers}
        row["__errors__"] = " | ".join(errors)
        rows.append(row)
    return write_records(p, [*headers, "__errors__"], rows)


__all__ = ["WRITE_EXTENSIONS", "write_records", "write_records_with_errors"]
