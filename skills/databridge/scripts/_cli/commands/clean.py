"""clean —— 数据清洗：去空行、trim、去重、类型规范化、异常行隔离。

三种模式：

1. **默认（保守）**：只去空行 + trim + 可选去重。**不改变任何值的内容**。
2. ``--normalize``：按推断出的列类型做规范化（金额统一成 Decimal、日期统一成
   ISO、布尔统一成 true/false、整数校验）。推断错了会隔离该行而不是静默改错。
3. ``--config``：按目标 Schema + 映射 + 转换规则转换，等价于一次迁移演练。

无论哪种模式，转换失败的行都进隔离文件，不会悄悄消失。
"""

from __future__ import annotations

import json
from itertools import chain, islice
from pathlib import Path
from typing import Any, Iterator

from databridge_core.exceptions import ConfigError
from databridge_core.parsing import build_fields, load_table
from databridge_core.security.paths import ensure_input_preserved, ensure_not_overwrite
from databridge_core.transform import TransformContext, apply_rule, transform_row, validate_config
from databridge_core.types import FieldMapping, FieldSpec

from ..common import (
    EXIT_OK,
    EXIT_VALIDATION,
    ResultBuilder,
    emit,
    load_config,
    log,
    validate_with_schema,
)
from ..writers import write_records, write_records_with_errors

SAMPLE_FOR_TYPES = 1000
DEDUPE_MEMORY_LIMIT = 200_000
# 列数不符的告警里最多列几个行号——列全了会把警告刷成一篇日志
MISMATCH_SAMPLE = 5
# 去重值冲突的告警里最多列几个键
CONFLICT_SAMPLE = 5


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args, add_input_args, add_output_args

    p = subparsers.add_parser(
        "clean",
        help="清洗数据：去空行、trim、去重、类型规范化、异常隔离",
        description=(
            "默认只做无损清理（去空行 / trim / 去重），不改值的内容。"
            "加 --normalize 按推断类型规范化；加 --config 按目标 Schema 转换。"
        ),
    )
    add_input_args(p)
    add_output_args(p, help_text="清洗后的输出文件（.csv/.json/.jsonl/.xlsx）")
    add_common_args(p)
    p.add_argument("--normalize", action="store_true", help="按推断的列类型做规范化")
    p.add_argument("--no-trim", action="store_true", help="不去除首尾空格")
    p.add_argument("--keep-empty", dest="drop_empty", action="store_false", help="保留全空行（默认丢弃）")
    p.add_argument("--dedupe-on", help="按指定列去重（逗号分隔），保留首次出现")
    p.add_argument("--quarantine", help="隔离文件的输出路径（默认不写）")
    p.add_argument("--report", help="处理报告的输出路径（JSON）")
    p.add_argument(
        "--on-lossy",
        choices=("error", "warn", "allow"),
        default="error",
        help="有损转换策略：error 隔离该行 / warn 记录但保留 / allow 静默允许（默认 error）",
    )
    p.add_argument("--escape-formulas", action="store_true", help="导出时给 = + - @ 开头的文本加 ' 前缀（会改变内容）")


def run(args: Any) -> int:
    src = Path(args.input)
    dst = Path(args.output)
    ensure_input_preserved(src, dst)
    ensure_not_overwrite(dst, allow=args.overwrite)
    if args.quarantine:
        ensure_input_preserved(src, Path(args.quarantine))
        ensure_not_overwrite(Path(args.quarantine), allow=args.overwrite)

    config = load_config(args.config)
    validate_with_schema("clean", config)
    builder = ResultBuilder("clean", config=config or {"normalize": args.normalize})
    if args.run_id:
        builder.run_id = args.run_id
    builder.set_input(src)

    context = _build_context(config, args)
    if not args.quiet:
        log(f"清洗 {src.name} → {dst.name}（模式：{context['mode']}）")

    out_rows: list[dict[str, Any]] = []
    quarantined: list[tuple[dict[str, Any], list[str]]] = []
    warnings_seen: set[str] = set()
    seen_keys: dict[tuple[str, ...], int] = {}
    value_conflicts = 0
    conflict_keys: list[str] = []
    dropped_empty = 0
    dropped_dupe = 0
    dedupe_truncated = False
    total = 0

    with load_table(
        src,
        sheet=args.sheet,
        header_row=args.header_row,
        limit=args.limit,
        encoding=args.encoding,
        delimiter=args.delimiter,
    ) as table:
        headers = table.headers
        out_headers, fields = _prepare_fields(table, context, args)
        target_ctx = context["ctx"]

        for row_no, values in table.rows:
            total += 1
            raw = dict(zip(headers, values))

            if args.drop_empty and all(v is None or str(v).strip() == "" for v in values):
                dropped_empty += 1
                continue

            if args.dedupe_on:
                key_cols = [c.strip() for c in args.dedupe_on.split(",") if c.strip()]
                missing = [c for c in key_cols if c not in raw]
                if missing:
                    quarantined.append((raw, [f"去重列不存在: {missing}"]))
                    continue
                key = tuple(str(raw.get(c, "")).strip() for c in key_cols)
                if len(seen_keys) < DEDUPE_MEMORY_LIMIT:
                    # 键 → 整行指纹。同键但指纹不同，说明是「同键不同值」：
                    # 丢掉的不是一个完全重复的行，而是一条值不一样的数据。
                    # 静默丢弃会让金额、状态这类字段的差异彻底消失。
                    fingerprint = hash(tuple(values))
                    if key in seen_keys:
                        dropped_dupe += 1
                        if seen_keys[key] != fingerprint:
                            value_conflicts += 1
                            if len(conflict_keys) < CONFLICT_SAMPLE:
                                conflict_keys.append("、".join(f"{c}={raw.get(c)}" for c in key_cols))
                        continue
                    seen_keys[key] = fingerprint
                else:
                    dedupe_truncated = True

            if context["mode"] == "passthrough":
                record = {h: _trim(raw.get(h)) if not args.no_trim else raw.get(h) for h in out_headers}
                out_rows.append(record)
                continue

            result = transform_row(
                raw,
                context["mappings"],
                context["rules"],
                target_ctx,
                fields,
                on_lossy=args.on_lossy,
                legacy_bool=context["legacy_bool"],
            )
            if result.errors:
                quarantined.append((raw, result.errors))
            else:
                out_rows.append(result.values)
                for w in result.warnings[:3]:
                    warnings_seen.add(w)

    write_records(dst, out_headers, out_rows, escape_formulas=args.escape_formulas)
    builder.add_artifact(dst, "cleaned")

    # 列数不符由读取层记录（它才看得见被截掉的原始单元格）
    mismatches = list(table.width_mismatches)
    mismatched = len(mismatches)
    mismatch_rows = [m[0] for m in mismatches[:MISMATCH_SAMPLE]]
    dropped_cells = sum(actual - expected for _row, actual, expected in mismatches)

    if args.quarantine and quarantined:
        qpath = write_records_with_errors(args.quarantine, headers, quarantined)
        builder.add_artifact(qpath, "quarantine")

    builder.total_records = total
    builder.success_records = len(out_rows)
    builder.quarantined_records = len(quarantined)
    builder.warnings = sorted(warnings_seen)[:20]
    if mismatched:
        rows_hint = "、".join(str(r) for r in mismatch_rows)
        more = f" 等 {mismatched} 行" if mismatched > len(mismatch_rows) else ""
        tail = f"，共丢弃 {dropped_cells} 个多余单元格" if dropped_cells else ""
        # 放在最前面：这是「值被静默改变」级别的风险，比普通 warning 更该被看到
        builder.warnings.insert(
            0,
            f"有 {mismatched} 行的列数与表头不一致（表头 {len(headers)} 列）{tail}；"
            f"行号 {rows_hint}{more}。多出的单元格已被丢弃、缺少的按空值处理，"
            f"常见原因是未加引号的千分位（如 3,000.00 被拆成两列）",
        )
    if value_conflicts:
        builder.warnings.append(
            f"有 {value_conflicts} 行的去重键重复但其他列的值不同，已按「保留首次出现」处理"
            f"（键：{'；'.join(conflict_keys)}"
            + (f" 等 {value_conflicts} 处" if value_conflicts > len(conflict_keys) else "")
            + "）。被丢弃的值与保留值不一致，请确认是否符合预期"
        )
    if dedupe_truncated:
        builder.warnings.append(f"去重键超过 {DEDUPE_MEMORY_LIMIT} 个，后续行未参与去重")

    report = {
        "mode": context["mode"],
        "total_rows": total,
        "written_rows": len(out_rows),
        "quarantined_rows": len(quarantined),
        "dropped_empty_rows": dropped_empty,
        "dropped_duplicate_rows": dropped_dupe,
        "quarantine_samples": [
            {"row": raw, "errors": errors[:3]} for raw, errors in quarantined[:5]
        ],
        "columns_out": out_headers,
        "dedupe_value_conflicts": {
            "rows": value_conflicts,
            "sample_keys": list(conflict_keys),
            "policy": "keep_first" if args.dedupe_on else None,
        },
        "column_mismatch": {
            "rows": mismatched,
            "sample_row_numbers": list(mismatch_rows),
            "dropped_cells": dropped_cells,
        },
    }
    if args.report:
        rpath = Path(args.report)
        ensure_not_overwrite(rpath, allow=args.overwrite)
        rpath.parent.mkdir(parents=True, exist_ok=True)
        rpath.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        builder.add_artifact(rpath, "report")

    if not args.quiet:
        log(
            f"完成：{total} 行读入，{len(out_rows)} 行写出，"
            f"{len(quarantined)} 行隔离，{dropped_empty} 行空行丢弃，{dropped_dupe} 行重复丢弃"
        )
        if quarantined:
            log(f"隔离行示例: {quarantined[0][1][0]}")

    emit(builder.ok(report=report))
    # 有隔离行说明数据存在质量问题，用校验失败的退出码提示调用方
    return EXIT_VALIDATION if quarantined else EXIT_OK


# --------------------------------------------------------------------------- #
# 内部
# --------------------------------------------------------------------------- #
def _trim(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _build_context(config: dict[str, Any], args: Any) -> dict[str, Any]:
    """决定用哪种模式，并准备好 fields / mappings / rules。"""
    if config:
        target_fields = config.get("target_fields")
        if not target_fields:
            raise ConfigError(
                "配置里缺少 target_fields",
                hint='形如 {"target_fields": [{"name": "customer_code", "type": "string"}]}',
            )
        fields = [FieldSpec.from_dict(f) for f in target_fields]
        raw_mappings = config.get("mappings") or {}
        if not raw_mappings:
            raise ConfigError(
                "配置里缺少 mappings",
                hint='形如 {"mappings": {"customer_code": "客户编号"}}（目标字段 → 源列名）',
            )
        _check_mapping_targets(raw_mappings, fields)
        mappings = {target: FieldMapping(source, target) for target, source in raw_mappings.items()}
        rules = config.get("rules") or {}
        _check_rules(rules, {f.name for f in fields})
        return {
            "mode": "mapped",
            "fields": fields,
            "mappings": mappings,
            "rules": rules,
            "ctx": TransformContext(allowed_fields=set()),
            "legacy_bool": bool(config.get("legacy_bool", False)),
        }

    if args.normalize:
        return {"mode": "normalize", "fields": None, "mappings": {}, "rules": {}, "ctx": None, "legacy_bool": False}

    return {"mode": "passthrough", "fields": None, "mappings": {}, "rules": {}, "ctx": None, "legacy_bool": False}


def _check_mapping_targets(raw_mappings: dict[str, str], fields: list[FieldSpec]) -> None:
    known = {f.name for f in fields}
    unknown = [k for k in raw_mappings if k not in known]
    if unknown:
        raise ConfigError(
            f"mappings 里的目标字段不存在: {unknown}",
            hint=f"target_fields 已声明: {', '.join(sorted(known))}",
        )


def _check_rules(rules: dict[str, Any], allowed: set[str]) -> None:
    for target, chain in rules.items():
        if target not in allowed:
            raise ConfigError(
                f"rules 引用了不存在的目标字段: {target}",
                hint=f"可用字段: {', '.join(sorted(allowed))}",
            )
        for rule in chain:
            validate_config(rule["rule_type"], rule.get("config") or {}, allowed)


def _prepare_fields(table: Any, context: dict[str, Any], args: Any) -> tuple[list[str], list[FieldSpec]]:
    """确定输出列、字段定义，以及 normalize 模式需要的自映射。"""
    headers = table.headers
    if context["mode"] == "mapped":
        fields: list[FieldSpec] = context["fields"]
        # 映射模式下，规则里的 expression 需要能看到源列名
        context["ctx"] = TransformContext(allowed_fields=set(headers) | {f.name for f in fields})
        return [f.name for f in fields], fields

    if context["mode"] == "normalize":
        probe = list(islice(table.rows, SAMPLE_FOR_TYPES))
        fields = build_fields(headers, [r[1] for r in probe])
        # 把已读的行接回去，避免丢数据
        table.rows = chain(probe, table.rows)  # type: ignore[assignment]
        # 关键：normalize 模式没有外部 mappings，必须建立「源列 → 同名字段」的自映射，
        # 否则 transform_row 取到的 raw 永远是 None，整表被清空。
        context["mappings"] = {f.name: FieldMapping(f.name, f.name) for f in fields}
        context["ctx"] = TransformContext(allowed_fields=set(headers))
        return headers, fields

    return headers, [FieldSpec(name=h, type="string") for h in headers]


__all__ = ["add_parser", "run"]
