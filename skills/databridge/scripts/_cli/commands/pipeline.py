"""run —— 按配置文件声明的步骤顺序执行，支持中断后续跑。

```bash
databridge run --config pipeline.json --output-dir out/
databridge resume --state out/.databridge-state.json
```

`pipeline.json`：

```json
{
  "pipeline": [
    {"step": "inspect",  "input": "raw.xlsx",  "output": "out/00-inspect.json"},
    {"step": "clean",    "input": "raw.xlsx",  "output": "out/01-clean.csv",
     "normalize": true, "quarantine": "out/01-bad.csv"},
    {"step": "validate", "input": "out/01-clean.csv", "config": "rules.json",
     "output": "out/02-validate.json"}
  ]
}
```

约定：

- 每步是一个独立子进程，行为与单独敲命令完全一致（不多一套逻辑）
- 上一步失败就停，已完成的步骤记在 state 文件里，可 ``resume`` 续跑
- ``output`` 对 ``clean``/``convert``/``merge`` 是数据文件；对 ``inspect``/``profile``/
  ``validate``/``reconcile`` 是报告 JSON
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from databridge_core.exceptions import ConfigError

from ..common import (
    EXIT_INPUT,
    EXIT_OK,
    EXIT_VALIDATION,
    ResultBuilder,
    emit,
    load_config,
    log,
    new_run_id,
    validate_with_schema,
)

CLI = Path(__file__).resolve().parents[2] / "databridge.py"
STATE_NAME = ".databridge-state.json"

SUPPORTED_STEPS = ("inspect", "profile", "clean", "convert", "merge", "map", "validate", "reconcile")

# 每步允许透传的可选参数名 -> CLI 参数名
FLAG_MAP = {
    "normalize": "--normalize",
    "dedupe_on": "--dedupe-on",
    "quarantine": "--quarantine",
    "report": "--report",
    "sheet": "--sheet",
    "header_row": "--header-row",
    "encoding": "--encoding",
    "delimiter": "--delimiter",
    "limit": "--limit",
    "on_lossy": "--on-lossy",
    "add_source": "--add-source",
    "dedupe": "--dedupe",
    "on": "--on",
    "escape_formulas": "--escape-formulas",
}

BOOL_FLAGS = {"normalize", "add_source", "dedupe", "escape_formulas"}


def add_parser(subparsers: Any) -> None:
    from ..common import add_common_args

    p = subparsers.add_parser(
        "run",
        help="按配置声明的步骤跑完整流水线（可中断续跑）",
        description="读 pipeline.json，逐步执行 clean/validate 等命令。失败即停，状态可续跑。",
    )
    add_common_args(p)
    p.add_argument("--pipeline", dest="config", required=True, help="流水线配置 JSON")
    p.add_argument("--output-dir", help="步骤输出目录（配置里用相对路径时的基准）")
    p.add_argument("--state", help="状态文件路径（默认 <output-dir>/.databridge-state.json）")
    p.add_argument("--start-from", type=int, default=0, help="从第几个步骤开始（从 0 计）")


def resume_parser(subparsers: Any) -> None:
    p = subparsers.add_parser(
        "resume",
        help="从上次中断的步骤继续执行",
        description="读 state 文件，跳过已成功的步骤，从失败或未执行的那一步继续。",
    )
    p.add_argument("--state", required=True, help="state 文件路径")
    p.add_argument("--overwrite", action="store_true", help="允许覆盖已存在的输出文件")
    p.add_argument("--debug", action="store_true", help="出错时打印堆栈")
    p.add_argument("--quiet", action="store_true", help="不输出诊断日志")


def _parse_steps(config: dict[str, Any]) -> list[dict[str, Any]]:
    steps = config.get("pipeline")
    if not isinstance(steps, list) or not steps:
        raise ConfigError(
            "配置缺少 pipeline",
            hint='形如 {"pipeline": [{"step": "clean", "input": "a.csv", "output": "b.csv"}]}',
        )
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ConfigError(f"第 {i + 1} 个步骤不是对象")
        use = step.get("step")
        if use not in SUPPORTED_STEPS:
            raise ConfigError(
                f"第 {i + 1} 个步骤的类型 {use!r} 不支持",
                hint=f"可用步骤: {', '.join(SUPPORTED_STEPS)}",
            )
        if not step.get("input"):
            raise ConfigError(f"第 {i + 1} 个步骤（{use}）缺少 input")
    return steps


def _build_command(step: dict[str, Any], output_dir: Path | None, overwrite: bool) -> list[str]:
    use = step["step"]
    cmd = [sys.executable, str(CLI), use]

    if use == "merge":
        inputs = step.get("inputs") or [step["input"]]
        cmd += ["--inputs", *[str(_resolve(p, output_dir)) for p in inputs]]
    elif use == "reconcile":
        cmd += ["--expected", str(_resolve(step["input"], output_dir))]
        actual = step.get("actual")
        if not actual:
            raise ConfigError(f"reconcile 步骤缺少 actual", hint="指定要比对的另一份数据文件")
        cmd += ["--actual", str(_resolve(actual, output_dir))]
    else:
        cmd += ["--input", str(_resolve(step["input"], output_dir))]

    if step.get("output"):
        cmd += ["--output", str(_resolve(step["output"], output_dir))]
    if step.get("config"):
        cmd += ["--config", str(_resolve(step["config"], output_dir))]
    if step.get("target_schema"):
        cmd += ["--target-schema", str(_resolve(step["target_schema"], output_dir))]

    for key, flag in FLAG_MAP.items():
        if key not in step:
            continue
        value = step[key]
        if key in BOOL_FLAGS:
            if value:
                cmd.append(flag)
        elif value is not None:
            cmd += [flag, str(_resolve(value, output_dir) if key in ("quarantine", "report") else value)]

    cmd.extend(["--quiet"])
    if overwrite:
        cmd.append("--overwrite")
    return cmd


def _resolve(value: Any, base: Path | None) -> Path:
    p = Path(str(value))
    if p.is_absolute() or base is None:
        return p
    return base / p


def _execute(
    steps: list[dict[str, Any]],
    *,
    output_dir: Path | None,
    state_path: Path,
    state: dict[str, Any],
    start_index: int,
    builder: ResultBuilder,
    quiet: bool,
    overwrite: bool,
) -> int:
    """顺序执行步骤，边跑边写 state。返回退出码。"""
    for index in range(start_index, len(steps)):
        step = steps[index]
        use = step["step"]
        cmd = _build_command(step, output_dir, overwrite)
        if not quiet:
            log(f"[{index + 1}/{len(steps)}] {use}")

        proc = subprocess.run(cmd, capture_output=True, text=True)

        # 退出码 4 = 数据有隔离行/校验不通过，**不是运行失败**：
        # 隔离是特性，流水线要继续往下走，最后整体返回 4 提示"跑完了但数据有问题"。
        if proc.returncode == 0:
            step_status = "success"
        elif proc.returncode == EXIT_VALIDATION:
            step_status = "success_with_findings"
        else:
            step_status = "failed"

        record = {
            "index": index,
            "step": use,
            "status": step_status,
            "exit_code": proc.returncode,
            "command": " ".join(cmd[2:]),
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            payload = json.loads(proc.stdout)
            record["run_id"] = payload.get("run_id")
            record["statistics"] = payload.get("statistics")
            record["artifacts"] = [a.get("path") for a in payload.get("artifacts") or []]
            if proc.returncode not in (0, EXIT_VALIDATION):
                record["error"] = payload.get("error")
        except json.JSONDecodeError:
            record["stdout_head"] = proc.stdout[:300]

        # 替换同名步骤记录，保证续跑时状态不重复堆积
        state["steps"] = [s for s in state["steps"] if s.get("index") != index]
        state["steps"].append(record)
        state["steps"].sort(key=lambda s: s.get("index", 0))
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        _write_state(state_path, state)

        if step_status.startswith("success"):
            builder.success_records += 1
            if step_status == "success_with_findings":
                quant = (record.get("statistics") or {}).get("quarantined_records", 0)
                if not quiet:
                    log(f"  完成，但有 {quant} 行被隔离——已记入报告，继续下一步")
            continue

        builder.failed_records += 1
        state["status"] = "failed"
        state["failed_step"] = index
        _write_state(state_path, state)
        if not quiet:
            err = record.get("error") or {}
            log(f"  失败（退出码 {proc.returncode}）：{err.get('message', '')}")
            if err.get("hint"):
                log(f"  建议: {err['hint']}  → 修复后执行 databridge resume --state {state_path}")
        return proc.returncode if proc.returncode in (EXIT_VALIDATION, EXIT_INPUT) else 5

    # 全部步骤跑完，但中途有隔离/校验发现时仍返回 4，让调用方知道数据不干净
    had_findings = any(s.get("status") == "success_with_findings" for s in state["steps"])
    state["status"] = "success_with_findings" if had_findings else "success"
    state["failed_step"] = None
    _write_state(state_path, state)
    return EXIT_VALIDATION if had_findings else EXIT_OK


def _write_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def run(args: Any) -> int:
    config = load_config(args.config)
    validate_with_schema("run", config)
    steps = _parse_steps(config)

    output_dir = Path(args.output_dir) if args.output_dir else None
    if output_dir:
        output_dir.mkdir(parents=True, exist_ok=True)
    state_path = Path(args.state) if args.state else ((output_dir or Path(".")) / STATE_NAME)

    builder = ResultBuilder("run", config=config)
    if args.run_id:
        builder.run_id = args.run_id

    state = {
        "run_id": builder.run_id,
        "config": str(Path(args.config).resolve()),
        "output_dir": str(output_dir.resolve()) if output_dir else None,
        "steps_total": len(steps),
        "steps": [],
        "status": "running",
        "failed_step": None,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_state(state_path, state)

    if not args.quiet:
        log(f"流水线 {len(steps)} 步，状态文件 {state_path}")

    builder.total_records = len(steps)
    code = _execute(
        steps,
        output_dir=output_dir,
        state_path=state_path,
        state=state,
        start_index=args.start_from,
        builder=builder,
        quiet=args.quiet,
        overwrite=args.overwrite,
    )

    builder.add_artifact(state_path, "run_state")
    emit(
        builder.ok(
            pipeline={
                "steps_total": len(steps),
                "steps_done": sum(1 for s in state["steps"] if str(s.get("status", "")).startswith("success")),
                "status": state["status"],
                "failed_step": state["failed_step"],
                "state_file": str(state_path),
                "steps": state["steps"],
            }
        )
    )
    return code


def resume(args: Any) -> int:
    state_path = Path(args.state)
    if not state_path.exists():
        raise ConfigError(
            f"状态文件不存在: {state_path}",
            hint="先跑 databridge run，或用 --state 指定正确的路径",
        )
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"状态文件损坏: {exc.msg}") from exc

    config_path = state.get("config")
    if not config_path or not Path(config_path).exists():
        raise ConfigError(
            f"状态文件引用的流水线配置不存在: {config_path}",
            hint="配置文件被移动或删除了，无法续跑",
        )

    steps = _parse_steps(load_config(config_path))
    done = {s["index"] for s in state.get("steps", []) if s.get("status") == "success"}
    failed = state.get("failed_step")

    # 从失败那一步开始；没有失败记录就从第一个未完成的开始
    if failed is not None:
        start_index = int(failed)
    else:
        start_index = 0
        while start_index in done and start_index < len(steps):
            start_index += 1

    if start_index >= len(steps):
        if not args.quiet:
            log("所有步骤都已成功，无需续跑")
        return EXIT_OK

    output_dir = Path(state["output_dir"]) if state.get("output_dir") else None
    builder = ResultBuilder("resume", config={"from": start_index})
    builder.run_id = state.get("run_id") or new_run_id()
    builder.total_records = len(steps) - start_index

    if not args.quiet:
        log(f"从第 {start_index + 1} 步续跑（共 {len(steps)} 步，已完成 {len(done)} 步）")

    state["status"] = "running"
    code = _execute(
        steps,
        output_dir=output_dir,
        state_path=state_path,
        state=state,
        start_index=start_index,
        builder=builder,
        quiet=args.quiet,
        overwrite=args.overwrite,
    )

    builder.add_artifact(state_path, "run_state")
    emit(
        builder.ok(
            pipeline={
                "resumed_from": start_index,
                "steps_total": len(steps),
                "status": state["status"],
                "failed_step": state["failed_step"],
                "state_file": str(state_path),
            }
        )
    )
    return code


__all__ = ["add_parser", "resume_parser", "run", "resume"]
