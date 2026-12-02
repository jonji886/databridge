"""输出安全：路径校验、防覆盖、公式注入检测。"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from databridge_core.exceptions import UnsafePathError
from databridge_core.security.paths import (
    ensure_input_preserved,
    ensure_not_overwrite,
    ensure_within,
    escape_formula,
    find_formula_injection,
    looks_like_formula,
)

# (内容, 是否会被表格软件当公式执行)
FORMULA_CASES = [
    ("=cmd|' /c calc'!A0", True),
    ("=1+1", True),
    ('=HYPERLINK("http://x")', True),
    ("@SUM(A1)", True),
    ("+86 138-0000-2222", False),  # 电话，不是公式
    ("-100", False),  # 负数
    ("+3.5", False),
    ("-1,200.00", False),  # 千分位负数
    ("(1,200.00)", False),  # 会计负数格式
    ("-1+1", True),  # 真的在运算
    ("13800001111", False),
    ("12%", False),
    ("-", False),
    ("甲公司", False),
    ("", False),
]


@pytest.mark.parametrize("value,expected", FORMULA_CASES)
def test_formula_detection(value, expected):
    assert looks_like_formula(value) is expected


def test_none_is_not_formula():
    assert looks_like_formula(None) is False


def test_find_formula_injection_reports_position():
    rows = [["甲公司", "13800001111"], ["乙公司", "=1+1"]]
    hits = find_formula_injection(rows)
    assert len(hits) == 1
    assert hits[0] == {"row": 2, "column": 2, "preview": "=1+1"}


def test_find_formula_injection_respects_limit():
    rows = [["=1"] for _ in range(50)]
    assert len(find_formula_injection(rows, limit=5)) == 5


def test_escape_formula_adds_prefix_only_when_needed():
    assert escape_formula("=1+1") == "'=1+1"
    assert escape_formula("甲公司") == "甲公司"
    assert escape_formula("-100") == "-100"


def test_ensure_within_allows_subdir():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        target = base / "out" / "a.csv"
        target.parent.mkdir(parents=True)
        assert ensure_within(base, target) == target.resolve()


def test_ensure_within_blocks_escape():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d) / "safe"
        base.mkdir()
        with pytest.raises(UnsafePathError):
            ensure_within(base, Path(d) / "outside.csv")


def test_ensure_not_overwrite_blocks_existing():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "a.csv"
        p.write_text("x", encoding="utf-8")
        with pytest.raises(UnsafePathError):
            ensure_not_overwrite(p)
        assert ensure_not_overwrite(p, allow=True) == p


def test_ensure_input_preserved_rejects_same_path():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "a.csv"
        p.write_text("x", encoding="utf-8")
        with pytest.raises(UnsafePathError):
            ensure_input_preserved(p, p)


def test_ensure_input_preserved_allows_different_path():
    with tempfile.TemporaryDirectory() as d:
        a = Path(d) / "a.csv"
        b = Path(d) / "b.csv"
        a.write_text("x", encoding="utf-8")
        ensure_input_preserved(a, b)  # 不应抛错
