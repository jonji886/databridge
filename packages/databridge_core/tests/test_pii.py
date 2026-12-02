"""PII 识别与脱敏。"""

from __future__ import annotations

from databridge_core.security import detect_pii_type, is_pii_field, mask_record, mask_value


def test_mask_helpers():
    assert mask_value("phone", "13800001111") == "138****1111"
    assert mask_value("email", "alice@example.com") == "a***@example.com"
    assert mask_value("id_card", "310101199001011234").startswith("3101")
    assert mask_value("bank_card", "6222021234567890").startswith("****")


def test_masked_output_contains_no_raw_sensitive_fragment():
    raw = "13800001111"
    masked = str(mask_value("联系电话", raw))
    assert raw not in masked
    assert raw[-4:] in masked  # 保留尾号便于核对

    email = "alice@example.com"
    masked_email = str(mask_value("邮箱", email))
    assert "alice" not in masked_email
    assert masked_email.endswith("@example.com")


def test_is_pii_field_by_name():
    assert is_pii_field("联系电话")
    assert is_pii_field("customer_email")
    assert is_pii_field("身份证号")
    assert not is_pii_field("customer_name")
    assert not is_pii_field("")


def test_mask_record_only_touches_pii_columns():
    record = {"customer_name": "甲公司", "手机号": "13800001111", "region": "上海"}
    masked = mask_record(record)
    assert masked["customer_name"] == "甲公司"
    assert masked["region"] == "上海"
    assert masked["手机号"] == "138****1111"


def test_mask_value_passes_through_unknown_field():
    assert mask_value("备注", "普通文本") == "普通文本"
    assert mask_value("备注", None) is None
    assert mask_value("备注", "") == ""


def test_detect_pii_type_prefers_name_then_samples():
    assert detect_pii_type("联系电话", []) == "phone"
    assert detect_pii_type("联系方式", ["13800001111", "13900002222"]) == "phone"
    assert detect_pii_type("联系方式", ["a@b.com", "c@d.cn"]) == "email"
    assert detect_pii_type("备注", ["普通文本"]) is None


def test_short_bank_number_is_fully_masked():
    assert mask_value("bank_card", "123") == "***"
