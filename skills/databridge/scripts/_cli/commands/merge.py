"""merge —— 多文件纵向合并。

列按名字对齐（不是按位置），所以不同来源、列顺序不同的表也能合。

- 默认 ``--on union``：保留所有出现过的列，缺失填空
- ``--on intersect``：只保留所有文件都有的列，适合对齐后的严格合并
- ``--add-source``：附加 ``_source_file`` 列，便于回溯每行来自哪个文件
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator, Sequence

from databridge_core.exceptions import DataBridgeError
from databridge_core.parsing import load_table
from databridge_core.security.paths import ensure_input_preserved, ensure_not_overwrite

from ..common import EXIT_OK, ResultBuilder, emit, log
from ..writers import write_records


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args, add_output_args

    p = subparsers.add_parser(
        "merge",
        help="合并多个文件（按列名对齐，不按位置）",
        description="纵向合并多个 CSV/Excel/JSON。列顺序不同也能正确对齐。",
    )
    p.add_argument("--inputs", nargs="+", required=True, help="输入文件列表（空格分隔）")
    add_output_args(p, help_text="合并后的输出文件")
    add_common_args(p)
    p.add_argument("--on", choices=("union", "intersect"), default="union", help="列对齐策略：并集（默认）或交集")
    p.add_argument("--add-source", action="store_true", help="附加 _source_file 列记录每行来源")
    p.add_argument("--sheet", help="Excel 工作表名（应用到所有输入）")
    p.add_argument("--header-row", type=int, default=1, help="表头行号（应用到所有输入）")
    p.add_argument("--dedupe", action="store_true", help="合并后按全部列去重（保留首次出现）")
    p.add_argument("--keep-empty", dest="drop_empty", action="store_false", help="保留全空行（默认丢弃）")


def _is_blank(values: Sequence[str]) -> bool:
    return all(v is None or str(v).strip() == "" for v in values)


def _load_all(
    args: Any, builder: ResultBuilder
) -> tuple[list[str], list[tuple[str, dict[str, str]]], dict[str, list[str]], int]:
    """读所有文件，返回 (合并后的列名, 记录列表, 每个文件的列名, 丢弃的空行数)。"""
    files_headers: dict[str, list[str]] = {}
    collected: list[tuple[str, dict[str, str]]] = []
    dropped_empty = 0

    for raw_path in args.inputs:
        path = Path(raw_path)
        if not args.quiet:
            log(f"读取 {path.name} ...")
        with load_table(path, sheet=args.sheet, header_row=args.header_row) as table:
            headers = table.headers
            files_headers[str(path)] = headers
            for _row_no, values in table.rows:
                if args.drop_empty and _is_blank(values):
                    dropped_empty += 1
                    continue
                collected.append((str(path), dict(zip(headers, values))))
                builder.total_records += 1

    if not files_headers:
        raise DataBridgeError("没有可合并的文件", hint="检查 --inputs 的参数")

    if args.on == "intersect":
        merged = [h for h in next(iter(files_headers.values())) if all(h in cols for cols in files_headers.values())]
        if not merged:
            raise DataBridgeError(
                "所有文件没有共同列，无法按交集合并",
                hint="改用 --on union，或先统一列名",
            )
    else:
        merged = []
        for headers in files_headers.values():
            for h in headers:
                if h not in merged:
                    merged.append(h)

    return merged, collected, files_headers, dropped_empty


def run(args: Any) -> int:
    dst = Path(args.output)
    for raw in args.inputs:
        ensure_input_preserved(Path(raw), dst)
    ensure_not_overwrite(dst, allow=args.overwrite)

    builder = ResultBuilder("merge", config={"on": args.on, "dedupe": args.dedupe})
    if args.run_id:
        builder.run_id = args.run_id

    merged, collected, files_headers, dropped_empty = _load_all(args, builder)

    out_headers = list(merged)
    if args.add_source:
        out_headers.append("_source_file")

    seen: set[tuple[str, ...]] = set()
    duplicates = 0

    def _records() -> Iterator[dict[str, Any]]:
        nonlocal duplicates
        for source, record in collected:
            key = tuple(str(record.get(h, "")) for h in merged)
            if args.dedupe:
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
            row = {h: record.get(h, "") for h in merged}
            if args.add_source:
                row["_source_file"] = Path(source).name
            builder.success_records += 1
            yield row

    written = write_records(dst, out_headers, _records())
    builder.add_artifact(written, "merged")

    conflicts = _header_conflicts(files_headers)
    if conflicts:
        builder.warnings.append(f"{len(conflicts)} 个列名只在部分文件中出现，缺失处已填空")
    if duplicates:
        builder.warnings.append(f"按全部列去重丢弃 {duplicates} 行")

    if not args.quiet:
        log(f"完成：{len(args.inputs)} 个文件，{builder.success_records} 行写入 {written.name}")

    emit(
        builder.ok(
            merge={
                "inputs": len(args.inputs),
                "rows_in": builder.total_records,
                "rows_out": builder.success_records,
                "dropped_empty_rows": dropped_empty,
                "columns": out_headers,
                "column_strategy": args.on,
                "partial_columns": conflicts,
                "duplicates_dropped": duplicates,
            }
        )
    )
    return EXIT_OK


def _header_conflicts(files_headers: dict[str, list[str]]) -> list[str]:
    """只在部分文件中出现的列名。"""
    all_cols: dict[str, int] = {}
    for headers in files_headers.values():
        for h in headers:
            all_cols[h] = all_cols.get(h, 0) + 1
    total = len(files_headers)
    return sorted([h for h, count in all_cols.items() if count < total])


__all__ = ["add_parser", "run"]
