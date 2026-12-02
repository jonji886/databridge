"""inspect —— 看结构，不做任何修改。

默认只读前 1000 行做推断，不数总行数（大文件会慢）。需要精确行数时加
``--count-rows``，代价是要完整遍历一次。
"""

from __future__ import annotations

from itertools import islice
from pathlib import Path
from typing import Any

from databridge_core.parsing import build_field_details, load_table
from databridge_core.security.paths import find_formula_injection

from ..common import EXIT_OK, EXIT_VALIDATION, ResultBuilder, emit, log

SAMPLE_ROWS = 1000
PREVIEW_ROWS = 5


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args, add_input_args

    p = subparsers.add_parser(
        "inspect",
        help="查看文件结构：编码、表头、列类型、样例、潜在风险",
        description="只读检查，不修改任何文件。默认采样前 1000 行做类型推断。",
    )
    add_input_args(p)
    add_common_args(p)
    p.add_argument("--count-rows", action="store_true", help="完整遍历以统计精确行数（大文件较慢）")
    p.add_argument("--output", "-o", dest="output", help="把检查结果另存为 JSON 文件")
    p.add_argument("--preview", type=int, default=PREVIEW_ROWS, help=f"预览行数（默认 {PREVIEW_ROWS}）")


def run(args: Any) -> int:
    quiet = args.quiet
    builder = ResultBuilder("inspect", config={"limit": args.limit})
    if args.run_id:
        builder.run_id = args.run_id

    src = Path(args.input)
    builder.set_input(src)
    log(f"读取 {src.name} ...") if not quiet else None

    with load_table(
        src,
        sheet=args.sheet,
        header_row=args.header_row,
        # 要数总行数时不能设 limit，否则底层提前截断
        limit=None if args.count_rows else SAMPLE_ROWS,
        encoding=args.encoding,
        delimiter=args.delimiter,
    ) as table:
        # islice 的第二参数为 None 表示不限制；不能用 `or` 兜底，否则永远只读 1000 行
        stop = args.limit if args.limit else (None if args.count_rows else SAMPLE_ROWS)
        rows = list(islice(table.rows, stop))
        headers = table.headers
        encoding = table.encoding
        confidence = table.encoding_confidence
        sheet = table.sheet

    details = build_field_details(headers, [r[1] for r in rows])
    preview = [
        {"row": row_no, "values": dict(zip(headers, values))} for row_no, values in rows[: args.preview]
    ]

    # 安全：CSV 公式注入（Excel 打开时会执行）
    formula_hits = find_formula_injection([r[1] for r in rows[:200]])

    builder.total_records = len(rows)
    builder.success_records = len(rows)

    payload = builder.ok(
        source={
            "path": str(src.resolve()),
            "format": src.suffix.lower(),
            "sheet": sheet,
            "encoding": encoding,
            "encoding_confidence": confidence,
        },
        table={
            "headers": headers,
            "column_count": len(headers),
            "rows_sampled": len(rows),
            "rows_counted": len(rows) if args.count_rows else None,
            "count_is_exact": bool(args.count_rows),
        },
        columns=details,
        preview=preview,
        security={"formula_injection": formula_hits, "checked_rows": min(200, len(rows))},
    )

    if formula_hits and not quiet:
        log(f"注意：{len(formula_hits)} 个单元格以 = + - @ 开头，用 Excel 打开可能被当公式执行")

    if args.output:
        import json

        from databridge_core.security.paths import ensure_not_overwrite

        out = Path(args.output)
        ensure_not_overwrite(out, allow=args.overwrite)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        builder.add_artifact(out, "inspect_report")
        payload["artifacts"] = builder.artifacts

    emit(payload)

    # 有高危发现时用「校验失败」退出码，让脚本能区分"能读但不安全"
    return EXIT_VALIDATION if formula_hits else EXIT_OK
