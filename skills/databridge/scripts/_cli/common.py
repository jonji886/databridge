"""CLI 公共设施：输出协议、退出码、run_id、指纹、错误映射。

约定（对应需求 §7）：

- stdout 只输出**一个** JSON 对象，便于 Agent 解析
- stderr 输出诊断日志与进度，人类可读
- 退出码固定：0 成功 / 2 参数或配置错 / 3 输入文件错 / 4 数据校验失败 / 5 执行异常 / 6 中断
- 失败时 JSON 里必须带 ``error.hint``，给出可执行的修复建议
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

# --------------------------------------------------------------------------- #
# 退出码
# --------------------------------------------------------------------------- #
EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_INPUT = 3
EXIT_VALIDATION = 4
EXIT_EXECUTION = 5
EXIT_INTERRUPTED = 6

EXIT_CODES = {
    EXIT_OK: "成功",
    EXIT_CONFIG: "参数或配置错误",
    EXIT_INPUT: "输入文件错误",
    EXIT_VALIDATION: "数据校验失败",
    EXIT_EXECUTION: "执行异常",
    EXIT_INTERRUPTED: "任务中断",
}


def _import_core() -> Any:
    """确保能 import databridge_core。

    两种布局：

    - 发布包：``<skill>/scripts/_vendor/databridge_core``
    - 开发态：``<repo>/packages/databridge_core/src/databridge_core``

    注意 ``__file__`` 在 ``scripts/_cli/common.py``，所以：

    - ``here.parent``      = ``scripts/_cli``
    - ``here.parent.parent`` = ``scripts``   ← 发布包的 _vendor 在这一层
    - ``here.parents[4]``  = 仓库根          ← 开发态的 packages 在这一层
    """
    try:
        import databridge_core  # noqa: F401

        return databridge_core
    except ImportError:
        pass

    here = Path(__file__).resolve()
    candidates = [
        here.parent.parent / "_vendor",  # 发布包：scripts/_vendor
        here.parents[4] / "packages" / "databridge_core" / "src",  # 开发态
    ]
    tried: list[str] = []
    for cand in candidates:
        tried.append(str(cand))
        if cand.exists() and str(cand) not in sys.path:
            sys.path.insert(0, str(cand))
            try:
                import databridge_core  # noqa: F401

                return databridge_core
            except ImportError:
                continue
    raise ImportError(
        "找不到 databridge_core。已尝试: " + " | ".join(tried) + "。"
        "发布包请重新构建（python3 tools/build_skill_dist.py）"
    )


core = _import_core()

from databridge_core import ENGINE_VERSION  # noqa: E402
from databridge_core.exceptions import ConfigError, DataBridgeError, InputError  # noqa: E402


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_json(payload: Any) -> str:
    return sha256_bytes(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str), flush=True)


# --------------------------------------------------------------------------- #
# 结果构造
# --------------------------------------------------------------------------- #
class ResultBuilder:
    """收集一次执行的统计，最终产出一份符合统一协议的 JSON。"""

    def __init__(self, command: str, *, config: Any = None) -> None:
        self.command = command
        self.run_id = new_run_id()
        self.started = time.perf_counter()
        self.config_hash = sha256_json(config) if config is not None else None
        self.input_hash: str | None = None
        self.input_path: str | None = None
        self.total_records = 0
        self.success_records = 0
        self.quarantined_records = 0
        self.failed_records = 0
        self.artifacts: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.extra: dict[str, Any] = {}

    def set_input(self, path: str | Path) -> None:
        """记录输入文件与指纹。

        先确认文件存在再算 hash——否则对不存在的文件会抛 FileNotFoundError，
        被归为「执行异常」（退出码 5），而它其实是「输入文件错」（退出码 3）。
        """
        p = Path(path)
        if not p.exists():
            raise InputError(f"输入文件不存在: {p}", hint="检查 --input 路径是否正确")
        if not p.is_file():
            raise InputError(f"输入路径不是文件: {p}")
        self.input_path = str(p)
        self.input_hash = sha256_file(p)

    def add_artifact(self, path: str | Path, kind: str, **meta: Any) -> None:
        p = Path(path)
        if not p.exists():
            raise DataBridgeError(
                f"声明的输出文件不存在: {p}",
                hint="这是内部错误，输出写入可能失败；请检查磁盘权限",
            )
        entry = {"kind": kind, "path": str(p.resolve()), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
        entry.update(meta)
        self.artifacts.append(entry)

    def ok(self, **extra: Any) -> dict[str, Any]:
        payload = self._base("success")
        payload.update(extra)
        return payload

    def _base(self, status: str) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": status,
            "command": self.command,
            "engine_version": ENGINE_VERSION,
            "input": {"path": self.input_path, "sha256": self.input_hash},
            "config_hash": self.config_hash,
            "statistics": {
                "total_records": self.total_records,
                "success_records": self.success_records,
                "quarantined_records": self.quarantined_records,
                "failed_records": self.failed_records,
            },
            "artifacts": self.artifacts,
            "warnings": self.warnings,
            "duration_ms": int((time.perf_counter() - self.started) * 1000),
        }


def error_payload(command: str, run_id: str, err: BaseException, *, hint: str = "") -> dict[str, Any]:
    if isinstance(err, DataBridgeError):
        body = err.to_dict()
        if hint and not body.get("hint"):
            body["hint"] = hint
    else:
        body = {
            "code": "UNEXPECTED",
            "message": f"{type(err).__name__}: {err}",
            "hint": hint or "这是未预期的错误。加 --debug 查看堆栈，并把输入文件特征反馈给维护者",
        }
    return {"run_id": run_id, "command": command, "status": "failed", "engine_version": ENGINE_VERSION, "error": body}


# --------------------------------------------------------------------------- #
# 命令包装
# --------------------------------------------------------------------------- #
def run_command(command: str, func: Callable[[Any], int], args: Any) -> int:
    """执行命令并把异常统一翻译成退出码。"""
    run_id = new_run_id()
    try:
        return func(args)
    except KeyboardInterrupt:
        emit(error_payload(command, run_id, KeyboardInterrupt(), hint="用户中断，已处理的行不会写盘"))
        log("已中断")
        return EXIT_INTERRUPTED
    except DataBridgeError as exc:
        emit(error_payload(command, run_id, exc))
        log(f"[{EXIT_CODES.get(exc.exit_code, '失败')}] {exc}")
        if exc.hint:
            log(f"建议: {exc.hint}")
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001
        emit(error_payload(command, run_id, exc))
        log(f"[执行异常] {type(exc).__name__}: {exc}")
        if getattr(args, "debug", False):
            import traceback

            traceback.print_exc()
        return EXIT_EXECUTION


# --------------------------------------------------------------------------- #
# 配置加载
# --------------------------------------------------------------------------- #
def load_config(path: str | None) -> dict[str, Any]:
    """读 JSON 配置。不引入 YAML 依赖——多一个依赖就多一道安装门槛。"""
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        raise ConfigError(
            f"配置文件不存在: {p}",
            hint="检查 --config 路径；不需要配置时可以不传",
        )
    try:
        payload = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"配置文件不是合法 JSON: {exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）",
            hint="检查是否有多余逗号或注释；JSON 不支持注释",
        ) from exc
    if not isinstance(payload, dict):
        raise ConfigError("配置文件顶层必须是 JSON 对象", hint='形如 {"target_fields": [...]}')
    return payload


# --------------------------------------------------------------------------- #
# 参数
# --------------------------------------------------------------------------- #
def validate_with_schema(command: str, config: dict[str, Any]) -> None:
    """配置进入确定性引擎前先过 Schema（需求 §8 的统一执行协议）。"""
    if not config:
        return
    from databridge_core.schemas import SCHEMAS, validate_config as _validate

    schema_name = SCHEMAS.get(command)
    if schema_name:
        _validate(config, schema_name, context=f"{command} 配置")


def add_common_args(parser: Any) -> None:
    parser.add_argument("--config", help="JSON 配置文件路径（目标字段、映射、规则）")
    parser.add_argument("--run-id", help="指定 run_id（默认自动生成，便于脚本关联日志）")
    parser.add_argument("--overwrite", action="store_true", help="允许覆盖已存在的输出文件")
    parser.add_argument("--debug", action="store_true", help="出错时打印堆栈")
    parser.add_argument("--quiet", action="store_true", help="不输出诊断日志到 stderr")


def add_input_args(parser: Any) -> None:
    parser.add_argument("--input", "-i", required=True, help="输入文件（.csv/.tsv/.xlsx/.json/.jsonl）")
    parser.add_argument("--sheet", help="Excel 工作表名（默认第一个）")
    parser.add_argument("--header-row", type=int, default=1, help="表头所在行号（从 1 开始，默认 1）")
    parser.add_argument("--encoding", help="强制指定编码（默认自动探测）")
    parser.add_argument("--delimiter", help="CSV 分隔符（默认自动探测）")
    parser.add_argument("--limit", type=int, help="只处理前 N 行（试跑用）")


def add_output_args(parser: Any, *, required: bool = True, help_text: str = "输出文件") -> None:
    parser.add_argument("--output", "-o", required=required, help=help_text)


def ensure_suffix(path: Path, allowed: Sequence[str], what: str = "输出文件") -> Path:
    if path.suffix.lower() not in allowed:
        raise DataBridgeError(
            f"{what}扩展名 {path.suffix or '(无)'} 不受支持",
            hint=f"使用以下之一: {', '.join(allowed)}",
        )
    return path


__all__ = [
    "core",
    "ENGINE_VERSION",
    "DataBridgeError",
    "EXIT_OK",
    "EXIT_CONFIG",
    "EXIT_INPUT",
    "EXIT_VALIDATION",
    "EXIT_EXECUTION",
    "EXIT_INTERRUPTED",
    "EXIT_CODES",
    "ResultBuilder",
    "new_run_id",
    "sha256_file",
    "sha256_bytes",
    "sha256_json",
    "log",
    "emit",
    "error_payload",
    "run_command",
    "load_config",
    "validate_with_schema",
    "add_common_args",
    "add_input_args",
    "add_output_args",
    "ensure_suffix",
]
