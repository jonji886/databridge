"""表格读取：格式分派、流式、编码、ZIP 防护。

注意：本仓库的测试环境（WorkBuddy 沙箱）下 pytest 的 ``tmp_path`` fixture 会因
broker 拦截 mkdir 而报 FileExistsError，所以统一用 ``tempfile.TemporaryDirectory()``。
"""

from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path

import pytest

from databridge_core.exceptions import EmptyInputError, InputError, UnsafeArchiveError, UnsupportedFormatError
from databridge_core.parsing import (
    build_field_details,
    dedupe_headers,
    detect_encoding,
    infer_type,
    iter_records,
    list_sheets,
    load_table,
)
from databridge_core.security.archives import check_zip_archive


@pytest.fixture()
def tmpdir():
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


# --------------------------------------------------------------------------- #
# 表头
# --------------------------------------------------------------------------- #
def test_dedupe_headers_never_produces_duplicates():
    """回归 D-06：原实现 ["a","a","a_2"] → ["a","a_2","a_2"]。"""
    out = dedupe_headers(["a", "a", "a_2"])
    assert len(out) == len(set(out))
    assert out == ["a", "a_3", "a_2"]


def test_dedupe_headers_keeps_original_names():
    assert dedupe_headers(["客户编号", "客户名称", "客户名称"]) == ["客户编号", "客户名称", "客户名称_2"]


def test_dedupe_headers_many_collisions():
    out = dedupe_headers(["x"] * 5)
    assert len(set(out)) == 5
    assert out[0] == "x"


# --------------------------------------------------------------------------- #
# 编码
# --------------------------------------------------------------------------- #
def test_encoding_detection():
    assert detect_encoding(b"\xef\xbb\xbfabc")[0] == "utf-8-sig"
    assert detect_encoding("客户".encode("gb18030"))[0] in ("gb18030", "gbk")
    assert detect_encoding(b"a,b,c\n")[0] == "utf-8"


def test_create_showcase_gbk_csv(tmpdir):
    p = tmpdir / "gbk.csv"
    p.write_bytes("客户名称,电话\n上海恒信,13800001111\n".encode("gb18030"))
    table = load_table(p)
    assert table.headers == ["客户名称", "电话"]
    assert table.encoding in ("gb18030", "gbk")
    rows = list(table.rows)
    assert rows[0][1] == ["上海恒信", "13800001111"]


# --------------------------------------------------------------------------- #
# CSV / TSV
# --------------------------------------------------------------------------- #
def test_csv_semicolon_delimiter(tmpdir):
    p = tmpdir / "semi.csv"
    p.write_text("a;b;c\n1;2;3\n", encoding="utf-8")
    table = load_table(p)
    assert table.headers == ["a", "b", "c"]
    assert list(table.rows)[0][1] == ["1", "2", "3"]


def test_tsv_uses_tab_by_default(tmpdir):
    p = tmpdir / "t.tsv"
    p.write_text("a\tb\n1\t2\n", encoding="utf-8")
    assert load_table(p).headers == ["a", "b"]


def test_csv_ragged_rows_are_padded(tmpdir):
    p = tmpdir / "ragged.csv"
    p.write_text("a,b,c\n1\n1,2,3,4\n", encoding="utf-8")
    rows = list(load_table(p).rows)
    assert rows[0][1] == ["1", "", ""]
    assert rows[1][1] == ["1", "2", "3"]  # 多余列被截断到表头宽度


def test_csv_limit_is_applied_lazily(tmpdir):
    p = tmpdir / "big.csv"
    lines = ["a,b"] + [f"{i},{i * 2}" for i in range(1000)]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    table = load_table(p, limit=10)
    assert len(list(table.rows)) == 10


def test_csv_header_row_offset(tmpdir):
    p = tmpdir / "report.csv"
    p.write_text("报表导出\n生成时间,2024-01-01\n客户编号,金额\nC1,100\n", encoding="utf-8")
    table = load_table(p, header_row=3)
    assert table.headers == ["客户编号", "金额"]
    assert list(table.rows)[0][1] == ["C1", "100"]


# --------------------------------------------------------------------------- #
# JSON / JSONL
# --------------------------------------------------------------------------- #
def test_json_array(tmpdir):
    p = tmpdir / "a.json"
    p.write_text(json.dumps([{"a": 1, "b": "x"}, {"a": 2, "c": "y"}]), encoding="utf-8")
    table = load_table(p)
    assert table.headers == ["a", "b", "c"]
    assert list(table.rows)[1][1] == ["2", "", "y"]


def test_json_wrapped_object(tmpdir):
    p = tmpdir / "w.json"
    p.write_text(json.dumps({"data": [{"id": "1"}]}), encoding="utf-8")
    table = load_table(p)
    assert table.headers == ["id"]
    assert list(table.rows)[0][1] == ["1"]


def test_json_single_object_becomes_one_row(tmpdir):
    p = tmpdir / "single.json"
    p.write_text(json.dumps({"id": "1", "name": "x"}), encoding="utf-8")
    assert list(load_table(p).rows)[0][1] == ["1", "x"]


def test_jsonl_is_supported_and_streamed(tmpdir):
    """审计时确认 .jsonl 完全不被支持（抛 ValueError）。"""
    p = tmpdir / "d.jsonl"
    p.write_text('{"a":1,"b":2}\n{"a":3,"b":4}\n{"a":5,"c":6}\n', encoding="utf-8")
    table = load_table(p)
    assert table.headers == ["a", "b", "c"]
    rows = list(table.rows)
    assert len(rows) == 3
    assert rows[2][1] == ["5", "", "6"]


def test_jsonl_bad_line_reports_position(tmpdir):
    p = tmpdir / "bad.jsonl"
    p.write_text('{"a":1}\nnot json\n', encoding="utf-8")
    with pytest.raises(InputError):
        load_table(p)


def test_jsonl_non_object_line_rejected(tmpdir):
    p = tmpdir / "arr.jsonl"
    p.write_text("[1,2,3]\n", encoding="utf-8")
    with pytest.raises(InputError):
        load_table(p)


# --------------------------------------------------------------------------- #
# XLSX
# --------------------------------------------------------------------------- #
def _make_xlsx(path: Path, sheets: dict[str, list[list[object]]]) -> None:
    """造一个 xlsx 样本。

    内核的**运行时**零第三方依赖，但造 xlsx 样本绕不开 openpyxl。
    缺这个库时跳过而不是报错——只想跑 CSV 逻辑的贡献者不该被卡住。
    """
    openpyxl = pytest.importorskip("openpyxl", reason="造 xlsx 样本需要 openpyxl")

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    wb.save(path)


def test_xlsx_reads_named_sheet(tmpdir):
    p = tmpdir / "book.xlsx"
    _make_xlsx(p, {"客户": [["编号", "名称"], ["C1", "甲公司"]], "说明": [["备注"]]})
    assert list_sheets(p) == ["客户", "说明"]

    table = load_table(p, sheet="客户")
    assert table.headers == ["编号", "名称"]
    assert table.sheet == "客户"
    assert list(table.rows)[0][1] == ["C1", "甲公司"]


def test_xlsx_defaults_to_first_sheet(tmpdir):
    p = tmpdir / "book2.xlsx"
    _make_xlsx(p, {"S1": [["a"], ["1"]]})
    assert load_table(p).headers == ["a"]


def test_xlsx_missing_sheet_raises_with_hint(tmpdir):
    p = tmpdir / "book3.xlsx"
    _make_xlsx(p, {"S1": [["a"], ["1"]]})
    with pytest.raises(InputError) as exc:
        load_table(p, sheet="不存在")
    # 可用工作表名放在 hint 里，供 CLI 直接打印成修复建议
    assert "S1" in exc.value.hint
    assert "S1" in exc.value.to_dict()["hint"]


def test_xlsx_dates_and_bools_are_stringified(tmpdir):
    from datetime import date

    p = tmpdir / "types.xlsx"
    _make_xlsx(p, {"S": [["d", "b"], [date(2024, 1, 2), True]]})
    rows = list(load_table(p).rows)
    assert rows[0][1] == ["2024-01-02", "true"]


# --------------------------------------------------------------------------- #
# 安全
# --------------------------------------------------------------------------- #
def test_zip_bomb_is_rejected(tmpdir):
    """构造高压缩比 xlsx：10 MB 的重复字符压缩后只有几 KB。"""
    p = tmpdir / "bomb.xlsx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("sheet1.xml", "a" * (10 * 1024 * 1024))
    with pytest.raises(UnsafeArchiveError):
        check_zip_archive(p)


def test_normal_xlsx_passes_archive_check(tmpdir):
    p = tmpdir / "ok.xlsx"
    _make_xlsx(p, {"S": [["a", "b"], ["1", "2"]]})
    stats = check_zip_archive(p)
    assert stats["entries"] > 0
    assert stats["ratio"] < 100


def test_corrupt_xlsx_is_reported_as_unsafe(tmpdir):
    p = tmpdir / "fake.xlsx"
    p.write_bytes(b"not a zip at all" * 100)
    with pytest.raises(UnsafeArchiveError):
        check_zip_archive(p)


# --------------------------------------------------------------------------- #
# 输入校验
# --------------------------------------------------------------------------- #
def test_missing_file(tmpdir):
    with pytest.raises(InputError):
        load_table(tmpdir / "nope.csv")


def test_empty_file(tmpdir):
    p = tmpdir / "empty.csv"
    p.write_bytes(b"")
    with pytest.raises(EmptyInputError):
        load_table(p)


def test_unsupported_extension(tmpdir):
    p = tmpdir / "x.xls"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(UnsupportedFormatError):
        load_table(p)


# --------------------------------------------------------------------------- #
# 下游便捷函数
# --------------------------------------------------------------------------- #
def test_iter_records_yields_dicts(tmpdir):
    p = tmpdir / "r.csv"
    p.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    recs = list(iter_records(load_table(p)))
    assert recs == [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}]


def test_iter_records_can_include_row_number(tmpdir):
    p = tmpdir / "r2.csv"
    p.write_text("a\n1\n", encoding="utf-8")
    recs = list(iter_records(load_table(p), include_row_number=True))
    assert recs[0]["__row_number__"] == 2


def test_table_context_manager_closes(tmpdir):
    p = tmpdir / "c.csv"
    p.write_text("a\n1\n", encoding="utf-8")
    with load_table(p) as table:
        assert table.headers == ["a"]


# --------------------------------------------------------------------------- #
# 类型推断
# --------------------------------------------------------------------------- #
def test_type_inference_patterns():
    assert infer_type(["13800001111", "13900002222"], "手机号")[0] == "phone"
    assert infer_type(["a@example.com"], "邮箱")[0] == "email"
    assert infer_type(["2024-01-01", "2024/02/02"], "日期")[0] == "date"
    assert infer_type(["¥1,000.00", "USD 2,000.00"], "信用额度")[0] == "decimal"
    assert infer_type(["1", "2", "3"], "数量")[0] == "integer"
    assert infer_type(["KA", "VIP", "KA", "VIP", "KA"], "等级")[0] == "enum"
    assert infer_type([], "空列")[0] == "string"


def test_build_field_details_carries_evidence(tmpdir):
    p = tmpdir / "d.csv"
    p.write_text("客户编号,金额\nC1,100\nC2,200\n", encoding="utf-8")
    table = load_table(p)
    details = build_field_details(table.headers, list(table.rows))
    assert details[0]["name"] == "客户编号"
    assert "type_evidence" in details[0]
    assert details[0]["type_evidence"]["sampled"] == 2


# --------------------------------------------------------------------------- #
# 列数与表头不符：必须留痕，不能静默丢
# --------------------------------------------------------------------------- #
def test_align_row_ex_returns_overflow():
    from databridge_core.parsing.headers import align_row, align_row_ex

    row, overflow = align_row_ex(["a", "b", "c"], 2)
    assert row == ["a", "b"]
    assert overflow == ("c",)

    row, overflow = align_row_ex(["a"], 3)
    assert row == ["a", "", ""]
    assert overflow == ()

    # 旧入口保持原语义，不返回元组
    assert align_row(["a", "b", "c"], 2) == ["a", "b"]


def test_csv_extra_columns_are_recorded_not_silently_dropped(tmpdir):
    """未加引号的千分位会被拆成两列，多出的单元格必须被记录下来。

    这条锁的是 g06 暴露的真实事故：``3,000.00`` 变成 ``3``，金额错 1000 倍
    却没有任何迹象。
    """
    p = tmpdir / "amt.csv"
    # 第二行故意写坏：不加引号的千分位被拆成 3 个字段
    p.write_text('编号,金额\n1,1000\n2,"3",000.00\n3,abc\n', encoding="utf-8")

    with load_table(p) as table:
        rows = list(table.rows)
        mismatches = list(table.width_mismatches)

    assert all(len(r) == 2 for _n, r in rows)          # 对齐后宽度统一
    assert len(mismatches) == 1                         # 但账要记
    row_no, actual, expected = mismatches[0]
    assert actual == 3 and expected == 2
    # 只剩被拆开的第一段，这就是「金额 3000 变 3」的现场
    assert dict(zip(table.headers, dict(rows)[row_no]))["金额"] == "3"


def test_csv_normal_rows_produce_no_mismatch(tmpdir):
    p = tmpdir / "ok.csv"
    p.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    with load_table(p) as table:
        list(table.rows)
        assert table.width_mismatches == []
