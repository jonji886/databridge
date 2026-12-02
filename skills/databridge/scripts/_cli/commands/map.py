"""map —— 生成字段映射建议（纯确定性，不调用大模型）。

```bash
databridge map --input legacy.csv --target-schema target.json
```

`target.json`：

```json
{
  "fields": [
    {"name": "customer_code", "type": "string", "required": true, "aliases": ["客户编号", "客户编码"]},
    {"name": "phone", "type": "phone", "aliases": ["手机号", "联系电话"]},
    {"name": "customer_tier", "type": "string", "enum": ["KA", "VIP"], "aliases": ["客户等级"]}
  ],
  "synonyms": {"customer_code": ["客户号"]}
}
```

输出可以直接改写成 `clean --config` 需要的 `mappings`。

**关于置信度**：`confidence` 是「字段名相似度 × 类型兼容系数」，不是正确率。
低于 0.85 或与次优候选分差 < 0.1 的，一律标 `requires_confirmation: true`。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from databridge_core.exceptions import ConfigError
from databridge_core.mapping import (
    compute_coverage,
    detect_conflicts,
    suggest_mappings,
    unmapped_source_fields,
    unmapped_target_fields,
)
from databridge_core.parsing import build_field_details, load_table
from databridge_core.security.paths import ensure_not_overwrite
from databridge_core.types import FieldMapping, FieldSpec

from ..common import EXIT_OK, ResultBuilder, emit, load_config, log

SAMPLE_ROWS = 1000


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args, add_input_args

    p = subparsers.add_parser(
        "map",
        help="生成字段映射建议：哪个源列该进哪个目标字段，哪些有歧义",
        description=(
            "纯确定性算法（字段名 + 别名 + 类型兼容），不调用大模型。"
            "输出可直接转成 clean --config 的 mappings。"
        ),
    )
    add_input_args(p)
    add_common_args(p)
    p.add_argument("--target-schema", required=True, help="目标结构 JSON 文件")
    p.add_argument("--exclude", nargs="*", default=[], help="已被人工占用的目标字段，不再建议")
    p.add_argument("--output", "-o", help="把映射结果写成 JSON（可直接用于 clean --config）")
    p.add_argument(
        "--use-ai",
        action="store_true",
        help="预留：接入大模型做语义建议。当前版本未实现，传了会报错",
    )


def _load_target(path: str) -> tuple[list[FieldSpec], dict[str, list[str]]]:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"目标结构文件不存在: {p}", hint="检查 --target-schema 路径")
    try:
        payload = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"目标结构不是合法 JSON: {exc.msg}（第 {exc.lineno} 行）",
            hint="检查是否有多余逗号",
        ) from exc

    # 目标结构在 clean 的配置里叫 target_fields；这里两种写法都接受，
    # 避免同一概念两个名字把人绕晕（推荐 target_fields，可直接喂给 clean --config）
    fields = payload.get("target_fields") or payload.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ConfigError(
            "目标结构缺少 target_fields",
            hint='形如 {"target_fields": [{"name": "customer_code", "type": "string"}]}',
        )
    specs = [FieldSpec.from_dict(f) for f in fields]
    names = [f.name for f in specs]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ConfigError(f"目标字段重名: {sorted(dupes)}")

    synonyms = payload.get("synonyms") or {}
    if not isinstance(synonyms, dict):
        raise ConfigError("synonyms 必须是对象", hint='形如 {"customer_code": ["客户号"]}')
    return specs, {k: [str(x) for x in v] for k, v in synonyms.items()}


def run(args: Any) -> int:
    if args.use_ai:
        raise ConfigError(
            "--use-ai 在当前版本未实现",
            hint="当前只有确定性基线（字段名 + 别名 + 类型兼容）。需要语义理解时先人工确认建议",
        )

    target_fields, synonyms = _load_target(args.target_schema)
    builder = ResultBuilder("map", config={"target": args.target_schema, "exclude": args.exclude})
    if args.run_id:
        builder.run_id = args.run_id

    src = Path(args.input)
    builder.set_input(src)
    if not args.quiet:
        log(f"分析 {src.name} → {len(target_fields)} 个目标字段")

    with load_table(
        src,
        sheet=args.sheet,
        header_row=args.header_row,
        limit=SAMPLE_ROWS,
        encoding=args.encoding,
        delimiter=args.delimiter,
    ) as table:
        headers = table.headers
        rows = list(table.rows)
        source_details = build_field_details(headers, [r[1] for r in rows])

    proposals = suggest_mappings(
        source_details,
        target_fields,
        synonyms,
        exclude_targets=args.exclude,
    )
    mappings = [FieldMapping(p.source_field, p.target_field) for p in proposals]
    conflicts = detect_conflicts(mappings)
    # 覆盖率看的是"有没有建议"，与"是否已确认"是两回事：
    # 建议全部标了需确认（确定性算法不该替人拍板），但覆盖率仍应反映映射完整度。
    coverage = compute_coverage(
        target_fields,
        approved_targets=[p.target_field for p in proposals],
        pending_count=sum(1 for p in proposals if p.requires_confirmation),
    )
    unmatched_source = unmapped_source_fields(source_details, proposals)
    unmatched_target = unmapped_target_fields(target_fields, proposals)

    builder.total_records = len(headers)
    builder.success_records = len(proposals)

    result = {
        "proposals": [p.as_dict() for p in proposals],
        "conflicts": [c.as_dict() for c in conflicts],
        "coverage": coverage,
        "coverage_note": "ready 表示必填字段都有映射建议；这些建议仍需人工确认后才能用于 clean",
        "unmapped_source_fields": unmatched_source,
        "unmapped_target_fields": unmatched_target,
        "needs_confirmation": [p.source_field for p in proposals if p.requires_confirmation],
    }

    if args.output:
        out = Path(args.output)
        ensure_not_overwrite(out, allow=args.overwrite)
        out.parent.mkdir(parents=True, exist_ok=True)
        # 直接产出 clean --config 可用的片段
        config_fragment = {
            "target_fields": [f.to_dict() for f in target_fields],
            "mappings": {p.target_field: p.source_field for p in proposals if not p.requires_confirmation},
            "_unconfirmed": {
                p.target_field: p.source_field for p in proposals if p.requires_confirmation
            },
        }
        out.write_text(json.dumps(config_fragment, ensure_ascii=False, indent=2), encoding="utf-8")
        builder.add_artifact(out, "mapping_config")

    if not args.quiet:
        log(f"建议 {len(proposals)} 条映射，其中 {len(result['needs_confirmation'])} 条需人工确认")
        if conflicts:
            log(f"冲突 {len(conflicts)} 处：{', '.join(c.target_field for c in conflicts)}")
        if unmatched_target:
            log(f"未被映射的目标字段：{', '.join(unmatched_target[:8])}")

    emit(builder.ok(mapping=result))
    return EXIT_OK
