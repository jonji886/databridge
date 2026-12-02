"""安全能力：PII 脱敏、输入校验。

全部为纯函数，不读环境变量、不写文件。
"""

from __future__ import annotations

from .pii import (
    ADDRESS_FIELD,
    BANK_FIELD,
    EMAIL_FIELD,
    IDCARD_FIELD,
    PHONE_FIELD,
    detect_pii_type,
    is_pii_field,
    mask_record,
    mask_value,
)

__all__ = [
    "PHONE_FIELD",
    "EMAIL_FIELD",
    "IDCARD_FIELD",
    "BANK_FIELD",
    "ADDRESS_FIELD",
    "is_pii_field",
    "mask_value",
    "mask_record",
    "detect_pii_type",
]
