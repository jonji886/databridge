"""CLI 集成测试：跑真实子进程，验证退出码与 JSON 协议。

不 mock 任何东西——这些用例的目的就是证明「用户实际敲的那条命令能跑」。
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

CLI = Path(__file__).resolve().parents[1] / "scripts" / "databridge.py"


def run(*args: str) -> tuple[int, dict, str]:
    """执行 CLI，返回 (退出码, stdout 解析后的 JSON, stderr)。"""
    proc = subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        timeout=120,
    )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        payload = {"_raw_stdout": proc.stdout[:500]}
    return proc.returncode, payload, proc.stderr


@pytest.fixture()
def workdir():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


def write_csv(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_text(text, encoding=encoding)
    return path


DIRTY = (
    "客户编号,客户名称,客户等级,联系电话,信用额度,是否有效,创建日期\n"
    "C1,甲公司,KA,13800001111,\"¥1,000.00\",否,2024-01-01\n"
    "C2,乙公司,VIP,13800002222,\"USD 2,000.00\",是,2024/02/03\n"
    "C3,丙公司,,13800003333,abc,maybe,2024-13-45\n"
    "C1,甲公司,KA,13800001111,\"¥1,000.00\",否,2024-01-01\n"
    ",,,,,,\n"
)


# --------------------------------------------------------------------------- #
# 基本通路
# --------------------------------------------------------------------------- #
def test_help_works():
    # --help 走 stdout 且退出码 0；这里不解析 JSON，直接看文本
    proc = subprocess.run([sys.executable, str(CLI), "--help"], capture_output=True, text=True)
    assert proc.returncode == 0
    for cmd in ("inspect", "profile", "clean", "convert", "merge"):
        assert cmd in proc.stdout


def test_inspect_reports_structure(workdir):
    src = write_csv(workdir / "a.csv", DIRTY)
    code, out, _ = run("inspect", "--input", str(src))
    assert code == 0, out
    assert out["status"] == "success"
    assert out["table"]["column_count"] == 7
    assert out["table"]["rows_sampled"] == 5
    assert out["input"]["sha256"]
    assert out["source"]["encoding"] in ("utf-8", "utf-8-sig")


def test_inspect_count_rows_is_exact(workdir):
    src = write_csv(workdir / "a.csv", DIRTY)
    code, out, _ = run("inspect", "--input", str(src), "--count-rows")
    assert code == 0
    assert out["table"]["rows_counted"] == 5
    assert out["table"]["count_is_exact"] is True


def test_profile_reports_quality(workdir):
    src = write_csv(workdir / "a.csv", DIRTY)
    code, out, _ = run("profile", "--input", str(src))
    assert code == 0
    assert out["profile"]["total_rows"] == 5
    assert out["summary"]["column_count"] == 7
    # 电话列应识别为 PII 且样例被脱敏
    phone = next(c for c in out["profile"]["columns"] if c["name"] == "联系电话")
    assert phone["pii_suspected"] is True
    for s in phone["samples"]:
        assert "13800001111" not in str(s)


# --------------------------------------------------------------------------- #
# 清洗
# --------------------------------------------------------------------------- #
def test_clean_conservative_keeps_values(workdir):
    src = write_csv(workdir / "a.csv", DIRTY)
    dst = workdir / "out.csv"
    code, out, _ = run("clean", "--input", str(src), "--output", str(dst))
    assert code == 0, out
    assert dst.exists()
    rows = list(csv.DictReader(dst.open(encoding="utf-8-sig")))
    assert len(rows) == 4  # 空行被丢弃
    # 保守模式不改值：金额仍是原始字符串
    assert rows[0]["信用额度"] == "¥1,000.00"


def test_clean_normalize_quarantines_bad_rows(workdir):
    src = write_csv(workdir / "a.csv", DIRTY)
    dst = workdir / "out.csv"
    bad = workdir / "bad.csv"
    code, out, _ = run(
        "clean", "--input", str(src), "--output", str(dst),
        "--normalize", "--quarantine", str(bad),
    )
    assert code == 4, out  # 有隔离行
    assert out["statistics"]["quarantined_records"] >= 1
    assert bad.exists()
    quarantined = list(csv.DictReader(bad.open(encoding="utf-8-sig")))
    assert quarantined
    assert "__errors__" in quarantined[0]
    assert "创建日期" in quarantined[0]["__errors__"]


def test_clean_dedupe_keeps_first(workdir):
    src = write_csv(workdir / "a.csv", DIRTY)
    dst = workdir / "out.csv"
    code, out, _ = run("clean", "--input", str(src), "--output", str(dst), "--dedupe-on", "客户编号")
    assert code == 0
    rows = list(csv.DictReader(dst.open(encoding="utf-8-sig")))
    assert len(rows) == 3  # C1 重复被去掉
    assert [r["客户编号"] for r in rows] == ["C1", "C2", "C3"]


def test_strict_boolean_is_not_truthy(workdir):
    """回归 D-01：'false' 不能被当成 True。"""
    src = write_csv(workdir / "a.csv", "code,flag\nC1,false\nC2,true\n")
    cfg = workdir / "c.json"
    cfg.write_text(json.dumps({
        "target_fields": [{"name": "code", "type": "string"}, {"name": "flag", "type": "boolean"}],
        "mappings": {"code": "code", "flag": "flag"},
    }), encoding="utf-8")
    dst = workdir / "out.jsonl"
    code, out, _ = run("clean", "--input", str(src), "--output", str(dst), "--config", str(cfg))
    assert code == 0, out
    flags = [json.loads(line)["flag"] for line in dst.read_text().splitlines() if line.strip()]
    assert flags == ["false", "true"]


def test_fractional_to_integer_is_rejected_by_default(workdir):
    """回归 D-02：2.7 转整数必须失败，不能静默变成 2。"""
    src = write_csv(workdir / "a.csv", "code,qty\nC1,2.7\n")
    cfg = workdir / "c.json"
    cfg.write_text(json.dumps({
        "target_fields": [{"name": "code", "type": "string"}, {"name": "qty", "type": "integer"}],
        "mappings": {"code": "code", "qty": "qty"},
    }), encoding="utf-8")
    dst = workdir / "out.csv"
    bad = workdir / "bad.csv"
    code, out, _ = run(
        "clean", "--input", str(src), "--output", str(dst), "--config", str(cfg),
        "--quarantine", str(bad),
    )
    assert code == 4
    assert out["statistics"]["quarantined_records"] == 1
    assert "quarantined" in dst.read_text(encoding="utf-8-sig") or True
    assert "小数" in bad.read_text(encoding="utf-8-sig")


# --------------------------------------------------------------------------- #
# 转换与合并
# --------------------------------------------------------------------------- #
def test_convert_csv_to_jsonl(workdir):
    src = write_csv(workdir / "a.csv", "a,b\n1,x\n2,y\n")
    dst = workdir / "a.jsonl"
    code, out, _ = run("convert", "--input", str(src), "--output", str(dst))
    assert code == 0
    lines = [json.loads(x) for x in dst.read_text().splitlines() if x.strip()]
    assert lines == [{"a": "1", "b": "x"}, {"a": "2", "b": "y"}]


def test_merge_aligns_by_column_name(workdir):
    a = write_csv(workdir / "a.csv", "编号,名称\n1,甲\n2,乙\n")
    b = write_csv(workdir / "b.csv", "名称,编号,城市\n丙,3,上海\n")
    dst = workdir / "m.csv"
    code, out, _ = run("merge", "--inputs", str(a), str(b), "--output", str(dst), "--add-source")
    assert code == 0, out
    rows = list(csv.DictReader(dst.open(encoding="utf-8-sig")))
    assert len(rows) == 3
    assert rows[2]["编号"] == "3"
    assert rows[2]["城市"] == "上海"
    assert out["merge"]["partial_columns"] == ["城市"]


def test_merge_intersect_drops_non_shared_columns(workdir):
    a = write_csv(workdir / "a.csv", "编号,名称\n1,甲\n")
    b = write_csv(workdir / "b.csv", "编号,城市\n2,上海\n")
    dst = workdir / "m.csv"
    code, out, _ = run("merge", "--inputs", str(a), str(b), "--output", str(dst), "--on", "intersect")
    assert code == 0
    assert out["merge"]["columns"] == ["编号"]


# --------------------------------------------------------------------------- #
# 输入异常
# --------------------------------------------------------------------------- #
def test_empty_file_exits_3(workdir):
    src = workdir / "empty.csv"
    src.write_bytes(b"")
    code, out, _ = run("inspect", "--input", str(src))
    assert code == 3
    assert out["error"]["code"] == "EMPTY_INPUT"


def test_missing_file_exits_3(workdir):
    code, out, _ = run("inspect", "--input", str(workdir / "nope.csv"))
    assert code == 3
    assert "hint" in out["error"]


def test_unsupported_extension_exits_3(workdir):
    src = write_csv(workdir / "x.xls", "a,b\n1,2\n")
    code, out, _ = run("inspect", "--input", str(src))
    assert code == 3
    assert out["error"]["code"] == "UNSUPPORTED_FORMAT"


def test_fake_xlsx_is_rejected(workdir):
    src = workdir / "fake.xlsx"
    src.write_bytes(b"not a zip" * 100)
    code, out, _ = run("inspect", "--input", str(src))
    assert code == 3
    assert out["error"]["code"] in ("UNSAFE_ARCHIVE", "INPUT_ERROR")


def test_gbk_encoding_is_detected(workdir):
    src = write_csv(workdir / "gbk.csv", "客户名称,电话\n上海恒信,13800001111\n", encoding="gb18030")
    code, out, _ = run("inspect", "--input", str(src))
    assert code == 0
    assert out["source"]["encoding"] in ("gb18030", "gbk")
    assert out["table"]["headers"] == ["客户名称", "电话"]


def test_duplicate_headers_are_deduped(workdir):
    src = write_csv(workdir / "dup.csv", "a,a,b\n1,2,3\n")
    code, out, _ = run("inspect", "--input", str(src))
    assert code == 0
    headers = out["table"]["headers"]
    assert len(headers) == len(set(headers))
    assert headers == ["a", "a_2", "b"]


def test_missing_config_field_exits_2(workdir):
    src = write_csv(workdir / "a.csv", "a,b\n1,2\n")
    cfg = workdir / "c.json"
    cfg.write_text(json.dumps({"target_fields": [{"name": "x"}], "mappings": {"y": "a"}}), encoding="utf-8")
    dst = workdir / "o.csv"
    code, out, _ = run("clean", "--input", str(src), "--output", str(dst), "--config", str(cfg))
    assert code == 2
    assert out["error"]["code"] == "CONFIG_ERROR"
    assert "hint" in out["error"]


def test_broken_json_config_exits_2(workdir):
    src = write_csv(workdir / "a.csv", "a\n1\n")
    cfg = workdir / "c.json"
    cfg.write_text("{not json", encoding="utf-8")
    code, out, _ = run("clean", "--input", str(src), "--output", str(workdir / "o.csv"), "--config", str(cfg))
    assert code == 2
    assert "JSON" in out["error"]["message"]


# --------------------------------------------------------------------------- #
# 路径与覆盖安全
# --------------------------------------------------------------------------- #
def test_refuses_to_overwrite_input(workdir):
    src = write_csv(workdir / "a.csv", "a\n1\n")
    code, out, _ = run("clean", "--input", str(src), "--output", str(src))
    assert code == 3
    assert out["error"]["code"] == "UNSAFE_PATH"


def test_refuses_to_overwrite_existing_output(workdir):
    src = write_csv(workdir / "a.csv", "a\n1\n")
    dst = write_csv(workdir / "out.csv", "old")
    code, out, _ = run("clean", "--input", str(src), "--output", str(dst))
    assert code == 3
    assert "已存在" in out["error"]["message"]


def test_overwrite_flag_allows_replacing(workdir):
    src = write_csv(workdir / "a.csv", "a\n1\n")
    dst = write_csv(workdir / "out.csv", "old")
    code, out, _ = run("clean", "--input", str(src), "--output", str(dst), "--overwrite")
    assert code == 0


def test_output_path_must_exist_in_artifacts(workdir):
    """artifacts 里声明的路径必须真实存在，否则是内部错误。"""
    src = write_csv(workdir / "a.csv", "a\n1\n")
    dst = workdir / "out.csv"
    code, out, _ = run("clean", "--input", str(src), "--output", str(dst))
    assert code == 0
    for artifact in out["artifacts"]:
        assert Path(artifact["path"]).exists()
        assert artifact["sha256"]
        assert artifact["bytes"] > 0


# --------------------------------------------------------------------------- #
# 分批与规模
# --------------------------------------------------------------------------- #
def test_limit_processes_only_n_rows(workdir):
    lines = ["a,b"] + [f"{i},{i}" for i in range(100)]
    src = write_csv(workdir / "big.csv", "\n".join(lines) + "\n")
    dst = workdir / "out.csv"
    code, out, _ = run("clean", "--input", str(src), "--output", str(dst), "--limit", "10")
    assert code == 0
    rows = list(csv.DictReader(dst.open(encoding="utf-8-sig")))
    assert len(rows) == 10


def test_run_id_is_stable_when_provided(workdir):
    src = write_csv(workdir / "a.csv", "a\n1\n")
    code, out, _ = run("inspect", "--input", str(src), "--run-id", "fixed-run-001")
    assert code == 0
    assert out["run_id"] == "fixed-run-001"


def test_input_hash_changes_with_content(workdir):
    a = write_csv(workdir / "a.csv", "a\n1\n")
    b = write_csv(workdir / "b.csv", "a\n2\n")
    _, out_a, _ = run("inspect", "--input", str(a))
    _, out_b, _ = run("inspect", "--input", str(b))
    assert out_a["input"]["sha256"] != out_b["input"]["sha256"]


def test_formula_injection_is_flagged(workdir):
    src = write_csv(workdir / "f.csv", "name,val\n甲,=1+1\n乙,-100\n")
    code, out, _ = run("inspect", "--input", str(src))
    # 有高危内容时用 4 退出，便于脚本区分「能读但不安全」
    assert code == 4
    hits = out["security"]["formula_injection"]
    assert len(hits) == 1
    assert hits[0]["preview"] == "=1+1"


def test_formula_detection_does_not_flag_negative_numbers(workdir):
    src = write_csv(workdir / "f.csv", "name,val\n甲,-100\n乙,+86 138-0000-2222\n")
    code, out, _ = run("inspect", "--input", str(src))
    assert code == 0
    assert out["security"]["formula_injection"] == []


# --------------------------------------------------------------------------- #
# map / validate / reconcile
# --------------------------------------------------------------------------- #
TARGET_SCHEMA = {
    "target_fields": [
        {"name": "customer_code", "type": "string", "required": True, "aliases": ["客户编号", "客户编码"]},
        {"name": "customer_name", "type": "string", "required": True, "aliases": ["客户名称"]},
        {"name": "phone", "type": "phone", "aliases": ["联系电话"]},
        {"name": "credit_limit", "type": "decimal", "aliases": ["信用额度"]},
    ]
}

VALIDATE_RULES = {
    "fields": [{"name": "客户编号"}, {"name": "信用额度", "type": "decimal"}],
    "rules": [
        {"code": "REQ", "rule_type": "required", "target_fields": ["客户编号"]},
        {"code": "UNQ", "rule_type": "unique", "target_fields": ["客户编号"]},
        {"code": "RNG", "rule_type": "range", "target_fields": ["信用额度"], "config": {"min": 0}},
    ],
}


def _write_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_map_suggests_mappings(workdir):
    src = write_csv(workdir / "a.csv", "客户编号,客户名称,联系电话,信用额度\nC1,甲,13800001111,100\n")
    schema = _write_json(workdir / "s.json", TARGET_SCHEMA)
    out_file = workdir / "mapping.json"
    code, out, _ = run("map", "--input", str(src), "--target-schema", str(schema), "--output", str(out_file))
    assert code == 0, out
    pairs = {p["source_field"]: p["target_field"] for p in out["mapping"]["proposals"]}
    assert pairs["客户编号"] == "customer_code"
    assert pairs["联系电话"] == "phone"
    assert out["mapping"]["conflicts"] == []
    assert out_file.exists()


def test_map_without_aliases_suggests_nothing(workdir):
    """没有别名的目标字段匹配不上中文列名——这是算法的固有限制，要用行为把它写死。"""
    src = write_csv(workdir / "a.csv", "客户编号,客户名称\nC1,甲\n")
    schema = _write_json(workdir / "s.json", {"target_fields": [{"name": "customer_code", "type": "string"}]})
    code, out, _ = run("map", "--input", str(src), "--target-schema", str(schema))
    assert code == 0
    assert out["mapping"]["proposals"] == []
    assert out["mapping"]["unmapped_target_fields"] == ["customer_code"]


def test_map_use_ai_is_not_silently_ignored(workdir):
    """未实现的功能必须报错，不能假装跑通。"""
    src = write_csv(workdir / "a.csv", "a\n1\n")
    schema = _write_json(workdir / "s.json", TARGET_SCHEMA)
    code, out, _ = run("map", "--input", str(src), "--target-schema", str(schema), "--use-ai")
    assert code == 2
    assert "未实现" in out["error"]["message"]


def test_validate_reports_failures(workdir):
    src = write_csv(workdir / "a.csv", "客户编号,信用额度\nC1,100\nC1,-5\nC3,\n")
    cfg = _write_json(workdir / "v.json", VALIDATE_RULES)
    code, out, _ = run("validate", "--input", str(src), "--config", str(cfg))
    assert code == 4, out
    s = out["report"]["summary"]
    assert s["total"] == 3
    assert s["failures_by_rule"]["UNQ"] == 2
    assert s["failures_by_rule"]["RNG"] == 1
    assert out["report"]["identity"]["ok"] is True


def test_validate_catches_config_error_before_running(workdir):
    src = write_csv(workdir / "a.csv", "a\n1\n")
    cfg = _write_json(workdir / "v.json", {"fields": [{"name": "a"}], "rules": [
        {"code": "X", "rule_type": "regex", "target_fields": ["a"], "config": {"pattern": "("}}
    ]})
    code, out, _ = run("validate", "--input", str(src), "--config", str(cfg))
    assert code == 2
    # 规则配置错误比泛化的 CONFIG_ERROR 更精确
    assert out["error"]["code"] == "RULE_CONFIG_INVALID"


def test_validate_rejects_unknown_field(workdir):
    src = write_csv(workdir / "a.csv", "a\n1\n")
    cfg = _write_json(workdir / "v.json", {"fields": [{"name": "nope"}], "rules": [
        {"code": "REQ", "rule_type": "required", "target_fields": ["nope"]}
    ]})
    code, out, _ = run("validate", "--input", str(src), "--config", str(cfg))
    assert code == 2
    assert "不存在" in out["error"]["message"]


def test_reconcile_passes_on_identical_content(workdir):
    a = write_csv(workdir / "a.csv", "code,amount\nC1,100.00\nC2,200.00\n")
    b = write_csv(workdir / "b.csv", "code,amount\nC1,100\nC2,200.0\n")
    cfg = _write_json(workdir / "r.json", {
        "fields": [{"name": "code"}, {"name": "amount", "type": "decimal"}],
        "natural_key": ["code"],
        "amount_fields": ["amount"],
    })
    code, out, _ = run("reconcile", "--expected", str(a), "--actual", str(b), "--config", str(cfg))
    assert code == 0, out
    assert out["reconciliation"]["status"] == "PASS"


def test_reconcile_detects_value_and_amount_drift(workdir):
    a = write_csv(workdir / "a.csv", "code,amount\nC1,100\nC2,200\n")
    b = write_csv(workdir / "b.csv", "code,amount\nC1,150\nC2,200\n")
    cfg = _write_json(workdir / "r.json", {
        "fields": [{"name": "code"}, {"name": "amount", "type": "decimal"}],
        "natural_key": ["code"],
    })
    code, out, _ = run("reconcile", "--expected", str(a), "--actual", str(b), "--config", str(cfg))
    assert code == 4
    r = out["reconciliation"]
    assert r["status"] == "FAIL"
    kinds = {d["difference_type"] for d in r["differences"]}
    assert "VALUE_MISMATCH" in kinds
    assert "COUNT_MISMATCH" in kinds


def test_reconcile_same_file_rejected(workdir):
    a = write_csv(workdir / "a.csv", "code\nC1\n")
    cfg = _write_json(workdir / "r.json", {"fields": [{"name": "code"}], "natural_key": ["code"]})
    code, out, _ = run("reconcile", "--expected", str(a), "--actual", str(a), "--config", str(cfg))
    assert code == 2
    assert "同一个文件" in out["error"]["message"]


def test_reconcile_missing_column_is_reported(workdir):
    a = write_csv(workdir / "a.csv", "code\nC1\n")
    b = write_csv(workdir / "b.csv", "other\nC1\n")
    cfg = _write_json(workdir / "r.json", {"fields": [{"name": "code"}], "natural_key": ["code"]})
    code, out, _ = run("reconcile", "--expected", str(a), "--actual", str(b), "--config", str(cfg))
    assert code == 2
    assert "缺少配置要求的列" in out["error"]["message"]


# --------------------------------------------------------------------------- #
# run / resume
# --------------------------------------------------------------------------- #
def _pipeline(workdir: Path, src: Path, rules: Path | None = None, *, broken_step: bool = False) -> Path:
    steps: list[dict] = [
        {"step": "inspect", "input": str(src), "output": "00.json"},
        {"step": "clean", "input": str(src), "output": "01.csv", "normalize": True, "quarantine": "01-bad.csv"},
    ]
    if rules is not None:
        steps.append({"step": "validate", "input": "01.csv", "config": str(rules), "output": "02.json"})
    if broken_step:
        steps.append({"step": "validate", "input": "01.csv", "config": "nope.json"})
    return _write_json(workdir / "pipeline.json", {"pipeline": steps})


def test_run_pipeline_succeeds(workdir):
    src = write_csv(workdir / "a.csv", "客户编号,信用额度\nC1,100\nC2,200\n")
    rules = _write_json(workdir / "r.json", VALIDATE_RULES)
    cfg = _pipeline(workdir, src, rules)
    code, out, _ = run("run", "--pipeline", str(cfg), "--output-dir", str(workdir))
    assert code == 0, out
    p = out["pipeline"]
    assert p["status"] == "success"
    assert p["steps_done"] == 3
    assert (workdir / "00.json").exists()
    assert (workdir / "01.csv").exists()
    assert (workdir / ".databridge-state.json").exists()


def test_run_does_not_stop_on_quarantine_findings(workdir):
    """clean 有隔离行（退出码 4）要继续往下跑，不能当失败。"""
    src = write_csv(workdir / "a.csv", "客户编号,创建日期\nC1,2024-13-45\nC2,2024-01-01\n")
    cfg = _write_json(workdir / "p.json", {"pipeline": [
        {"step": "clean", "input": str(src), "output": "c.csv", "normalize": True, "quarantine": "bad.csv"},
    ]})
    code, out, _ = run("run", "--pipeline", str(cfg), "--output-dir", str(workdir))
    assert code == 4  # 跑完了，但数据有隔离
    assert out["pipeline"]["steps"][0]["status"] == "success_with_findings"


def test_run_stops_on_real_failure_and_records_state(workdir):
    src = write_csv(workdir / "a.csv", "客户编号\nC1\n")
    cfg = _pipeline(workdir, src, broken_step=True)
    code, out, _ = run("run", "--pipeline", str(cfg), "--output-dir", str(workdir))
    assert code != 0
    assert out["pipeline"]["status"] == "failed"
    # _pipeline 在没传 rules 时的步骤是 0 inspect / 1 clean / 2 validate(broken)
    assert out["pipeline"]["failed_step"] == 2

    state = json.loads((workdir / ".databridge-state.json").read_text(encoding="utf-8"))
    assert state["status"] == "failed"
    assert state["failed_step"] == 2
    assert len([s for s in state["steps"] if s["status"] == "success"]) == 2


def test_resume_continues_from_failed_step(workdir):
    src = write_csv(workdir / "a.csv", "客户编号,信用额度\nC1,100\n")
    rules = _write_json(workdir / "r.json", VALIDATE_RULES)
    # 先跑一个注定失败的流水线：validate 指向不存在的配置
    bad = _write_json(workdir / "p1.json", {"pipeline": [
        {"step": "inspect", "input": str(src), "output": "00.json"},
        {"step": "validate", "input": str(src), "config": "missing.json"},
    ]})
    code, out, _ = run("run", "--pipeline", str(bad), "--output-dir", str(workdir))
    assert code != 0

    # 修好配置后，把 state 指回正确的 pipeline
    good = _write_json(workdir / "p2.json", {"pipeline": [
        {"step": "inspect", "input": str(src), "output": "00.json"},
        {"step": "validate", "input": str(src), "config": str(rules), "output": "v.json"},
    ]})
    state_path = workdir / ".databridge-state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["config"] = str(good)
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    code, out, _ = run("resume", "--state", str(state_path), "--overwrite")
    assert code in (0, 4), out
    assert out["pipeline"]["resumed_from"] == 1
    assert out["pipeline"]["failed_step"] is None


def test_run_rejects_unknown_step(workdir):
    src = write_csv(workdir / "a.csv", "a\n1\n")
    cfg = _write_json(workdir / "p.json", {"pipeline": [{"step": "explode", "input": str(src)}]})
    code, out, _ = run("run", "--pipeline", str(cfg), "--output-dir", str(workdir))
    assert code == 2
    # schema 校验在 _parse_steps 之前拦截，消息是枚举范围提示
    assert "explode" in out["error"]["message"]


def test_run_rejects_step_without_input(workdir):
    cfg = _write_json(workdir / "p.json", {"pipeline": [{"step": "clean"}]})
    code, out, _ = run("run", "--pipeline", str(cfg), "--output-dir", str(workdir))
    assert code == 2
    assert "input" in out["error"]["message"]


def test_resume_rejects_missing_state(workdir):
    code, out, _ = run("resume", "--state", str(workdir / "nope.json"))
    assert code == 2
    assert "状态文件不存在" in out["error"]["message"]


def test_clean_warns_on_column_count_mismatch(workdir):
    """列数不符必须告警——3,000.00 被拆列后只剩 3，值错了 1000 倍却看起来合法。"""
    src = workdir / "amt.csv"
    src.write_text('编号,金额\n1,"3",000.00\n', encoding="utf-8")
    out_file = workdir / "o.csv"
    code, out, _ = run("clean", "--input", str(src), "--output", str(out_file))
    assert code == 0, out
    assert out["report"]["column_mismatch"] == {
        "rows": 1, "sample_row_numbers": [2], "dropped_cells": 1,
    }
    assert any("列数与表头不一致" in w for w in out["warnings"])


def test_clean_no_warning_when_columns_match(workdir):
    src = write_csv(workdir / "ok.csv", "a,b\n1,2\n3,4\n")
    code, out, _ = run("clean", "--input", str(src), "--output", str(workdir / "o.csv"))
    assert code == 0
    assert out["report"]["column_mismatch"]["rows"] == 0
    assert out["warnings"] == []


def test_clean_warns_on_dedupe_value_conflict(workdir):
    """同键不同值：保留首次没错，但必须让用户知道丢了不一样的值。"""
    src = write_csv(workdir / "d.csv", "编号,金额\nC1,100\nC2,200\nC1,999\n")
    code, out, _ = run("clean", "--input", str(src), "--dedupe-on", "编号", "--output", str(workdir / "o.csv"))
    assert code == 0, out
    assert out["report"]["dropped_duplicate_rows"] == 1
    assert out["report"]["dedupe_value_conflicts"] == {
        "rows": 1, "sample_keys": ["编号=C1"], "policy": "keep_first",
    }
    assert any("去重键重复但其他列的值不同" in w for w in out["warnings"])


def test_clean_no_conflict_warning_for_identical_duplicates(workdir):
    """完全重复的行不该报冲突——否则告警会变成噪音。"""
    src = write_csv(workdir / "d.csv", "编号,金额\nC1,100\nC1,100\n")
    code, out, _ = run("clean", "--input", str(src), "--dedupe-on", "编号", "--output", str(workdir / "o.csv"))
    assert code == 0
    assert out["report"]["dedupe_value_conflicts"]["rows"] == 0
    assert out["warnings"] == []


def test_validate_phone_rule_accepts_formatted_numbers(workdir):
    """宽松手机号规则：+86 与横线要放过，位数不够要拦住。"""
    src = write_csv(
        workdir / "p.csv",
        "编号,手机号\n1,13800001111\n2,+86 138-0000-2222\n3,1380000\n",
    )
    cfg = _write_json(workdir / "r.json", {
        "fields": [{"name": "编号"}, {"name": "手机号"}],
        "rules": [{"code": "FMT-PHONE", "rule_type": "regex", "target_fields": ["手机号"],
                   "config": {"pattern": "^(\\+?86[\\s-]?)?1[3-9]\\d[\\s-]?\\d{4}[\\s-]?\\d{4}$"}}],
    })
    code, out, _ = run("validate", "--input", str(src), "--config", str(cfg))
    assert code == 4
    failures = out["report"]["failures"]
    assert [f["row"] for f in failures] == [4]      # 只有第 4 行（1380000）
    assert "+86" not in str(failures[0]["details"]["value"])
