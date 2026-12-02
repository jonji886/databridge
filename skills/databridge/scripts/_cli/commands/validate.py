"""validate —— 按配置的规则做质量校验，输出失败明细。

配置：

```json
{
  "fields": [{"name": "code", "type": "string"}, {"name": "amount", "type": "decimal"}],
  "rules": [
    {"code": "REQ-CODE", "rule_type": "required", "target_fields": ["code"]},
    {"code": "UNQ-CODE", "rule_type": "unique", "target_fields": ["code"]},
    {"code": "RNG-AMT", "rule_type": "range", "target_fields": ["amount"], "config": {"min": 0}},
    {"code": "WARN-STATUS", "rule_type": "enum", "target_fields": ["status"],
     "config": {"allowed": ["ACTIVE"]}, "severity": "WARNING"}
  ],
  "lookups": {"city": ["上海", "北京"]}
}
```

`lookups` 用于 `lookup` 规则，值是允许的取值集合。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from databridge_core.exceptions import ConfigError
from databridge_core.parsing import load_table
from databridge_core.types import ValidationRuleSpec
from databridge_core.validation import identity_check, validate_rows

from ..common import (
    EXIT_OK,
    EXIT_VALIDATION,
    ResultBuilder,
    emit,
    load_config,
    log,
    validate_with_schema,
)

MAX_FAILURE_SAMPLES = 50


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args, add_input_args

    p = subparsers.add_parser(
        "validate",
        help="质量校验：必填/唯一/格式/范围/枚举/跨字段/关联/表达式 8 类规则",
        description="按 JSON 配置的规则校验数据，输出失败明细。配置错在开跑前就报。",
    )
    add_input_args(p)
    add_common_args(p)
    p.add_argument("--output", "-o", "--report", dest="output", help="把完整校验结果写成 JSON 文件")
    p.add_argument("--max-failures", type=int, default=10_000, help="失败明细上限（超出只计数）")


def _parse_rules(config: dict[str, Any]) -> tuple[list[ValidationRuleSpec], set[str]]:
    raw_rules = config.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ConfigError(
            "配置缺少 rules",
            hint='形如 {"rules": [{"code": "REQ", "rule_type": "required", "target_fields": ["code"]}]}',
        )
    fields = [f.get("name") for f in (config.get("fields") or []) if isinstance(f, dict) and f.get("name")]
    rules = [ValidationRuleSpec.from_dict(r) for r in raw_rules]
    return rules, set(fields)


def _parse_lookups(config: dict[str, Any]) -> dict[str, set[str]]:
    raw = config.get("lookups") or {}
    if not isinstance(raw, dict):
        raise ConfigError("lookups 必须是对象", hint='形如 {"city": ["上海", "北京"]}')
    out: dict[str, set[str]] = {}
    for key, values in raw.items():
        if not isinstance(values, list):
            raise ConfigError(f"lookups.{key} 必须是数组")
        out[str(key)] = {str(v) for v in values}
    return out


def run(args: Any) -> int:
    config = load_config(args.config)
    if not config:
        raise ConfigError(
            "validate 需要 --config",
            hint="提供 fields 与 rules；规则清单见 references/rules.md",
        )

    validate_with_schema("validate", config)
    rules, allowed_fields = _parse_rules(config)
    lookups = _parse_lookups(config)

    builder = ResultBuilder("validate", config=config)
    if args.run_id:
        builder.run_id = args.run_id

    src = Path(args.input)
    builder.set_input(src)
    if not args.quiet:
        log(f"校验 {src.name}（{len(rules)} 条规则）")

    with load_table(
        src,
        sheet=args.sheet,
        header_row=args.header_row,
        limit=args.limit,
        encoding=args.encoding,
        delimiter=args.delimiter,
    ) as table:
        headers = table.headers
        missing = sorted(allowed_fields - set(headers)) if allowed_fields else []
        if missing:
            raise ConfigError(
                f"配置里的字段在数据中不存在: {missing}",
                hint=f"文件的列是: {', '.join(headers)}",
            )
        rows = [(row_no, dict(zip(headers, values))) for row_no, values in table.rows]

    outcome = validate_rows(
        rows,
        rules,
        lookups=lookups or None,
        allowed_fields=set(headers),
        max_failures=args.max_failures,
    )
    identity_ok, identity_diff = identity_check(outcome)

    builder.total_records = outcome.total
    builder.success_records = outcome.passed
    builder.quarantined_records = outcome.quarantined
    builder.failed_records = outcome.failed

    report = {
        "summary": outcome.summary(),
        "identity": {"ok": identity_ok, "difference": identity_diff, "formula": "total = passed + failed"},
        "failures": [
            {
                "row": f.row_index,
                "rule": f.rule_code,
                "field": f.field,
                "message": f.message,
                "severity": f.severity,
                "quarantined": f.quarantined,
                "details": f.details,
            }
            for f in outcome.failures[:MAX_FAILURE_SAMPLES]
        ],
        "failures_total_sampled": min(len(outcome.failures), MAX_FAILURE_SAMPLES),
        "rules_evaluated": [r.code for r in rules],
    }

    if args.output:
        rp = Path(args.output)
        from databridge_core.security.paths import ensure_not_overwrite

        ensure_not_overwrite(rp, allow=args.overwrite)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        builder.add_artifact(rp, "report")

    if not args.quiet:
        s = report["summary"]
        log(
            f"完成：{s['total']} 行，{s['passed']} 通过，{s['failed']} 失败，{s['quarantined']} 需隔离"
        )
        for code, count in sorted(s["failures_by_rule"].items(), key=lambda kv: -kv[1])[:5]:
            log(f"  {code}: {count} 次")

    emit(builder.ok(report=report))
    return EXIT_VALIDATION if outcome.failed else EXIT_OK
