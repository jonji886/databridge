"""列画像：统计口径、PII 脱敏、内存有界。"""

from __future__ import annotations

from databridge_core.profiling import profile_records
from databridge_core.types import FieldSpec


def _fields(*specs):
    return [FieldSpec(name=n, type=t) for n, t in specs]


def test_basic_counts():
    fields = _fields(("客户名称", "string"), ("客户编号", "string"))
    rows = [
        {"客户名称": "甲公司", "客户编号": "C1"},
        {"客户名称": "乙公司", "客户编号": "C2"},
        {"客户名称": "  ", "客户编号": "C3"},
        {"客户名称": "甲公司", "客户编号": "C4"},
    ]
    profile = profile_records(fields, rows)
    assert profile.total_rows == 4
    name = next(c for c in profile.columns if c.name == "客户名称")
    # 空白算空值而不是有效取值
    assert name.null_count == 1
    assert name.nullable is True
    assert name.null_ratio == 0.25
    assert name.unique_count == 2
    assert name.duplicate_count == 1


def test_pii_is_masked_in_all_outputs():
    fields = _fields(("联系电话", "phone"), ("邮箱", "email"))
    rows = [{"联系电话": "13800001111", "邮箱": "alice@example.com"}]
    profile = profile_records(fields, rows)
    phone = next(c for c in profile.columns if c.name == "联系电话")
    assert phone.pii_suspected is True
    for item in phone.top_values:
        assert "13800001111" not in str(item["value"])
    for sample in phone.samples:
        assert "13800001111" not in str(sample)

    email = next(c for c in profile.columns if c.name == "邮箱")
    for sample in email.samples:
        assert "alice" not in str(sample)


def test_masking_can_be_disabled_explicitly():
    fields = _fields(("联系电话", "phone"))
    rows = [{"联系电话": "13800001111"}]
    profile = profile_records(fields, rows, mask_pii=False)
    assert profile.columns[0].samples == ["13800001111"]


def test_format_anomalies_detected_per_declared_type():
    fields = _fields(("联系电话", "phone"), ("金额", "decimal"), ("创建日期", "date"))
    rows = [
        {"联系电话": "13800001111", "金额": "100.00", "创建日期": "2024-01-01"},
        {"联系电话": "1380000", "金额": "abc", "创建日期": "2024-13-45"},
    ]
    profile = profile_records(fields, rows)
    by_name = {c.name: c for c in profile.columns}
    assert by_name["联系电话"].format_anomalies["count"] == 1
    assert by_name["金额"].format_anomalies["count"] == 1
    assert by_name["创建日期"].format_anomalies["count"] == 1


def test_string_column_never_reports_anomalies():
    """未声明格式的文本列，任何内容都不该算异常。"""
    fields = _fields(("备注", "string"))
    rows = [{"备注": "随便什么"}, {"备注": "@#$%"}]
    assert profile_records(fields, rows).columns[0].format_anomalies["count"] == 0


def test_length_stats_are_ordered():
    fields = _fields(("v", "string"))
    rows = [{"v": "a"}, {"v": "abc"}, {"v": "abcdefgh"}]
    length = profile_records(fields, rows).columns[0].length
    assert length.min <= length.p50 <= length.p95 <= length.max
    assert length.min == 1
    assert length.max == 8
    assert length.avg == 4.0


def test_length_histogram_stays_bounded():
    """D-09 回归：大量不同长度的值不能把直方图撑爆。"""
    from databridge_core.profiling import LENGTH_HISTOGRAM_LIMIT

    fields = _fields(("v", "string"))
    rows = ({"v": "x" * (i % 500 + 1)} for i in range(20000))
    profile = profile_records(fields, rows)
    col = profile.columns[0]
    assert col.length.max <= LENGTH_HISTOGRAM_LIMIT
    assert col.length.avg > 0


def test_unique_count_is_lower_bound_when_truncated():
    """唯一值超过上限后只计数不记录，unique_count 变成下界。"""
    fields = _fields(("v", "string"))
    rows = [{"v": f"val{i}"} for i in range(100)]
    col = profile_records(fields, rows, max_distinct=10).columns[0]
    assert col.truncated is True
    assert col.unique_count == 11  # 10 个已记录 + 1 代表"其余"
    # top_values 只来自已记录部分，不会出现 100 个条目
    assert len(col.top_values) <= 5


def test_not_truncated_when_within_limit():
    fields = _fields(("v", "string"))
    rows = [{"v": f"val{i}"} for i in range(5)]
    col = profile_records(fields, rows, max_distinct=10).columns[0]
    assert col.truncated is False
    assert col.unique_count == 5


def test_empty_input():
    profile = profile_records(_fields(("v", "string")), [])
    assert profile.total_rows == 0
    assert profile.columns[0].null_count == 0
    assert profile.columns[0].null_ratio == 0.0


def test_missing_key_treated_as_null():
    fields = _fields(("a", "string"), ("b", "string"))
    profile = profile_records(fields, [{"a": "1"}])
    by_name = {c.name: c for c in profile.columns}
    assert by_name["b"].null_count == 1


def test_accepts_plain_dict_fields():
    """Workbench 传 dict 形式的 source_schema.fields。"""
    fields = [{"name": "a", "inferred_type": "integer"}]
    profile = profile_records(fields, [{"a": "1"}, {"a": "x"}])
    col = profile.columns[0]
    assert col.inferred_type == "integer"
    assert col.format_anomalies["count"] == 1
