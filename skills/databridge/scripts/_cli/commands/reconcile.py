"""reconcile —— 源数据与目标数据的差异核对。

```bash
databridge reconcile --expected source.csv --actual migrated.csv --config recon.json
```

配置：

```json
{
  "fields": [{"name": "code", "type": "string"}, {"name": "amount", "type": "decimal"}],
  "natural_key": ["code"],
  "amount_fields": ["amount"],
  "lookups": {"city": ["上海", "北京"]}
}
```

比对口径：两侧都归一后比较，数值字段按 Decimal 比（`100` == `100.00`），
其余按字符串比（保留 `00100` 这类编码特征）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from databridge_core.exceptions import ConfigError
from databridge_core.parsing import load_table
from databridge_core.reconciliation import TargetSpec, reconcile
from databridge_core.security.paths import ensure_not_overwrite
from databridge_core.types import FieldSpec

from ..common import EXIT_OK, EXIT_VALIDATION, ResultBuilder, emit, load_config, log, validate_with_schema

MAX_DIFF_SAMPLES = 100


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args

    p = subparsers.add_parser(
        "reconcile",
        help="核对两份数据：记录数、主键、字段值、金额汇总、唯一性、关联完整性",
        description="比对「预期数据」与「实际数据」，6 个维度出结论。差异可定位到自然键。",
    )
    p.add_argument("--expected", required=True, help="预期数据文件（如源数据经清洗/转换后的结果）")
    p.add_argument("--actual", required=True, help="实际数据文件（如已导入目标系统的导出）")
    p.add_argument("--sheet", help="Excel 工作表名（应用到两个输入）")
    p.add_argument("--header-row", type=int, default=1, help="表头行号（应用到两个输入）")
    p.add_argument("--encoding", help="强制指定编码（默认自动探测）")
    p.add_argument("--delimiter", help="CSV 分隔符（默认自动探测）")
    add_common_args(p)
    p.add_argument("--output", "-o", "--report", dest="output", help="把完整核对结果写成 JSON 文件")
    p.add_argument("--max-differences", type=int, default=500, help="差异明细上限")


def _parse_spec(config: dict[str, Any]) -> TargetSpec:
    fields = config.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ConfigError(
            "配置缺少 fields",
            hint='形如 {"fields": [{"name": "code"}, {"name": "amount", "type": "decimal"}]}',
        )
    natural_key = config.get("natural_key")
    if not isinstance(natural_key, list) or not natural_key:
        raise ConfigError(
            "配置缺少 natural_key",
            hint='形如 {"natural_key": ["code"]}，用于判断两行是不是同一条记录',
        )
    specs = [FieldSpec.from_dict(f) for f in fields]
    known = {f.name for f in specs}
    unknown = [k for k in natural_key if k not in known]
    if unknown:
        raise ConfigError(f"natural_key 里的字段未在 fields 中声明: {unknown}")
    return TargetSpec(fields=tuple(specs), natural_key=tuple(natural_key))


def _load_rows(path: Path, args: Any) -> tuple[list[str], list[dict[str, Any]]]:
    with load_table(
        path,
        sheet=args.sheet,
        header_row=args.header_row,
        encoding=args.encoding,
        delimiter=args.delimiter,
    ) as table:
        headers = table.headers
        rows = [dict(zip(headers, values)) for _n, values in table.rows]
    return headers, rows


def run(args: Any) -> int:
    config = load_config(args.config)
    validate_with_schema("reconcile", config)
    spec = _parse_spec(config)

    expected_path = Path(args.expected)
    actual_path = Path(args.actual)
    if expected_path.resolve() == actual_path.resolve():
        raise ConfigError(
            "预期文件与实际文件是同一个文件",
            hint="核对要比对两份数据，指向同一文件没有意义",
        )

    builder = ResultBuilder("reconcile", config=config)
    if args.run_id:
        builder.run_id = args.run_id
    builder.set_input(expected_path)

    if not args.quiet:
        log(f"核对 {expected_path.name} ↔ {actual_path.name}")

    expected_headers, expected_rows = _load_rows(expected_path, args)
    actual_headers, actual_rows = _load_rows(actual_path, args)

    missing_cols = [f.name for f in spec.fields if f.name not in expected_headers]
    if missing_cols:
        raise ConfigError(
            f"预期文件缺少配置要求的列: {missing_cols}",
            hint=f"该文件的列是: {', '.join(expected_headers)}",
        )
    missing_actual = [f.name for f in spec.fields if f.name not in actual_headers]
    if missing_actual:
        raise ConfigError(
            f"实际文件缺少配置要求的列: {missing_actual}",
            hint=f"该文件的列是: {', '.join(actual_headers)}",
        )

    lookups = {k: {str(v) for v in vals} for k, vals in (config.get("lookups") or {}).items()}
    amount_fields = config.get("amount_fields")

    outcome = reconcile(
        expected_rows,
        actual_rows,
        spec,
        amount_fields=amount_fields,
        lookups=lookups or None,
        max_differences=args.max_differences,
    )

    builder.total_records = outcome.summary["expected_rows"]
    builder.success_records = len(outcome.checks) - outcome.summary["failed"]
    builder.failed_records = outcome.summary["failed"]

    report = {
        "status": outcome.status,
        "summary": outcome.summary,
        "checks": outcome.checks,
        "differences": outcome.differences[:MAX_DIFF_SAMPLES],
        "differences_total": outcome.summary["differences"],
        "inputs": {
            "expected": {"path": str(expected_path.resolve()), "rows": len(expected_rows)},
            "actual": {"path": str(actual_path.resolve()), "rows": len(actual_rows)},
        },
    }

    if args.output:
        rp = Path(args.output)
        ensure_not_overwrite(rp, allow=args.overwrite)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        builder.add_artifact(rp, "report")

    if not args.quiet:
        log(f"结论：{outcome.status}（{outcome.summary['passed']} 项通过 / {outcome.summary['failed']} 项失败）")
        for c in outcome.checks:
            if c["status"] != "PASS":
                log(f"  {c['label']}: {c['status']}  差异 {c['difference']}")

    emit(builder.ok(reconciliation=report))
    return EXIT_OK if outcome.status == "PASS" else EXIT_VALIDATION
