"""convert —— 格式转换（CSV / TSV / JSON / JSONL / XLSX 互转）。

只做格式转换，不改值。需要清洗用 ``clean``。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from databridge_core.parsing import iter_records, load_table
from databridge_core.security.paths import ensure_input_preserved, ensure_not_overwrite

from ..common import EXIT_OK, ResultBuilder, emit, log
from ..writers import WRITE_EXTENSIONS, write_records


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args, add_input_args, add_output_args, ensure_suffix

    p = subparsers.add_parser(
        "convert",
        help="格式转换：CSV / TSV / JSON / JSONL / XLSX 互转",
        description="只转格式，不改值。输出格式由 --output 的扩展名决定。",
    )
    add_input_args(p)
    add_output_args(p, help_text=f"输出文件（{'/'.join(WRITE_EXTENSIONS)}）")
    add_common_args(p)
    p.add_argument("--trim", action="store_true", help="顺便去掉每个值的首尾空格")
    p.add_argument("--escape-formulas", action="store_true", help="给 = + - @ 开头的文本加 ' 前缀（会改变内容）")
    p.add_argument("--sheet-name", default="data", help="写出 xlsx 时的工作表名")


def run(args: Any) -> int:
    src = Path(args.input)
    dst = Path(args.output)
    ensure_input_preserved(src, dst)
    ensure_not_overwrite(dst, allow=args.overwrite)

    builder = ResultBuilder("convert", config={"trim": args.trim})
    if args.run_id:
        builder.run_id = args.run_id
    builder.set_input(src)
    if not args.quiet:
        log(f"转换 {src.name} → {dst.name}")

    with load_table(
        src,
        sheet=args.sheet,
        header_row=args.header_row,
        limit=args.limit,
        encoding=args.encoding,
        delimiter=args.delimiter,
    ) as table:
        headers = table.headers

        def _records():
            count = 0
            for row_no, values in table.rows:
                record = dict(zip(headers, values))
                if args.trim:
                    record = {k: (v.strip() if isinstance(v, str) else v) for k, v in record.items()}
                count += 1
                builder.success_records = count
                yield record

        written = write_records(
            dst,
            headers,
            _records(),
            escape_formulas=args.escape_formulas,
            sheet_name=args.sheet_name,
        )

    builder.total_records = builder.success_records
    builder.add_artifact(written, "converted")

    if not args.quiet:
        log(f"完成：{builder.success_records} 行写入 {written.name}")

    emit(
        builder.ok(
            conversion={
                "from": src.suffix.lower(),
                "to": dst.suffix.lower(),
                "headers": headers,
            }
        )
    )
    return EXIT_OK
