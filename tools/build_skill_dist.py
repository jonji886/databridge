#!/usr/bin/env python3
"""构建 DataBridge Skill 的独立发布包。

产物：``dist/databridge/``，用户下载后**不需要** Workbench 仓库、不需要 pip 安装
core、不需要数据库，直接多带一个 ``openpyxl`` 就能读 Excel。

    python3 tools/build_skill_dist.py                # 构建 + 校验 + 冒烟测试
    python3 tools/build_skill_dist.py --skip-smoke   # 只构建与校验
    python3 tools/build_skill_dist.py --keep         # 保留已有 dist 目录（增量覆盖）

构建脚本负责的事：

1. 复制 SKILL.md / references / examples / scripts（排除 __pycache__ 与 tests）
2. 把 ``packages/databridge_core/src/databridge_core`` 打进 ``scripts/_vendor/``
3. 生成 ``requirements.txt`` 与 ``MANIFEST.json``（含每个文件的 sha256）
4. 校验技能格式（调用 ``tools/validate_skill.py``）
5. 冒烟测试：在**干净 venv**（无 site-packages 污染）里跑 ``--help`` 与一次真实清洗
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_SRC = ROOT / "skills" / "databridge"
CORE_SRC = ROOT / "packages" / "databridge_core" / "src" / "databridge_core"
DIST = ROOT / "dist" / "databridge"

IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", "tests", "*.egg-info")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_version() -> str:
    init = CORE_SRC / "__init__.py"
    for line in init.read_text(encoding="utf-8").splitlines():
        if line.startswith("__version__"):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return "0.0.0"


def prepare(dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)


def copy_skill(dst: Path) -> None:
    shutil.copy2(SKILL_SRC / "SKILL.md", dst / "SKILL.md")
    if (SKILL_SRC / "references").exists():
        shutil.copytree(SKILL_SRC / "references", dst / "references", ignore=IGNORE)
    if (SKILL_SRC / "examples").exists():
        shutil.copytree(SKILL_SRC / "examples", dst / "examples", ignore=IGNORE)
    # scripts 复制但排除 tests（用户不需要跑我们的测试）
    shutil.copytree(SKILL_SRC / "scripts", dst / "scripts", ignore=IGNORE)


def copy_core(dst: Path, version: str) -> None:
    vendor = dst / "scripts" / "_vendor"
    vendor.mkdir(parents=True, exist_ok=True)
    shutil.copytree(CORE_SRC, vendor / "databridge_core", ignore=IGNORE)
    (vendor / "README.md").write_text(
        f"# vendored databridge_core {version}\n\n"
        "本目录是 databridge-core 的打包副本，由 tools/build_skill_dist.py 生成。\n"
        "不要手工修改——改源仓库的 packages/databridge_core 后重新构建。\n",
        encoding="utf-8",
    )


def copy_repo_examples(dst: Path) -> None:
    """把仓库根的 examples 也带一份，用户照着跑就有数据。"""
    repo_examples = ROOT / "examples"
    if not repo_examples.exists():
        return
    target = dst / "examples"
    target.mkdir(parents=True, exist_ok=True)
    for item in repo_examples.iterdir():
        if item.name.startswith("_") or item.suffix == ".xlsx":
            continue
        if item.is_file():
            shutil.copy2(item, target / item.name)


def copy_schemas(dst: Path) -> int:
    """把 core 包内的 schema 文件复制一份到发布包根，方便用户和编辑器直接引用。"""
    src = CORE_SRC / "schemas" / "definitions"
    if not src.exists():
        return 0
    target = dst / "schemas"
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    for item in sorted(src.glob("*.json")):
        shutil.copy2(item, target / item.name)
        count += 1
    return count


def copy_schemas(dst: Path) -> int:
    """把 core 包内的 schema 文件复制一份到发布包根，方便用户和编辑器直接引用。"""
    src = CORE_SRC / "schemas" / "definitions"
    if not src.exists():
        return 0
    target = dst / "schemas"
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    for item in sorted(src.glob("*.json")):
        shutil.copy2(item, target / item.name)
        count += 1
    return count


def write_requirements(dst: Path) -> None:
    (dst / "requirements.txt").write_text(
        "# CSV / JSON 场景零依赖（纯标准库）\n"
        "# 只有处理 Excel 才需要下面这个\n"
        "openpyxl>=3.1.5\n"
        "\n"
        "# 可选：编码探测更准（不装也能跑，会自动降级为内置探测）\n"
        "# charset-normalizer>=3.4.0\n",
        encoding="utf-8",
    )


def write_license(dst: Path) -> bool:
    """把仓库根的 LICENSE 拷进发布包。

    注意：SkillHub 服务端拒绝**无扩展名**的文件（实测 `LICENSE` → 400
    「不允许的文件类型」），所以统一落地为 ``LICENSE.md``。Apache-2.0 只要求
    随分发附带许可证文本，不强制文件名。
    """
    for name in ("LICENSE", "LICENSE.txt", "LICENSE.md"):
        src = ROOT / name
        if src.exists():
            shutil.copy2(src, dst / "LICENSE.md")
            return True
    return False


def write_readme(dst: Path, version: str) -> None:
    (dst / "README.md").write_text(
        f"""# DataBridge {version}

AI 数据清洗、转换与迁移准备。纯命令行，不依赖大模型与数据库。

## 安装

```bash
pip install -r requirements.txt   # 只处理 CSV/JSON 时可以跳过
```

## 使用

```bash
# 看结构
python3 scripts/databridge.py inspect --input 你的文件.xlsx

# 清洗（保守：只去空行和 trim）
python3 scripts/databridge.py clean --input 脏数据.csv --output 干净.csv

# 清洗（规范化 + 异常隔离）
python3 scripts/databridge.py clean --input 脏数据.xlsx --output 干净.csv \\
    --normalize --quarantine 坏行.csv

# 格式转换
python3 scripts/databridge.py convert --input data.csv --output data.jsonl

# 合并多个文件
python3 scripts/databridge.py merge --inputs a.csv b.csv --output merged.csv
```

完整说明见 `SKILL.md`，算子清单见 `references/rules.md`。
示例数据在 `examples/`，可以先跑 `examples/README.md` 里的命令验证安装。

## 退出码

0 成功 · 2 参数/配置错 · 3 输入文件错 · 4 有隔离行 · 5 执行异常 · 6 中断

## 许可证

Apache License 2.0，全文见 `LICENSE.md`。
""",
        encoding="utf-8",
    )


def write_manifest(dst: Path, version: str, has_license: bool) -> int:
    entries = []
    for path in sorted(dst.rglob("*")):
        if not path.is_file() or path.name == "MANIFEST.json":
            continue
        entries.append(
            {
                "path": str(path.relative_to(dst)),
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    manifest = {
        "name": "databridge",
        "version": version,
        "generated_by": "tools/build_skill_dist.py",
        "license_included": has_license,
        "file_count": len(entries),
        "total_bytes": sum(e["bytes"] for e in entries),
        "files": entries,
    }
    (dst / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(entries)


def run_validate(dst: Path) -> bool:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "validate_skill.py"), str(dst), "--check-cli"],
        capture_output=True,
        text=True,
    )
    print(proc.stdout.rstrip())
    if proc.returncode != 0:
        print(proc.stderr.rstrip(), file=sys.stderr)
    return proc.returncode == 0


def run_smoke(dst: Path) -> tuple[bool, str]:
    """在干净 venv 里跑一次真实清洗，证明发布包自包含。"""
    with tempfile.TemporaryDirectory() as tmp:
        venv_dir = Path(tmp) / "venv"
        try:
            subprocess.run(
                ["uv", "venv", "--python", "3.11", str(venv_dir)],
                check=True,
                capture_output=True,
                text=True,
                timeout=180,
            )
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            return False, f"无法创建干净 venv（{type(exc).__name__}），跳过冒烟测试"

        python = venv_dir / "bin" / "python"
        cli = dst / "scripts" / "databridge.py"
        sample = dst / "examples" / "dirty_customers.csv"
        if not sample.exists():
            return False, "发布包里缺少 examples/dirty_customers.csv"

        help_proc = subprocess.run([str(python), str(cli), "--help"], capture_output=True, text=True)
        if help_proc.returncode != 0:
            detail = (help_proc.stderr or help_proc.stdout).strip()
            tail = "\n".join(detail.splitlines()[-6:])
            return False, f"--help 失败（退出码 {help_proc.returncode}）：\n{tail}"

        out = Path(tmp) / "clean.csv"
        clean_proc = subprocess.run(
            [str(python), str(cli), "clean", "--input", str(sample), "--output", str(out), "--quiet"],
            capture_output=True,
            text=True,
        )
        # 这份样本没有全空行以外的错误，保守模式应成功
        if clean_proc.returncode != 0:
            return False, f"清洗失败（{clean_proc.returncode}）：{clean_proc.stderr.strip()[:300]}"
        if not out.exists():
            return False, "清洗没有产出文件"
        lines = out.read_text(encoding="utf-8-sig").strip().splitlines()
        return True, f"干净环境跑通：{len(lines) - 1} 行输出"


def write_zip(dst: Path, version: str) -> Path:
    """打成 zip，顶层目录为 databridge/，解压即得技能目录。"""
    import zipfile

    zip_path = dst.parent / f"databridge-{version}.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(dst.rglob("*")):
            if not path.is_file():
                continue
            # 顶层保留 databridge/ 这一层，解压后结构与技能目录一致
            arcname = Path("databridge") / path.relative_to(dst)
            zf.write(path, arcname.as_posix())
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 DataBridge Skill 发布包")
    parser.add_argument("--skip-smoke", action="store_true", help="跳过干净环境冒烟测试")
    parser.add_argument("--no-zip", action="store_true", help="不生成 zip")
    args = parser.parse_args()

    version = read_version()
    print(f"构建 databridge {version} → {DIST}")

    prepare(DIST)
    copy_skill(DIST)
    copy_core(DIST, version)
    copy_repo_examples(DIST)
    schema_count = copy_schemas(DIST)
    write_requirements(DIST)
    has_license = write_license(DIST)
    write_readme(DIST, version)
    count = write_manifest(DIST, version, has_license)

    print(f"  {count} 个文件（含 {schema_count} 个 schema），{sum(f.stat().st_size for f in DIST.rglob('*') if f.is_file()) // 1024} KB")
    if not has_license:
        print("  ! 仓库没有 LICENSE 文件。发布到 SkillHub 前必须补上——发布包目前标记 license_included=false")

    print("\n格式校验：")
    format_ok = run_validate(DIST)

    smoke_ok, smoke_msg = (True, "已跳过")
    if not args.skip_smoke:
        print("\n冒烟测试：")
        smoke_ok, smoke_msg = run_smoke(DIST)
        print(f"  {'✓' if smoke_ok else '✗'} {smoke_msg}")

    zip_path = None
    if not args.no_zip:
        zip_path = write_zip(DIST, version)
        print(f"\n已打包：{zip_path.relative_to(ROOT)}（{zip_path.stat().st_size // 1024} KB）")

    print()
    if format_ok and smoke_ok:
        print("构建成功。发布目录：dist/databridge")
        return 0
    print("构建完成但检查未全部通过，详见上方输出")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
