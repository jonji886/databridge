"""列画像：统计、异常检测、PII 脱敏。

对外主入口：

    from databridge_core.profiling import profile_records
"""

from __future__ import annotations

from .anomaly import anomaly_check
from .stats import (
    LENGTH_HISTOGRAM_LIMIT,
    MAX_DISTINCT_DEFAULT,
    profile_columns_summary,
    profile_records,
)

__all__ = [
    "profile_records",
    "profile_columns_summary",
    "anomaly_check",
    "MAX_DISTINCT_DEFAULT",
    "LENGTH_HISTOGRAM_LIMIT",
]
