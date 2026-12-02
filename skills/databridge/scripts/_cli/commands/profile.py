"""profile —— 逐列画像：空值、唯一值、重复率、长度、格式异常、PII 脱敏。

全量遍历（画像的意义就是准确）。想只看抽样，用 ``--limit``。
"""

from __future__ import annotations

import json
from itertools import chain, islice
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from databridge_core.parsing import build_fields, load_table
from databridge_core.profiling import profile_columns_summary, profile_records
from databridge_core.security.paths import ensure_not_overwrite

from ..common import EXIT_OK, ResultBuilder, emit, log

SAMPLE_FOR_TYPES = 1000


def _records(headers: Sequence[str], rows: Iterator[tuple[int, list[str]]]) -> Iterator[Mapping[str, Any]]:
    for _row_no, values in rows:
        yield dict(zip(headers, values))


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args, add_input_args

    p = subparsers.add_parser(
        "profile",
        help="逐列统计：空值率、唯一值、重复率、长度分布、格式异常",
        description="全量扫描做列画像。PII 列（手机/邮箱/身份证/银行卡/地址）的样例值会自动脱敏。",
    )
    add_input_args(p)
    add_common_args(p)
    p.add_argument("--max-distinct", type=int, default=1000, help="每列最多记录多少个不同值（超出后唯一值是下界）")
    p.add_argument("--output", "-o", "--output-json", dest="output", help="把完整画像另存为 JSON 文件")
    p.add_argument("--no-mask", action="store_true", help="不对 PII 脱敏（仅用于内部排查）")


def run(args: Any) -> int:
    builder = ResultBuilder("profile", config={"max_distinct": args.max_distinct})
    if args.run_id:
        builder.run_id = args.run_id

    src = Path(args.input)
    builder.set_input(src)
    if not args.quiet:
        log(f"扫描 {src.name} ...")

    with load_table(
        src,
        sheet=args.sheet,
        header_row=args.header_row,
        limit=args.limit,
        encoding=args.encoding,
        delimiter=args.delimiter,
    ) as table:
        headers = table.headers
        # 先抽样推断类型，再把已读的行接回去——profile 需要全量数据
        probe = list(islice(table.rows, SAMPLE_FOR_TYPES))
        fields = build_fields(headers, [r[1] for r in probe])
        rows = chain(probe, table.rows)
        profile = profile_records(
            fields,
            _records(headers, rows),
            max_distinct=args.max_distinct,
            mask_pii=not args.no_mask,
        )

    builder.total_records = profile.total_rows
    builder.success_records = profile.total_rows

    summary = profile_columns_summary(profile)

    if args.output:
        out = Path(args.output)
        ensure_not_overwrite(out, allow=args.overwrite)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(profile.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        builder.add_artifact(out, "profile")

    if not args.quiet:
        log(
            f"共 {profile.total_rows} 行 / {len(profile.columns)} 列；"
            f"{summary['columns_with_nulls']} 列有空值，"
            f"{summary['columns_with_anomalies']} 列格式异常，"
            f"{len(summary['pii_columns'])} 列疑似 PII"
        )

    emit(builder.ok(profile=profile.as_dict(), summary=summary))
    return EXIT_OK
