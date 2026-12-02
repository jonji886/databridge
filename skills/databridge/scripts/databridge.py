#!/usr/bin/env python3
"""DataBridge CLI —— AI 数据清洗、转换与迁移准备。

用法：
    python3 databridge.py <command> [options]

命令：
    inspect     看结构（只读）
    profile     逐列画像
    clean       清洗（去空行/trim/去重/类型规范化/异常隔离）
    convert     格式转换
    merge       多文件合并
    map         字段映射建议（确定性算法）
    validate    质量校验（8 类规则）
    reconcile   两份数据核对（6 个维度）
    run         按配置跑完整流水线
    resume      从上次中断处续跑

输出约定：stdout 是一个 JSON 对象，stderr 是给人看的日志。
退出码：0 成功 / 2 参数或配置错 / 3 输入文件错 / 4 数据校验失败 / 5 执行异常 / 6 中断
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _cli.common import EXIT_CODES, run_command  # noqa: E402
from _cli.commands import (  # noqa: E402
    clean,
    convert,
    inspect,
    map as map_cmd,
    merge,
    pipeline,
    profile,
    reconcile,
    validate,
)

PROG = "databridge"
VERSION = "0.2.4"

COMMANDS = {
    "inspect": inspect,
    "profile": profile,
    "clean": clean,
    "convert": convert,
    "merge": merge,
    "map": map_cmd,
    "validate": validate,
    "reconcile": reconcile,
}

# run / resume 共用 pipeline 模块，但入口函数不同
PIPELINE_COMMANDS = {"run": pipeline.run, "resume": pipeline.resume}


EPILOG = """\
示例：
  # 先看结构
  databridge inspect --input dirty.xlsx

  # 看数据质量
  databridge profile --input dirty.xlsx --output-json profile.json

  # 清洗（保守模式：只去空行和 trim，不改值）
  databridge clean --input dirty.xlsx --output clean.csv

  # 清洗（按推断类型规范化，坏行进隔离文件）
  databridge clean --input dirty.xlsx --output clean.csv \\
      --normalize --quarantine bad_rows.csv

  # 按目标 Schema 转换（迁移演练）
  databridge clean --input legacy.csv --output ready.csv \\
      --config mapping.json --quarantine bad.csv

  # 格式转换
  databridge convert --input data.csv --output data.json
  databridge convert --input data.xlsx --output data.jsonl --sheet 客户

  # 合并多个文件（按列名对齐）
  databridge merge --inputs a.csv b.csv c.csv --output merged.csv --add-source

退出码：
  0 成功   2 参数/配置错   3 输入文件错   4 数据校验失败   5 执行异常   6 中断
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="DataBridge —— AI 数据清洗、转换与迁移准备（确定性引擎，不依赖大模型）",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {VERSION}")
    sub = parser.add_subparsers(dest="command", metavar="<command>", required=True)
    for module in COMMANDS.values():
        module.add_parser(sub)
    pipeline.add_parser(sub)
    pipeline.resume_parser(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in PIPELINE_COMMANDS:
        return run_command(args.command, PIPELINE_COMMANDS[args.command], args)
    handler = COMMANDS.get(args.command)
    if handler is None:  # argparse 已保证不会走到这里
        parser.print_help(sys.stderr)
        return 2
    return run_command(args.command, handler.run, args)


if __name__ == "__main__":
    sys.exit(main())
