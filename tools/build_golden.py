#!/usr/bin/env python3
"""生成 Golden Dataset：10 类脏数据 + 预期结果。

    python3 tools/build_golden.py

产出 ``tests/fixtures/golden/``：

- ``data/`` 每个用例的输入文件
- ``cases.json`` 用例元数据与**预期值**
- ``README.md`` 复核说明

**关于预期值的来源**：这些数字是按规则人工推演出来的（不是跑一遍再把结果抄回来），
因此可以用来检验实现是否偏离设计。但推演本身需要人确认——所有用例初始
``status: draft``，复核后才改为 ``confirmed``。

⚠️ 未复核的用例不应作为"通过率"对外汇报，只能作为回归基线。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "golden"
DATA = OUT / "data"


def w(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)


def wbytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build() -> list[dict]:
    cases: list[dict] = []

    # ---- g01 Excel 常见脏数据（表在第二行、尾部空列、合并空白） ----
    try:
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "客户"
        ws.append(["客户主数据导出报表", None, None])
        ws.append(["客户编号", "客户名称", "信用额度", None])
        ws.append(["C1", "甲公司", "1000.00", None])
        ws.append(["C2", " 乙公司 ", "2000.00", None])
        ws.append([None, None, None, None])
        ws.append(["C4", "丁公司", "4000.00", None])
        path = DATA / "g01_dirty.xlsx"
        path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(path)
        cases.append(
            {
                "id": "g01",
                "category": "excel_dirty",
                "input": "data/g01_dirty.xlsx",
                "command": ["inspect", "--sheet", "客户", "--header-row", "2"],
                "expected": {
                    "exit_code": 0,
                    "headers": ["客户编号", "客户名称", "信用额度"],
                    "rows_sampled": 4,
                },
                "status": "draft",
                "note": "表头在第 2 行；第 5 行全空但仍算一行；乙公司有首尾空格",
            }
        )
    except ImportError:
        print("跳过 g01（未安装 openpyxl）", file=sys.stderr)

    # ---- g02 CSV 编码：GBK + 中文 ----
    wbytes(
        DATA / "g02_gbk.csv",
        "客户编号,客户名称,城市\nC1,上海恒信,上海\nC2,北京华远,北京\n".encode("gb18030"),
    )
    cases.append(
        {
            "id": "g02",
            "category": "csv_encoding",
            "input": "data/g02_gbk.csv",
            "command": ["inspect"],
            "expected": {"exit_code": 0, "encoding_in": ["gb18030", "gbk"], "headers": ["客户编号", "客户名称", "城市"]},
            "status": "draft",
            "note": "GBK 编码，应自动探测并正确解出中文",
        }
    )

    # ---- g03 重复数据：完全重复 + 键重复值不同 ----
    w(
        DATA / "g03_dupes.csv",
        "客户编号,客户名称,金额\n"
        "C1,甲公司,100\n"
        "C2,乙公司,200\n"
        "C1,甲公司,100\n"  # 完全重复
        "C2,乙公司,999\n"  # 同键不同值
        "C3,丙公司,300\n",
    )
    cases.append(
        {
            "id": "g03",
            "category": "duplicates",
            "input": "data/g03_dupes.csv",
            "command": ["clean", "--dedupe-on", "客户编号", "--output", "{tmp}/out.csv"],
            "expected": {"exit_code": 0, "total": 5, "written": 3, "dropped_duplicate": 2},
            "status": "draft",
            "note": "按客户编号去重保留首次出现：C1 保留第 1 行，C2 保留第 2 行（金额 200 而非 999）",
        }
    )

    # ---- g04 空值数据 ----
    w(
        DATA / "g04_nulls.csv",
        "客户编号,客户名称,金额\n"
        "C1,,\n"
        "C2,乙公司,\n"
        ",,300\n"
        ",,\n",  # 全空行
    )
    cases.append(
        {
            "id": "g04",
            "category": "nulls",
            "input": "data/g04_nulls.csv",
            "command": ["profile"],
            "expected": {
                "exit_code": 0,
                "total_rows": 4,  # 表头之外 4 行（含全空行）
                "客户名称_null_count": 3,
                "客户编号_null_count": 2,
            },
            "status": "draft",
            "note": "profile 不丢空行，全空行也计入；列名空值统计按非空值计算",
        }
    )

    # ---- g05 日期混合格式 ----
    w(
        DATA / "g05_dates.csv",
        "编号,创建日期\n"
        "1,2024-01-15\n"
        "2,2024/02/03\n"
        "3,20240315\n"
        "4,2024-13-45\n"
        "5,\n"
        "6,15/03/2024\n",
    )
    cases.append(
        {
            "id": "g05",
            "category": "mixed_dates",
            "input": "data/g05_dates.csv",
            "command": ["clean", "--normalize", "--output", "{tmp}/out.csv", "--quarantine", "{tmp}/bad.csv"],
            "expected": {"exit_code": 4, "total": 6, "quarantined": 1, "quarantine_reason_contains": "无法解析日期"},
            "status": "draft",
            "note": "只有 2024-13-45 非法；空值不算失败；15/03/2024 在默认格式表里（%d/%m/%Y）",
        }
    )

    # ---- g06 金额混合格式 ----
    w(
        DATA / "g06_amounts.csv",
        "编号,金额\n"
        "1,\"¥1,000.00\"\n"
        "2,USD 2000\n"
        "3,(1200.00)\n"
        "4,3,000.00\n"
        "5,abc\n",
    )
    cases.append(
        {
            "id": "g06",
            "category": "mixed_amounts",
            "input": "data/g06_amounts.csv",
            "command": ["clean", "--normalize", "--output", "{tmp}/out.csv", "--quarantine", "{tmp}/bad.csv"],
            "expected": {"exit_code": 4, "total": 5, "quarantined": 1, "quarantine_reason_contains": "不是合法金额"},
            "status": "draft",
            "note": "abc 被隔离（消息来自 coerce_value 的 decimal 分支）；(1200.00) 是会计负数；第 4 行 3,000.00 未加引号会被 CSV 拆列——这是数据本身的坑",
        }
    )

    # ---- g07 手机号与邮箱 ----
    w(
        DATA / "g07_contact.csv",
        "编号,手机号,邮箱\n"
        "1,13800001111,a@example.com\n"
        "2,+86 138-0000-2222,b@example.com\n"
        "3,1380000,not-an-email\n"
        "4,,c@example.com\n",
    )
    cases.append(
        {
            "id": "g07",
            "category": "contact",
            "input": "data/g07_contact.csv",
            "command": ["validate", "--config", "{fixtures}/g07_rules.json"],
            "expected": {"exit_code": 4, "failed": 1, "failing_row": 4},
            "status": "draft",
            "note": "数据第 3 条（文件第 4 行）邮箱格式错；行号用文件行号，表头算第 1 行",
        }
    )

    # ---- g08 字段映射歧义 ----
    w(
        DATA / "g08_ambiguous.csv",
        "客户名称,公司名称,联系人,是否主联系人\n"
        "甲公司,甲公司有限,张三,是\n"
        "乙公司,乙公司股份,李四,否\n",
    )
    w(
        DATA / "g08_target.json",
        json.dumps(
            {
                "target_fields": [
                    {"name": "customer_name", "type": "string", "required": True, "aliases": ["客户名称", "公司名称"]},
                    {"name": "contact_name", "type": "string", "aliases": ["联系人"]},
                    {"name": "is_primary", "type": "boolean", "aliases": ["是否主联系人"]},
                ]
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    cases.append(
        {
            "id": "g08",
            "category": "mapping_ambiguity",
            "input": "data/g08_ambiguous.csv",
            "command": ["map", "--target-schema", "{fixtures}/g08_target.json"],
            "expected": {"exit_code": 0, "conflict_target": ["customer_name"], "needs_confirmation_min": 3},
            "status": "draft",
            "note": "客户名称与公司名称都指向 customer_name，必须报冲突并全部要求确认",
        }
    )

    # ---- g09 类型不兼容：小数转整数 ----
    w(
        DATA / "g09_types.csv",
        "编号,数量\n"
        "1,2.7\n"
        "2,10.0\n"
        "3,abc\n",
    )
    w(
        DATA / "g09_config.json",
        json.dumps(
            {
                "target_fields": [{"name": "编号", "type": "string"}, {"name": "数量", "type": "integer"}],
                "mappings": {"编号": "编号", "数量": "数量"},
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    cases.append(
        {
            "id": "g09",
            "category": "type_conflict",
            "input": "data/g09_types.csv",
            "command": ["clean", "--config", "{fixtures}/g09_config.json", "--output", "{tmp}/out.csv", "--quarantine", "{tmp}/bad.csv"],
            "expected": {"exit_code": 4, "total": 3, "written": 1, "quarantined": 2},
            "status": "draft",
            "note": "2.7 被拒绝而不是截断成 2；10.0 是整数值可接受；abc 不是数字",
        }
    )

    # ---- g10 跨表关联 ----
    w(DATA / "g10_orders.csv", "订单号,城市,金额\nSO1,上海,100\nSO2,火星,200\nSO3,北京,300\n")
    w(
        DATA / "g10_config.json",
        json.dumps(
            {
                "fields": [{"name": "订单号"}, {"name": "城市"}],
                "rules": [
                    {"code": "FK-CITY", "rule_type": "foreign_key", "target_fields": ["城市"],
                     "config": {"ref_table": "cities", "ref_column": "name"}}
                ],
                "lookups": {"cities": ["上海", "北京", "广州"]},
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    cases.append(
        {
            "id": "g10",
            "category": "cross_table",
            "input": "data/g10_orders.csv",
            "command": ["validate", "--config", "{fixtures}/g10_config.json"],
            "expected": {"exit_code": 4, "failed": 1, "failing_row": 3},
            "status": "draft",
            "note": "「火星」不在城市表里；lookups 由配置注入，不查数据库",
        }
    )

    return cases


def main() -> int:
    if OUT.exists():
        import shutil

        shutil.rmtree(OUT)
    DATA.mkdir(parents=True, exist_ok=True)

    cases = build()

    # g07 的校验规则（单独落文件，供 case 引用）
    w(
        DATA / "g07_rules.json",
        json.dumps(
            {
                "fields": [{"name": "编号"}, {"name": "手机号"}, {"name": "邮箱"}],
                "rules": [
                    {"code": "REQ-ID", "rule_type": "required", "target_fields": ["编号"]},
                    {"code": "FMT-EMAIL", "rule_type": "regex", "target_fields": ["邮箱"],
                     "config": {"pattern": "^[^@\\s]+@[^@\\s]+\\.[A-Za-z]{2,}$"}},
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
    )

    (OUT / "cases.json").write_text(
        json.dumps(
            {
                "version": 1,
                "generated_by": "tools/build_golden.py",
                "ground_truth_source": "engineer_inferred",
                "review_required": True,
                "cases": cases,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    (OUT / "README.md").write_text(
        """# Golden Dataset

10 类脏数据的回归基线。

## 重要：预期值尚未人工复核

`cases.json` 里每个用例的 `status` 初始为 `draft`，`ground_truth_source` 是
`engineer_inferred`——**这些预期值是按规则推演出来的，不是人逐条确认的**。

- `draft`：只能当回归基线（改动前后结果是否一致）
- `confirmed`：人工逐条核对过，才能作为"通过率"对外汇报

复核方式：打开对应 `data/` 下的文件，手动跑一遍命令，确认 `expected` 里的数字合理，
然后把 `status` 改成 `confirmed` 并填 `reviewed_by` / `reviewed_at`。

## 用例

| ID | 类别 | 考察点 |
|---|---|---|
| g01 | Excel 脏数据 | 表头不在第 1 行、全空行、首尾空格 |
| g02 | CSV 编码 | GBK 自动探测 |
| g03 | 重复数据 | 按键去重保留首次出现 |
| g04 | 空值 | profile 的空值统计口径 |
| g05 | 日期混合 | 多格式解析 + 非法日期隔离 |
| g06 | 金额混合 | 货币符号/千分位/会计负数/垃圾值 |
| g07 | 联系信息 | 手机号与邮箱格式校验 |
| g08 | 映射歧义 | 两个源列抢同一目标 |
| g09 | 类型不兼容 | 小数转整数必须拒绝而不是截断 |
| g10 | 跨表关联 | lookup 集合由外部注入 |

## 跑评测

```bash
python3 tools/run_golden.py
```
""",
        encoding="utf-8",
    )

    print(f"生成 {len(cases)} 个用例 → {OUT}")
    for c in cases:
        print(f"  {c['id']}  {c['category']:22} {c['status']}")
    print("\n注意：所有预期值为 engineer_inferred，需人工复核后才能作为通过率依据")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
