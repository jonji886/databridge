"""字段映射：候选评分、建议生成、冲突检测。

用例移植自 Workbench ``tests/test_mapping.py`` 的纯函数部分，并补充冲突与覆盖率。
"""

from __future__ import annotations

from databridge_core.mapping import (
    compute_coverage,
    detect_conflicts,
    normalize,
    rank_candidates,
    score_field,
    similarity,
    suggest_mappings,
    tokens,
    type_risk,
)
from databridge_core.types import FieldMapping, FieldSpec

# 一个精简的 CRM 风格目标 schema，避免测试依赖 Workbench 的 adapters
TARGETS: list[FieldSpec] = [
    FieldSpec(name="customer_code", type="string", required=True, aliases=("客户编号", "客户编码", "cust_code")),
    FieldSpec(name="customer_name", type="string", required=True, aliases=("客户名称", "客户姓名", "公司名称")),
    FieldSpec(name="customer_tier", type="string", enum=("KEY_ACCOUNT", "VIP", "STANDARD"), aliases=("客户等级", "客户级别")),
    FieldSpec(name="phone", type="phone", pii=True, aliases=("手机号", "电话", "联系电话")),
    FieldSpec(name="email", type="email", pii=True, aliases=("邮箱", "电子邮箱")),
    FieldSpec(name="credit_limit", type="decimal", aliases=("信用额度", "授信额度", "额度")),
    FieldSpec(name="is_primary", type="boolean", aliases=("主联系人", "是否主联系人")),
    FieldSpec(name="contact_name", type="string", aliases=("联系人", "联系人姓名")),
]


def test_normalize_handles_snake_and_cjk():
    # D-17 保持现状：camelCase 分支是死代码，"customerCode" 被压平。
    # 这里锁定"当前真实行为"，避免将来无声改变映射评分。
    assert normalize("customerCode") == "customercode"
    assert normalize("customer_code") == "customer_code"
    assert normalize("customer-code") == "customer_code"
    assert normalize("  客户 名称  ") == "客户_名称"
    assert normalize("") == ""


def test_tokens_split_on_separators():
    assert tokens("customer_code") == {"customer", "code"}
    assert tokens("Order-Item 2") == {"order", "item", "2"}


def test_similarity_is_symmetric_and_bounded():
    assert similarity("客户名称", "cust_name") == similarity("cust_name", "客户名称")
    assert similarity("phone", "phone") == 1.0
    assert similarity("", "phone") == 0.0


def test_containment_outranks_partial_overlap():
    assert similarity("是否主联系人", "主联系人") > similarity("是否主联系人", "联系人")


def test_yes_no_column_prefers_boolean_target():
    """全是 是/否/Y/N 的列应优先匹配布尔字段，而不是名字更像的文本字段。"""
    ranked = rank_candidates(
        {"name": "是否主联系人", "inferred_type": "enum", "samples": ["否", "Y", "是"]},
        TARGETS,
    )
    assert ranked[0].target_field == "is_primary"
    assert ranked[0].score > next(c.score for c in ranked if c.target_field == "contact_name")


def test_exact_name_beats_fuzzy():
    ranked = rank_candidates({"name": "phone", "inferred_type": "phone"}, TARGETS)
    assert ranked[0].target_field == "phone"
    assert ranked[0].score == 1.0


def test_alias_match_produces_reason():
    cand = score_field({"name": "客户编号", "inferred_type": "string"}, TARGETS[0])
    assert cand is not None
    assert "客户编号" in cand.reason
    assert cand.score > 0.9


def test_irrelevant_field_returns_none():
    assert score_field({"name": "备注", "inferred_type": "string"}, TARGETS[0]) is None


def test_ranking_is_stable_on_ties():
    a = rank_candidates({"name": "contact", "inferred_type": "string"}, TARGETS)
    b = rank_candidates({"name": "contact", "inferred_type": "string"}, TARGETS)
    assert [c.target_field for c in a] == [c.target_field for c in b]


def test_suggest_mappings_returns_proposals():
    sources = [
        {"name": "客户编号", "inferred_type": "string"},
        {"name": "客户名称", "inferred_type": "string"},
        {"name": "联系电话", "inferred_type": "phone"},
        {"name": "完全无关的列", "inferred_type": "string"},
    ]
    proposals = suggest_mappings(sources, TARGETS)
    pairs = {p.source_field: p.target_field for p in proposals}
    assert pairs["客户编号"] == "customer_code"
    assert pairs["客户名称"] == "customer_name"
    assert pairs["联系电话"] == "phone"
    assert "完全无关的列" not in pairs
    assert all(p.requires_confirmation for p in proposals)


def test_competitive_targets_are_flagged():
    """两个源字段抢同一目标时必须标为需确认。"""
    sources = [
        {"name": "客户名称", "inferred_type": "string"},
        {"name": "公司名称", "inferred_type": "string"},
    ]
    proposals = suggest_mappings(sources, TARGETS)
    same = [p for p in proposals if p.target_field == "customer_name"]
    assert len(same) == 2
    assert all("竞争" in p.reason for p in same)


def test_exclude_targets_skips_approved_fields():
    sources = [{"name": "客户编号", "inferred_type": "string"}]
    proposals = suggest_mappings(sources, TARGETS, exclude_targets=["customer_code"])
    assert all(p.target_field != "customer_code" for p in proposals)


def test_type_risk_is_surfaced():
    risk = type_risk("decimal", "integer")
    assert "丢弃小数" in risk


def test_detect_conflicts():
    mappings = [
        FieldMapping("客户名称", "customer_name"),
        FieldMapping("公司名称", "customer_name"),
        FieldMapping("客户编号", "customer_code"),
    ]
    conflicts = detect_conflicts(mappings)
    assert len(conflicts) == 1
    assert conflicts[0].target_field == "customer_name"
    assert sorted(conflicts[0].source_fields) == ["公司名称", "客户名称"]


def test_detect_conflicts_empty_when_unique():
    assert detect_conflicts([FieldMapping("a", "x"), FieldMapping("b", "y")]) == []


def test_compute_coverage_blocks_on_missing_required():
    cov = compute_coverage(TARGETS, approved_targets=["customer_code"])
    assert cov["ready"] is False
    assert "customer_name" in cov["missing_required"]


def test_compute_coverage_ready():
    cov = compute_coverage(TARGETS, approved_targets=["customer_code", "customer_name"])
    assert cov["ready"] is True
    assert cov["mapped"] == 2


def test_accepts_plain_dict_targets():
    """Workbench 传的是 dict 形式的 fields，不能要求调用方先转 FieldSpec。"""
    targets = [
        {"name": "customer_code", "type": "string", "required": True, "aliases": ["客户编号"]},
        {"name": "phone", "type": "phone", "aliases": ["电话"]},
    ]
    proposals = suggest_mappings([{"name": "客户编号", "inferred_type": "string"}], targets)
    assert proposals[0].target_field == "customer_code"
