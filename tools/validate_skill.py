#!/usr/bin/env python3
"""Agent Skill 格式校验。

同时支持两套规范：

- **Agent Skills**（Anthropic 风格）：``name`` + ``description``
- **SkillHub 平台**：``slug`` + ``version`` + ``displayName``（三者缺一即拒发）

字段来自 SkillHub 官方 ``skillhub publish --dry-run`` 的实测行为（2026-12-02 验证：
缺 slug / 缺 displayName / version 非 SemVer / slug 非 kebab-case / 无 SKILL.md
全部被拒，退出码 1）。

检查项：

1. ``SKILL.md`` 存在，frontmatter 可解析
2. 按存在哪种字段判定规范，校验对应必需项
3. ``description`` 长度 20–1024（Agent 匹配靠它，两个平台都需要）
4. SKILL.md 引用的 ``references/*`` / ``scripts/*`` 路径真实存在
5. SKILL.md 行数 ≤ 500（超过说明细节没下沉）
6. 可选：CLI 入口能被 ``--help`` 跑通

用法：
    python3 tools/validate_skill.py skills/databridge
    python3 tools/validate_skill.py dist/databridge --check-cli
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# SkillHub: kebab-case；平台报错文案一处写 3-128、一处写 2-128，这里取严的 3
KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SLUG_MIN, SLUG_MAX = 3, 128
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*)?"
    r"(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$"
)
AGENT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

SKILLHUB_REQUIRED = ("slug", "version", "displayName")
AGENT_REQUIRED = ("name", "description")
MIN_DESCRIPTION = 20
MAX_DESCRIPTION = 1024
MAX_SKILL_LINES = 500
PATH_REF_RE = re.compile(r"`((?:references|scripts|examples)/[^`\s]+)`")


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.infos: list[str] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def info(self, msg: str) -> None:
        self.infos.append(msg)

    @property
    def ok(self) -> bool:
        return not self.errors

    def dump(self) -> None:
        for msg in self.infos:
            print(f"  ·  {msg}")
        for msg in self.warnings:
            print(f"  !  {msg}")
        for msg in self.errors:
            print(f"  ✗  {msg}")


def parse_frontmatter(text: str) -> dict[str, str]:
    """解析 SKILL.md 的 YAML frontmatter。只支持 ``key: value`` 单行形式。"""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    block = text[3:end].strip("\n")
    data: dict[str, str] = {}
    for line in block.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def check_structure(skill_dir: Path, report: Report) -> str | None:
    skill_md = skill_dir / "SKILL.md"
    if not skill_dir.is_dir():
        report.error(f"目录不存在: {skill_dir}")
        return None
    if not skill_md.exists():
        report.error("缺少 SKILL.md")
        return None

    text = skill_md.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    if not fm:
        report.error("SKILL.md 没有合法的 frontmatter（应以 --- 开头并以 --- 结束）")
        return text

    # 只要出现 SkillHub 特有字段，就按 SkillHub 规范判（缺 slug 也会被正确指出）
    is_skillhub = any(k in fm for k in ("slug", "displayName"))
    if is_skillhub:
        _check_skillhub(fm, report)
        if not fm.get("name"):
            report.warn("没有 name 字段（Agent Skills 标准要求），部分客户端可能识别不到")
    else:
        _check_agent_skills(fm, skill_dir, report)
        report.warn("没有 slug 字段，SkillHub 发布会被拒绝（需要 slug / version / displayName）")

    desc = fm.get("description") or fm.get("summary") or ""
    if desc:
        if len(desc) < MIN_DESCRIPTION:
            report.error(f"description/summary 太短（{len(desc)} 字符），Agent 无法判断何时使用")
        elif len(desc) > MAX_DESCRIPTION:
            report.error(f"description 过长（{len(desc)} 字符），上限 {MAX_DESCRIPTION}")
    else:
        report.warn("没有 description 或 summary，Agent 可能匹配不到这个技能")

    lines = text.count("\n") + 1
    if lines > MAX_SKILL_LINES:
        report.error(f"SKILL.md 有 {lines} 行，超过 {MAX_SKILL_LINES} 行；细节应下沉到 references/")
    elif lines > 300:
        report.warn(f"SKILL.md 有 {lines} 行，建议控制在 200 行左右")

    ident = fm.get("slug") or fm.get("name") or "(缺失)"
    report.info(f"规范={'SkillHub' if is_skillhub else 'Agent Skills'} id={ident} version={fm.get('version', '-')} 行数={lines}")
    return text


def _check_skillhub(fm: dict[str, str], report: Report) -> None:
    for field in SKILLHUB_REQUIRED:
        if not fm.get(field):
            report.error(f"SkillHub 必需字段缺失: {field}")

    slug = fm.get("slug", "")
    if slug:
        if not KEBAB_RE.match(slug):
            report.error(f"slug {slug!r} 不是 kebab-case（只允许小写字母、数字、连字符）")
        elif not (SLUG_MIN <= len(slug) <= SLUG_MAX):
            report.error(f"slug 长度 {len(slug)} 不在 {SLUG_MIN}–{SLUG_MAX} 之间")

    version = fm.get("version", "")
    if version and not SEMVER_RE.match(version):
        report.error(f"version {version!r} 不是合法 SemVer（形如 1.0.0）")

    if not fm.get("license"):
        report.warn("建议补 license 字段（SkillHub 不阻断，但用户会看）")


def _check_agent_skills(fm: dict[str, str], skill_dir: Path, report: Report) -> None:
    for field in AGENT_REQUIRED:
        if not fm.get(field):
            report.error(f"frontmatter 缺少必需字段: {field}")
    name = fm.get("name", "")
    if name:
        if not AGENT_NAME_RE.match(name):
            report.error(f"name {name!r} 不符合 ^[a-z0-9][a-z0-9-]*$")
        if name != skill_dir.name:
            report.error(f"name {name!r} 与目录名 {skill_dir.name!r} 不一致")


def check_references(skill_dir: Path, text: str, report: Report) -> None:
    refs = sorted(set(PATH_REF_RE.findall(text)))
    if not refs:
        report.warn("SKILL.md 没有引用任何 references/ 或 scripts/ 文件")
        return
    missing = [r for r in refs if not (skill_dir / r).exists()]
    if missing:
        for path in missing:
            report.error(f"SKILL.md 引用了不存在的路径: {path}")
    else:
        report.info(f"引用路径全部存在（{len(refs)} 个）")


def check_cli(skill_dir: Path, report: Report) -> None:
    entry = skill_dir / "scripts" / "databridge.py"
    if not entry.exists():
        report.warn("没有 scripts/databridge.py，跳过 CLI 检查")
        return
    proc = subprocess.run([sys.executable, str(entry), "--help"], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        report.error(f"CLI --help 退出码 {proc.returncode}: {proc.stderr.strip()[:200]}")
        return
    for cmd in ("inspect", "profile", "clean", "convert", "merge"):
        if cmd not in proc.stdout:
            report.warn(f"--help 输出里没有子命令 {cmd}")
    report.info("CLI --help 正常")


def check_core_isolated(skill_dir: Path, report: Report) -> None:
    """确认 core 是通过 _vendor 提供的，用户不需要另外装。"""
    vendor = skill_dir / "scripts" / "_vendor" / "databridge_core"
    is_dist = (skill_dir / "MANIFEST.json").exists()
    if not vendor.exists():
        if is_dist:
            report.error("这是发布包（有 MANIFEST.json）但缺少 scripts/_vendor/databridge_core，用户装不了")
        else:
            report.info("源目录：core 不在本地，构建发布包时会自动打入 scripts/_vendor")
        return
    if not (vendor / "__init__.py").exists():
        report.error("_vendor/databridge_core 缺少 __init__.py")
        return
    report.info("core 已随包内置（scripts/_vendor）")


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 Agent Skill 目录格式")
    parser.add_argument("skill_dir", help="技能目录（含 SKILL.md）")
    parser.add_argument("--check-cli", action="store_true", help="额外检查 CLI 入口能否运行")
    args = parser.parse_args()

    skill_dir = Path(args.skill_dir).resolve()
    report = Report()

    text = check_structure(skill_dir, report)
    if text:
        check_references(skill_dir, text, report)
    check_core_isolated(skill_dir, report)
    if args.check_cli:
        check_cli(skill_dir, report)

    print(f"校验 {skill_dir}")
    report.dump()
    if report.ok:
        print(f"\n通过（{len(report.warnings)} 个警告）")
        return 0
    print(f"\n失败：{len(report.errors)} 个错误")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
