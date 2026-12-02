#!/usr/bin/env python3
"""生成演示数据：1 万行脏客户数据。

    python3 examples/generate_demo.py

产出 ``examples/customers_10k.xlsx``，用于验证大规模处理与性能。
生成的文件不入库（见 .gitignore），每次运行结果一致（固定随机种子）。
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

N = 10_000
OUT = Path(__file__).resolve().parent / "customers_10k.xlsx"

TIERS = ["KA", "VIP", "STANDARD", "PROSPECT", "", "黑金"]
REGIONS = ["上海", "北京", "广州", "深圳", "杭州", "成都", "武汉"]
STATUS = ["ACTIVE", "INACTIVE", ""]
DATE_VARIANTS = ["2024-01-15", "2024/02/03", "20240315", "2024-13-45", "", "2024.04.05"]


def main() -> int:
    try:
        from openpyxl import Workbook
    except ImportError:
        print("需要 openpyxl: pip install openpyxl", file=sys.stderr)
        return 1

    random.seed(42)
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("客户主表")
    ws.append(["客户编号", "客户名称", "客户等级", "联系电话", "电子邮箱", "信用额度", "状态", "地区", "创建日期"])

    for i in range(N):
        kind = i % 100
        code = f"C{i:05d}" if kind != 7 else f"c-{i}"
        phone = f"138{random.randint(10000000, 99999999)}" if kind != 13 else "1380000"
        email = f"u{i}@example.com" if kind != 17 else ""
        amount = random.choice(
            [
                f"¥{random.randint(100, 99999):,}.00",
                f"USD {random.randint(100, 9999):,}.00",
                str(random.randint(-5000, 50000)),
                "(1,200.00)" if kind == 3 else f"{random.randint(1, 9999)}.5",
                "",
            ]
        )
        date = random.choice(DATE_VARIANTS) if kind in (0, 1, 2, 5, 31, 37, 41) else "2024-06-01"
        ws.append(
            [
                code,
                f"客户{i}公司",
                random.choice(TIERS),
                phone,
                email,
                amount,
                random.choice(STATUS) if kind != 23 else "UNKNOWN_STATUS",
                random.choice(REGIONS) if kind != 29 else " 上海 ",
                date,
            ]
        )

    wb.save(OUT)
    print(f"已生成 {N} 行 → {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
