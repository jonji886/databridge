"""表格读取、表头归一化、类型推断。

对外主入口：

    from databridge_core.parsing import load_table, iter_records, build_field_details
"""

from __future__ import annotations

from .encodings import BOM_UTF8, decode_bytes, detect_encoding
from .headers import MAX_HEADER_LENGTH, align_row, dedupe_headers, normalize_header, trim_trailing_blanks
from .inference import (
    AMOUNT_NAME,
    BOOLEAN_VALUES,
    DATE_NAME,
    EMAIL_NAME,
    PHONE_NAME,
    PROFILE_SAMPLE_SIZE,
    build_field_details,
    build_fields,
    cell_to_str,
    infer_type,
)
from .readers import (
    MAX_JSON_BYTES,
    SUPPORTED_EXTENSIONS,
    is_blank_row,
    iter_records,
    list_sheets,
    load_table,
)

__all__ = [
    "load_table",
    "iter_records",
    "list_sheets",
    "is_blank_row",
    "SUPPORTED_EXTENSIONS",
    "MAX_JSON_BYTES",
    "detect_encoding",
    "decode_bytes",
    "BOM_UTF8",
    "normalize_header",
    "dedupe_headers",
    "trim_trailing_blanks",
    "align_row",
    "MAX_HEADER_LENGTH",
    "infer_type",
    "build_fields",
    "build_field_details",
    "cell_to_str",
    "PROFILE_SAMPLE_SIZE",
    "BOOLEAN_VALUES",
    "PHONE_NAME",
    "EMAIL_NAME",
    "DATE_NAME",
    "AMOUNT_NAME",
]
