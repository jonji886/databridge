"""表格读取。

统一入口 :func:`load_table`，返回 :class:`~databridge_core.types.Table`：

- 表头、编码、置信度**立即可用**（读取时就把表头解析完）
- 数据行是迭代器，调用方可以流式消费，也可以 ``list(table.rows)``
- ``with load_table(...) as table:`` 可确保文件句柄及时释放

格式分派：
- ``.csv`` / ``.tsv``：流式，先探测编码与分隔符，再逐行 yield
- ``.jsonl`` / ``.ndjson``：流式，逐行 ``json.loads``
- ``.json``：**全量**解析。JSON 顶层可能是对象或数组，无法安全逐行读取；
  超过 ``max_json_bytes`` 直接拒绝而不是悄悄吃光内存
- ``.xlsx`` / ``.xlsm``：openpyxl ``read_only``，解压前先做 ZIP 炸弹检查
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime
from decimal import Decimal
from itertools import islice
from pathlib import Path
from typing import Any, Iterator, Sequence

from ..exceptions import EmptyInputError, InputError, UnsupportedFormatError
from ..security.archives import check_zip_archive
from ..types import Table
from .encodings import decode_bytes
from .headers import align_row, align_row_ex, dedupe_headers, normalize_header, trim_trailing_blanks
from .inference import cell_to_str

SUPPORTED_EXTENSIONS = (".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".xlsx", ".xlsm")

MAX_JSON_BYTES = 256 * 1024 * 1024
"""JSON 必须全量载入内存，超过这个体积直接拒绝。想处理更大文件请转成 JSONL。"""

Row = tuple[int, list[str]]  # (行号, 值列表)


def load_table(
    path: str | Path,
    *,
    sheet: str | None = None,
    header_row: int = 1,
    limit: int | None = None,
    encoding: str | None = None,
    delimiter: str | None = None,
    check_archive: bool = True,
    max_json_bytes: int = MAX_JSON_BYTES,
) -> Table:
    """读取表格文件。"""
    p = Path(path)
    if not p.exists():
        raise InputError(f"文件不存在: {p}", hint="检查路径是否正确")
    if not p.is_file():
        raise InputError(f"不是文件: {p}")
    if p.stat().st_size == 0:
        raise EmptyInputError(f"文件为空: {p}", hint="空文件没有可处理的数据")
    if header_row < 1:
        raise InputError("header_row 必须 >= 1", hint="第 1 行是表头时传 1")

    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFormatError(
            f"不支持的格式 {ext or '(无扩展名)'}",
            hint=f"支持: {', '.join(SUPPORTED_EXTENSIONS)}。老版 .xls 请先用 Excel 另存为 .xlsx",
        )

    if ext in (".xlsx", ".xlsm"):
        return _load_xlsx(p, sheet, header_row, limit, check_archive)
    if ext in (".csv", ".tsv"):
        return _load_delimited(p, header_row, limit, encoding, delimiter, ext)
    if ext in (".jsonl", ".ndjson"):
        return _load_jsonl(p, header_row, limit, encoding)
    return _load_json(p, header_row, limit, encoding, max_json_bytes)


# --------------------------------------------------------------------------- #
# CSV / TSV
# --------------------------------------------------------------------------- #
def _sniff_delimiter(sample: str, default: str = ",") -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return default


def _load_delimited(
    path: Path,
    header_row: int,
    limit: int | None,
    encoding: str | None,
    delimiter: str | None,
    ext: str,
) -> Table:
    raw_head = path.open("rb").read(65536)
    _text, enc, conf = decode_bytes(raw_head, encoding)

    fh = path.open("r", encoding=enc, errors="replace", newline="")
    try:
        sample = "".join(islice(fh, 40))
        fh.seek(0)
        delim = delimiter or _sniff_delimiter(sample, "\t" if ext == ".tsv" else ",")
        reader = csv.reader(fh, delimiter=delim)

        for _ in range(header_row - 1):
            next(reader, None)
        try:
            raw_header = next(reader)
        except StopIteration:
            raise EmptyInputError(
                f"文件在第 {header_row} 行之前就结束了，找不到表头",
                hint="确认 header_row 设置是否正确",
            ) from None

        headers = dedupe_headers([normalize_header(v, i) for i, v in enumerate(trim_trailing_blanks(raw_header))])
        if not headers:
            raise EmptyInputError("表头为空", hint="文件首行没有列名")
    except Exception:
        fh.close()
        raise

    width = len(headers)
    start_row = header_row + 1
    mismatches: list[tuple[int, int, int]] = []

    def _rows() -> Iterator[Row]:
        count = 0
        try:
            for offset, values in enumerate(reader, start=start_row):
                row, overflow = align_row_ex(values, width)
                if overflow:
                    # 多出的单元格会被丢弃，必须留痕：未加引号的 3,000.00 就在这里变成 3
                    mismatches.append((offset, len(values), width))
                yield offset, row
                count += 1
                if limit is not None and count >= limit:
                    break
        finally:
            fh.close()

    return Table(
        headers=headers,
        rows=_rows(),
        encoding=enc,
        encoding_confidence=conf,
        source=str(path),
        width_mismatches=mismatches,
    )


# --------------------------------------------------------------------------- #
# JSONL / NDJSON
# --------------------------------------------------------------------------- #
def _load_jsonl(path: Path, header_row: int, limit: int | None, encoding: str | None) -> Table:
    raw_head = path.open("rb").read(65536)
    _text, enc, conf = decode_bytes(raw_head, encoding)
    fh = path.open("r", encoding=enc, errors="replace")

    # JSONL 每行是独立对象，列名需要扫一遍才知道全集；这里只扫有界的行数，
    # 保证大文件不会为了拿表头而全量遍历。
    probe_limit = 500
    headers: list[str] = []
    probe: list[dict[str, Any]] = []
    try:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise InputError(
                    f"JSONL 第 {len(probe) + 1} 行不是合法 JSON: {exc.msg}",
                    hint="JSONL 要求每行一个完整对象，检查是否有换行被截断",
                ) from exc
            if not isinstance(obj, dict):
                raise InputError("JSONL 的每一行必须是 JSON 对象", hint="数组形式的文件请改名为 .json")
            probe.append(obj)
            for key in obj:
                if str(key) not in headers:
                    headers.append(str(key))
            if len(probe) >= probe_limit:
                break
    except Exception:
        fh.close()
        raise

    if not headers:
        fh.close()
        raise EmptyInputError("JSONL 中没有任何字段", hint="确认文件内容非空且每行是对象")

    headers = dedupe_headers([normalize_header(h, i) for i, h in enumerate(headers)])
    width = len(headers)
    restored = probe  # 已经读了的部分要回放，不能丢

    def _rows() -> Iterator[Row]:
        count = 0
        try:
            for rec in restored:
                yield count + 2, align_row([cell_to_str(rec.get(h, "")) for h in headers], width)
                count += 1
                if limit is not None and count >= limit:
                    return
            for offset, line in enumerate(fh, start=count + 2):
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
                yield offset, align_row([cell_to_str(obj.get(h, "")) for h in headers], width)
                count += 1
                if limit is not None and count >= limit:
                    break
        finally:
            fh.close()

    return Table(headers=headers, rows=_rows(), encoding=enc, encoding_confidence=conf, source=str(path))


# --------------------------------------------------------------------------- #
# JSON（全量）
# --------------------------------------------------------------------------- #
def _load_json(path: Path, header_row: int, limit: int | None, encoding: str | None, max_bytes: int) -> Table:
    size = path.stat().st_size
    if size > max_bytes:
        raise InputError(
            f"JSON 文件 {size} 字节超过上限 {max_bytes}",
            hint="JSON 必须整体解析进内存；大文件请先转成 JSONL（每行一个对象）",
        )
    raw = path.read_bytes()
    text, enc, conf = decode_bytes(raw, encoding)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(
            f"JSON 解析失败: {exc.msg}（第 {exc.lineno} 行）",
            hint="检查是否有尾随逗号或未闭合的括号",
        ) from exc

    records = _extract_records(payload)
    if not records:
        raise EmptyInputError("JSON 中没有对象数组", hint="顶层应为数组，或含 data/items/records/rows/list 数组字段")

    headers: list[str] = []
    for rec in records:
        for key in rec:
            if str(key) not in headers:
                headers.append(str(key))
    headers = dedupe_headers([normalize_header(h, i) for i, h in enumerate(headers)])
    width = len(headers)

    def _rows() -> Iterator[Row]:
        count = 0
        for offset, rec in enumerate(records, start=2):
            yield offset, align_row([cell_to_str(rec.get(h, "")) for h in headers], width)
            count += 1
            if limit is not None and count >= limit:
                break

    return Table(headers=headers, rows=_rows(), encoding=enc, encoding_confidence=conf, source=str(path))


def _extract_records(payload: Any) -> list[dict[str, Any]]:
    """从常见 JSON 结构里找出对象数组。

    显式按候选键查找，找不到再退回"第一个数组字段"；绝不假设顶层一定是数组。
    """
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("data", "items", "records", "rows", "list", "results"):
            candidate = payload.get(key)
            if isinstance(candidate, list):
                return [x for x in candidate if isinstance(x, dict)]
        for value in payload.values():
            if isinstance(value, list) and value and isinstance(value[0], dict):
                return [x for x in value if isinstance(x, dict)]
        # 单个对象：当作一行
        return [payload]
    return []


# --------------------------------------------------------------------------- #
# XLSX
# --------------------------------------------------------------------------- #
def _import_openpyxl():
    """openpyxl 是可选依赖，缺失时要给出可执行的安装指令，而不是 ModuleNotFoundError。"""
    try:
        from openpyxl import load_workbook

        return load_workbook
    except ImportError as exc:
        raise InputError(
            "读取 Excel 需要 openpyxl，当前环境未安装",
            hint="运行 pip install openpyxl 后重试；如果只需要处理 CSV/JSON，可以先用 Excel 另存为 CSV",
        ) from exc


def _load_xlsx(path: Path, sheet: str | None, header_row: int, limit: int | None, check_archive: bool) -> Table:
    if check_archive:
        check_zip_archive(path)

    load_workbook = _import_openpyxl()

    try:
        wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise InputError(
            f"无法打开 Excel 文件: {exc}",
            hint="文件可能已损坏或被加密；用 Excel 重新另存为 .xlsx",
        ) from exc

    try:
        names = list(wb.sheetnames)
        target = sheet or (names[0] if names else None)
        if target is None or target not in names:
            raise InputError(
                f"工作表 {target!r} 不存在",
                hint=f"可用工作表: {', '.join(names) if names else '(无)'}",
            )
        ws = wb[target]
        row_iter = ws.iter_rows(values_only=True)

        for _ in range(header_row - 1):
            next(row_iter, None)
        try:
            raw_header = next(row_iter)
        except StopIteration:
            raise EmptyInputError(f"工作表 {target} 在表头行之前就结束了") from None

        headers = dedupe_headers(
            [normalize_header(v, i) for i, v in enumerate(trim_trailing_blanks([cell_to_str(c) for c in raw_header]))]
        )
        if not headers:
            raise EmptyInputError(f"工作表 {target} 的表头为空")
    except Exception:
        wb.close()
        raise

    width = len(headers)
    start_row = header_row + 1
    mismatches: list[tuple[int, int, int]] = []

    def _rows() -> Iterator[Row]:
        count = 0
        try:
            for offset, raw in enumerate(row_iter, start=start_row):
                values = trim_trailing_blanks([cell_to_str(c) for c in raw])
                if len(values) > width:
                    mismatches.append((offset, len(values), width))
                yield offset, align_row(values, width)
                count += 1
                if limit is not None and count >= limit:
                    break
        finally:
            wb.close()

    return Table(
        headers=headers,
        rows=_rows(),
        encoding="binary",
        encoding_confidence=1.0,
        sheet=target,
        source=str(path),
        width_mismatches=mismatches,
    )


def list_sheets(path: str | Path) -> list[str]:
    """列出工作表名（不做 ZIP 深度检查，但会校验能否打开）。"""
    load_workbook = _import_openpyxl()
    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


# --------------------------------------------------------------------------- #
# 便捷函数
# --------------------------------------------------------------------------- #
def iter_records(table: Table, *, include_row_number: bool = False) -> Iterator[dict[str, Any]]:
    """把 ``Table.rows`` 转成 ``{列名: 值}`` 字典流。"""
    headers = table.headers
    for row_number, values in table.rows:
        record = dict(zip(headers, values))
        if include_row_number:
            record["__row_number__"] = row_number
        yield record


def is_blank_row(values: Sequence[Any]) -> bool:
    return all(v is None or str(v).strip() == "" for v in values)


__all__ = [
    "SUPPORTED_EXTENSIONS",
    "MAX_JSON_BYTES",
    "load_table",
    "list_sheets",
    "iter_records",
    "is_blank_row",
]
