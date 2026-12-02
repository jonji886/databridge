#!/usr/bin/env python3
"""发布包验收：在**干净 venv**（无本项目任何依赖）里跑全部命令。

    python3 tools/verify_dist.py
    python3 tools/verify_dist.py --venv /tmp/verify-dist

验收项：

1. 干净环境里确实没有 openpyxl / sqlalchemy / fastapi / pydantic
2. 五个命令全部可用，且输出符合统一协议
3. 发布包自带的 examples 能直接跑（用户拿到就能试）
4. CSV 场景零第三方依赖（不装 openpyxl 也能完整工作）
5. 脚本只依赖发布包内部文件（不引用仓库路径）
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "databridge"
EXAMPLES = DIST / "examples"

FORBIDDEN_MODULES = ("openpyxl", "pandas", "sqlalchemy", "fastapi", "pydantic", "psycopg")


class Checker:
    def __init__(self, python: Path, workdir: Path) -> None:
        self.python = python
        self.workdir = workdir
        self.cli = DIST / "scripts" / "databridge.py"
        self.failures: list[str] = []

    def run(self, *args: str) -> tuple[int, dict, str]:
        proc = subprocess.run(
            [str(self.python), str(self.cli), *args],
            capture_output=True,
            text=True,
            timeout=180,
        )
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            payload = {}
        return proc.returncode, payload, proc.stderr

    def expect(self, label: str, ok: bool, detail: str = "") -> None:
        print(f"  {'✓' if ok else '✗'} {label}{('  ' + detail) if detail else ''}")
        if not ok:
            self.failures.append(label)

    # ------------------------------------------------------------------ #
    def check_deps(self) -> None:
        print("\n[1] 环境隔离")
        found: list[str] = []
        for module in FORBIDDEN_MODULES:
            proc = subprocess.run(
                [str(self.python), "-c", f"import {module}"],
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0:
                found.append(module)
        self.expect(
            "干净环境无本项目依赖",
            not found,
            f"发现: {found}" if found else "openpyxl/sqlalchemy/fastapi/pydantic 均未安装",
        )

    def check_commands(self) -> None:
        print("\n[2] 五个命令")
        work = self.workdir

        code, out, err = self.run("inspect", "--input", str(EXAMPLES / "dirty_customers.csv"))
        self.expect(
            "inspect",
            code == 0 and out.get("table", {}).get("column_count") == 9,
            f"exit={code} cols={out.get('table', {}).get('column_count')}",
        )

        code, out, _ = self.run("profile", "--input", str(EXAMPLES / "dirty_customers.csv"))
        self.expect(
            "profile",
            code == 0 and out.get("profile", {}).get("total_rows") == 7,
            f"exit={code} rows={out.get('profile', {}).get('total_rows')}",
        )

        clean_out = work / "clean.csv"
        code, out, _ = self.run(
            "clean", "--input", str(EXAMPLES / "dirty_customers.csv"),
            "--output", str(clean_out), "--quiet",
        )
        self.expect(
            "clean（保守）",
            code == 0 and clean_out.exists(),
            f"exit={code} rows={out.get('statistics', {}).get('success_records')}",
        )

        norm_out = work / "norm.csv"
        bad_out = work / "bad.csv"
        code, out, _ = self.run(
            "clean", "--input", str(EXAMPLES / "dirty_customers.csv"),
            "--output", str(norm_out), "--normalize", "--quarantine", str(bad_out), "--quiet",
        )
        self.expect(
            "clean（规范化 + 隔离）",
            code == 4 and out.get("statistics", {}).get("quarantined_records", 0) >= 1 and bad_out.exists(),
            f"exit={code} quarantined={out.get('statistics', {}).get('quarantined_records')}",
        )

        code, out, _ = self.run(
            "convert", "--input", str(EXAMPLES / "customers_part2.csv"),
            "--output", str(work / "p2.jsonl"), "--quiet",
        )
        self.expect(
            "convert",
            code == 0 and out.get("statistics", {}).get("total_records") == 2,
            f"exit={code} rows={out.get('statistics', {}).get('total_records')}",
        )

        code, out, _ = self.run(
            "merge", "--inputs", str(EXAMPLES / "dirty_customers.csv"), str(EXAMPLES / "customers_part2.csv"),
            "--output", str(work / "merged.csv"), "--add-source", "--quiet",
        )
        self.expect(
            "merge",
            code == 0 and out.get("merge", {}).get("rows_out", 0) > 0,
            f"exit={code} rows={out.get('merge', {}).get('rows_out')}",
        )

        mapped = work / "mapped.csv"
        code, out, _ = self.run(
            "clean", "--input", str(EXAMPLES / "dirty_customers.csv"),
            "--output", str(mapped), "--config", str(EXAMPLES / "mapping-example.json"),
            "--quarantine", str(work / "mapped_bad.csv"), "--quiet",
        )
        self.expect(
            "clean --config（映射模式）",
            code in (0, 4) and mapped.exists(),
            f"exit={code} rows={out.get('statistics', {}).get('success_records')}",
        )
        if mapped.exists():
            head = mapped.read_text(encoding="utf-8-sig").splitlines()[0]
            self.expect("映射后列名已换成目标名", head.startswith("customer_code"), head)

    def check_self_contained(self) -> None:
        print("\n[3] 自包含")
        sources = list((DIST / "scripts").rglob("*.py"))
        leaks: list[str] = []
        for path in sources:
            text = path.read_text(encoding="utf-8")
            # 不应出现硬编码的仓库路径
            if "/edow/" in text or "WorkBuddy" in text:
                leaks.append(str(path.relative_to(DIST)))
        self.expect("脚本无硬编码绝对路径", not leaks, str(leaks))
        self.expect(
            "core 已内置",
            (DIST / "scripts" / "_vendor" / "databridge_core" / "__init__.py").exists(),
        )
        self.expect("MANIFEST 存在", (DIST / "MANIFEST.json").exists())
        manifest = json.loads((DIST / "MANIFEST.json").read_text(encoding="utf-8"))
        self.expect(
            "MANIFEST 记录了 license 状态",
            "license_included" in manifest,
            f"license_included={manifest.get('license_included')}",
        )

    def report(self) -> int:
        print()
        if self.failures:
            print(f"验收失败：{len(self.failures)} 项")
            for f in self.failures:
                print(f"  - {f}")
            return 1
        print("验收全部通过")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="发布包验收")
    parser.add_argument("--venv", help="已存在的干净 venv 路径（默认临时创建）")
    args = parser.parse_args()

    if not DIST.exists():
        print("dist/databridge 不存在，先跑 python3 tools/build_skill_dist.py", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        if args.venv:
            python = Path(args.venv) / "bin" / "python"
        else:
            venv_dir = tmp_path / "venv"
            try:
                subprocess.run(
                    ["uv", "venv", "--python", "3.11", str(venv_dir)],
                    check=True, capture_output=True, text=True, timeout=180,
                )
            except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                print(f"无法创建干净 venv: {exc}", file=sys.stderr)
                return 2
            python = venv_dir / "bin" / "python"

        checker = Checker(python, tmp_path)
        print(f"用 {python} 验收 {DIST}")
        checker.check_deps()
        checker.check_commands()
        checker.check_self_contained()
        return checker.report()


if __name__ == "__main__":
    raise SystemExit(main())
