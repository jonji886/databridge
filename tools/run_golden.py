#!/usr/bin/env python3
"""跑 Golden Dataset 评测。

    python3 tools/run_golden.py
    python3 tools/run_golden.py --only g05 g09
    python3 tools/run_golden.py --json /tmp/golden.json

**不要把这个脚本的通过率当成质量指标**——预期值来自规则推演，未经人工复核
（见 ``tests/fixtures/golden/README.md``）。它的用途是：改动之后，看哪些用例的
实际结果与之前的预期发生了偏移，从而发现回归。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "skills" / "databridge" / "scripts" / "databridge.py"
FIXTURES = ROOT / "tests" / "fixtures" / "golden"


def _expand(arg: str, tmp: Path) -> str:
    return arg.replace("{tmp}", str(tmp)).replace("{fixtures}", str(FIXTURES / "data"))


def _check(case: dict, payload: dict, code: int, stderr: str, tmp: Path) -> list[str]:
    """按 expected 逐项核对，返回不符项。"""
    exp = case["expected"]
    problems: list[str] = []

    if "exit_code" in exp and code != exp["exit_code"]:
        problems.append(f"exit_code 期望 {exp['exit_code']}，实际 {code}")

    # 告警是行为的一部分：静默丢弃数据这类问题当初就是「零告警」才没被发现
    if "warnings_contains" in exp:
        joined = " ".join(str(w) for w in payload.get("warnings") or [])
        if exp["warnings_contains"] not in joined:
            problems.append(f"告警应包含 {exp['warnings_contains']!r}，实际告警 {joined[:80]!r}")

    cmd = case["command"][0]
    if cmd == "inspect":
        table = payload.get("table") or {}
        if "headers" in exp and table.get("headers") != exp["headers"]:
            problems.append(f"headers 期望 {exp['headers']}，实际 {table.get('headers')}")
        if "rows_sampled" in exp and table.get("rows_sampled") != exp["rows_sampled"]:
            problems.append(f"rows_sampled 期望 {exp['rows_sampled']}，实际 {table.get('rows_sampled')}")
        if "encoding_in" in exp and payload.get("source", {}).get("encoding") not in exp["encoding_in"]:
            problems.append(f"encoding 期望 {exp['encoding_in']}，实际 {payload.get('source', {}).get('encoding')}")

    elif cmd == "profile":
        prof = payload.get("profile") or {}
        if "total_rows" in exp and prof.get("total_rows") != exp["total_rows"]:
            problems.append(f"total_rows 期望 {exp['total_rows']}，实际 {prof.get('total_rows')}")
        cols = {c["name"]: c for c in prof.get("columns") or []}
        for key, want in exp.items():
            if key.endswith("_null_count"):
                name = key[: -len("_null_count")]
                got = (cols.get(name) or {}).get("null_count")
                if got != want:
                    problems.append(f"{name}.null_count 期望 {want}，实际 {got}")

    elif cmd == "clean":
        stats = payload.get("statistics") or {}
        report = payload.get("report") or {}
        if "total" in exp and stats.get("total_records") != exp["total"]:
            problems.append(f"total 期望 {exp['total']}，实际 {stats.get('total_records')}")
        if "written" in exp and stats.get("success_records") != exp["written"]:
            problems.append(f"written 期望 {exp['written']}，实际 {stats.get('success_records')}")
        if "quarantined" in exp and stats.get("quarantined_records") != exp["quarantined"]:
            problems.append(f"quarantined 期望 {exp['quarantined']}，实际 {stats.get('quarantined_records')}")
        if "dropped_duplicate" in exp and report.get("dropped_duplicate_rows") != exp["dropped_duplicate"]:
            problems.append(f"dropped_duplicate 期望 {exp['dropped_duplicate']}，实际 {report.get('dropped_duplicate_rows')}")
        if "dedupe_value_conflicts" in exp:
            got = (report.get("dedupe_value_conflicts") or {}).get("rows")
            if got != exp["dedupe_value_conflicts"]:
                problems.append(f"去重值冲突应有 {exp['dedupe_value_conflicts']} 行，实际 {got}")
        if "quarantine_reason_contains" in exp:
            samples = report.get("quarantine_samples") or []
            joined = " ".join(str(s.get("errors")) for s in samples)
            if exp["quarantine_reason_contains"] not in joined:
                problems.append(f"隔离原因应包含 {exp['quarantine_reason_contains']!r}，实际 {joined[:80]!r}")

    elif cmd in ("validate", "reconcile"):
        report = payload.get("report") or payload.get("reconciliation") or {}
        summary = report.get("summary") or {}
        if "failed" in exp:
            got = summary.get("failed") if cmd == "validate" else summary.get("failed")
            if got != exp["failed"]:
                problems.append(f"failed 期望 {exp['failed']}，实际 {got}")
        if "failing_row" in exp:
            rows = {f["row"] for f in report.get("failures") or []} or {
                (d.get("target_ref") or {}).get("natural_key") for d in report.get("differences") or []
            }
            if exp["failing_row"] not in rows:
                problems.append(f"应报第 {exp['failing_row']} 行，实际报 {sorted(x for x in rows if x)}")
        if "rule_failures" in exp:
            # 同一行可能触发多条规则，failed 只数行数，这里数规则次数
            got = dict(summary.get("failures_by_rule") or {})
            if got != exp["rule_failures"]:
                problems.append(f"分规则失败数期望 {exp['rule_failures']}，实际 {got}")

    elif cmd == "map":
        mapping = payload.get("mapping") or {}
        if "conflict_target" in exp:
            got = [c["target_field"] for c in mapping.get("conflicts") or []]
            if got != exp["conflict_target"]:
                problems.append(f"冲突目标期望 {exp['conflict_target']}，实际 {got}")
        if "needs_confirmation_min" in exp:
            got = len(mapping.get("needs_confirmation") or [])
            if got < exp["needs_confirmation_min"]:
                problems.append(f"需确认条目应 ≥{exp['needs_confirmation_min']}，实际 {got}")

    return problems


def run_case(case: dict, tmp: Path) -> dict:
    data_dir = FIXTURES / "data"
    args = [_expand(a, tmp) for a in case["command"][1:]]
    # 除 reconcile / merge / run 外，其余命令都通过 --input 接收数据文件
    needs_input = case["command"][0] not in ("reconcile", "merge", "run")
    if needs_input and "--input" not in args and "-i" not in args:
        args = ["--input", str(data_dir / case["input"].split("/")[-1])] + args

    proc = subprocess.run(
        [sys.executable, str(CLI), case["command"][0], *args, "--quiet"],
        capture_output=True,
        text=True,
        timeout=180,
    )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        payload = {}

    problems = _check(case, payload, proc.returncode, proc.stderr, tmp)
    return {
        "id": case["id"],
        "category": case["category"],
        "status": case["status"],
        "ok": not problems,
        "problems": problems,
        "exit_code": proc.returncode,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="跑 Golden Dataset 评测")
    parser.add_argument("--only", nargs="*", help="只跑指定用例 id")
    parser.add_argument("--json", dest="json_out", help="把结果写成 JSON")
    args = parser.parse_args()

    cases_file = FIXTURES / "cases.json"
    if not cases_file.exists():
        print("用例不存在，先跑 python3 tools/build_golden.py", file=sys.stderr)
        return 2

    meta = json.loads(cases_file.read_text(encoding="utf-8"))
    cases = meta["cases"]
    if args.only:
        wanted = set(args.only)
        cases = [c for c in cases if c["id"] in wanted]

    results = []
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        for case in cases:
            # 每个用例一个独立子目录：否则 clean 的 --output 会撞上上一个用例的产物
            case_tmp = root / case["id"]
            case_tmp.mkdir(parents=True, exist_ok=True)
            results.append(run_case(case, case_tmp))

    passed = sum(1 for r in results if r["ok"])
    drafts = sum(1 for r in results if r["status"] == "draft")

    print(f"{'ID':5} {'类别':22} {'结果':6} {'复核':8} 说明")
    for r in results:
        mark = "✓" if r["ok"] else "✗"
        review = "draft" if r["status"] == "draft" else "confirmed"
        note = "" if r["ok"] else "；".join(r["problems"])[:70]
        print(f"{r['id']:5} {r['category']:22} {mark:6} {review:8} {note}")

    print(f"\n{passed}/{len(results)} 与预期一致")
    if drafts == len(results):
        print("⚠ 全部用例仍是 draft（预期值由规则推演得出，未经人工复核）")
        print("  这个数字只能当回归基线，不能当质量结论对外汇报。")

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps({"summary": {"passed": passed, "total": len(results), "drafts": drafts}, "results": results},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"结果已写入 {args.json_out}")

    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
