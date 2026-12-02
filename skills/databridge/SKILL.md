---
slug: databridge
name: databridge
displayName: DataBridge 数据清洗
displayName_en: DataBridge
version: 0.2.4
summary: 清洗 Excel 与 CSV 脏数据、去重、统一日期金额手机号格式、CSV/Excel/JSON/JSONL 互转、多表合并、按目标表结构做字段映射。纯命令行，不依赖大模型与数据库，输出可追溯。
description: Clean, transform, validate and prepare tabular data (Excel/CSV/JSON) for migration or import. Use when the user asks to clean a spreadsheet, fix dirty Excel or CSV data, remove duplicates, normalize dates/amounts/phone numbers, convert between CSV/Excel/JSON/JSONL, merge multiple files, map source columns to a target schema, or prepare CRM/ERP import files.
description_zh: 清洗 Excel 与 CSV 脏数据、按列去重、统一日期/金额/手机号格式、CSV/Excel/JSON/JSONL 互相转换、多表合并、按目标表结构做字段映射、生成可追溯的处理报告。纯命令行运行，不依赖大模型和数据库，同一输入永远得到同一输出。
description_en: Deterministic CLI for cleaning, converting, merging and mapping tabular data. No LLM, no database, reproducible output.
tags:
  - excel
  - csv
  - data-cleaning
  - data-migration
  - etl
  - 数据清洗
  - 表格处理
license: Apache-2.0
category: data
---

# DataBridge

确定性数据处理引擎。**不调用大模型**，同一输入永远得到同一输出，所有改动可追溯。

## 什么时候用

| 用户说 | 用哪个命令 |
|---|---|
| "这个 Excel 有什么问题" / "看看结构" | `inspect` |
| "统计一下这表的空值/重复" / "数据质量怎么样" | `profile` |
| "帮我清洗" / "去掉重复行" / "规范下日期和金额" | `clean` |
| "CSV 转 JSON" / "Excel 转 CSV" / "存成 jsonl" | `convert` |
| "把这几张表合起来" / "多个分公司的表合并" | `merge` |
| "该进哪个字段" / "按目标表结构对应一下" | `map` |
| "检查数据有没有问题" / "哪些行不合规" | `validate` |
| "导进去的和源数据对得上吗" / "迁移后核对" | `reconcile` |
| "跑通整套流程" | 依次 `inspect → profile → clean → validate` |

## 核心原则

1. **先看再动。** 任何清洗/转换前先跑 `inspect`。不要凭列名猜类型。
2. **不臆造数据。** 缺列就说缺列，不要补默认值、不要"顺便修正"用户没要求的内容。
3. **隔离胜过删除。** 转换失败的行进 `--quarantine` 文件，不要静默丢弃。
4. **必须报告隔离。** 只要 `quarantined_records > 0`，就要告诉用户有多少行、为什么、在哪个文件。
5. **原始文件只读。** 永远不要用 `--output` 指向输入文件；工具会拒绝，但不要试探。
6. **不确定就问。** 用户没说清"保留还是删除重复"时，问，不要自己决定。

## 命令速查

> 读/写 Excel 需要 `pip install openpyxl`。只处理 CSV / JSON 时**零依赖**，纯标准库即可运行。

```bash
# 1. 看结构（只读，不修改）
python3 scripts/databridge.py inspect --input data.xlsx [--sheet 客户] [--count-rows]

# 2. 看质量（全量扫描，PII 自动脱敏）
python3 scripts/databridge.py profile --input data.xlsx [--output-json profile.json]

# 3. 清洗 —— 保守模式：只去空行 + trim + 可选去重，不改值
python3 scripts/databridge.py clean --input dirty.xlsx --output clean.csv

# 4. 清洗 —— 规范化模式：按推断类型统一格式，坏行隔离
python3 scripts/databridge.py clean --input dirty.xlsx --output clean.csv \
    --normalize --quarantine bad_rows.csv --report report.json

# 5. 清洗 —— 迁移模式：按目标 Schema + 映射 + 规则
python3 scripts/databridge.py clean --input legacy.csv --output ready.csv \
    --config mapping.json --quarantine bad.csv

# 6. 格式转换
python3 scripts/databridge.py convert --input data.csv --output data.json
python3 scripts/databridge.py convert --input data.xlsx --output data.jsonl --sheet 订单

# 7. 合并（按列名对齐，不按位置）
python3 scripts/databridge.py merge --inputs a.xlsx b.xlsx c.csv \
    --output merged.xlsx --add-source --dedupe

# 8. 字段映射建议（确定性算法，不用大模型）
python3 scripts/databridge.py map --input legacy.csv \
    --target-schema target.json --output mapping.json

# 9. 质量校验（8 类规则）
python3 scripts/databridge.py validate --input clean.csv \
    --config validate-rules.json --report validation.json

# 10. 两份数据核对（6 个维度）
python3 scripts/databridge.py reconcile \
    --expected source_clean.csv --actual 已导入系统导出.csv \
    --config reconcile.json --report diff.json
```

所有命令都支持：`--limit N`（试跑前 N 行）、`--overwrite`（允许覆盖输出）、`--quiet`（关掉进度日志）。

## 工作流

### A. 数据清洗（最常见）

1. `inspect` —— 看列名、类型、编码。**如果表头不是第一行，记下 `--header-row`。**
2. `profile` —— 找出空值率高的列、格式异常的列、疑似 PII 的列。
3. **先试跑**：加 `--limit 100` 跑一次 `clean --normalize --quarantine`，看隔离率。
4. 隔离率 > 10% 时**停下来**告诉用户：是类型推断错了，还是数据真的脏？
5. 正式跑全量，带 `--report`。
6. 汇报：读入多少行、写出多少行、隔离多少行、隔离的主要原因是哪些。

### B. 格式转换

1. `inspect` 确认表头和 sheet 名。
2. 直接 `convert`。输出格式由 `--output` 扩展名决定。
3. 如果用户要 JSON，问清是**数组**（`.json`）还是**每行一条**（`.jsonl`）——大数据/流式场景用 jsonl。

### C. 多文件合并

1. 逐个 `inspect`，确认列名是否一致（大小写、全半角、有无空格）。
2. `merge --on union`（默认，保留所有列）或 `--on intersect`（只保留共同列）。
3. 输出里的 `partial_columns` 会列出"只在部分文件出现"的列——**要把这个告诉用户**，它通常意味着不同系统的字段命名不一致。

### D. 迁移准备（按目标 Schema）

1. `inspect` 源文件，拿到源列名。
2. 准备目标结构 `target.json`（字段 + 类型 + **别名**）。**别名是必需的**——中文列名匹配英文
   目标字段全靠它，没有 aliases 的字段只能靠同名或拼音模糊匹配，基本匹配不上。
3. `map --target-schema target.json --output mapping.json` 拿到建议。
4. **必须让用户确认**：`needs_confirmation` 里的每一条都要看过。不要自己拍板。
5. 把确认过的映射整理成 `clean --config` 的配置（`mapping.json` 已给出骨架，
   未确认的放在 `_unconfirmed` 里）。
6. `clean --config` 跑，带 `--quarantine`。
7. `validate --config` 再验一遍。
8. 导入目标系统后，`reconcile --expected <清洗后> --actual <系统导出>` 核对。

### E. 核对（迁移后必做）

```bash
databridge reconcile --expected clean.csv --actual exported.csv --config reconcile.json
```

`reconcile.json` 要指定 `fields`、`natural_key`（怎么判断是同一行）、可选的 `amount_fields`。

结果看 `status`：`PASS` 或 `FAIL`。失败时看 `checks` 里哪一项红了，再看 `differences`
定位到具体自然键。退出码 4 表示有差异（不是运行失败）。

## 读结果

stdout 是一个 JSON 对象，关键字段：

```json
{
  "status": "success | failed",
  "statistics": {
    "total_records": 10000,
    "success_records": 9987,
    "quarantined_records": 13,
    "failed_records": 0
  },
  "artifacts": [{"kind": "cleaned", "path": "...", "bytes": 123, "sha256": "..."}],
  "warnings": ["..."],
  "error": {"code": "...", "message": "...", "hint": "..."}
}
```

向用户汇报时**至少要说**：总行数、成功行数、隔离行数、输出文件在哪。不要只贴 JSON。

### 退出码

| 码 | 含义 | 怎么处理 |
|---|---|---|
| 0 | 成功 | 正常汇报 |
| 2 | 参数或配置错 | 看 `error.hint` 修正 config |
| 3 | 输入文件错 | 检查路径/格式/编码 |
| 4 | 数据校验失败（有隔离行） | **不是运行失败**，数据部分有问题；读 `report.quarantine_samples` 解释原因 |
| 5 | 执行异常 | 加 `--debug` 重跑，把堆栈反馈给用户 |
| 6 | 用户中断 | 说明已处理的行不会写盘 |

## 红线

- 不要用 `--output` 覆盖输入文件（工具会拒绝，不要绕过）
- 不要在没有 `--quarantine` 的情况下跑 `--normalize`——隔离行会丢失
- 不要为了"让结果好看"而调整 `--on-lossy allow`（会静默截断小数）
- 不要在用户没同意时同时删除重复行和异常行
- `--escape-formulas` 会**改变单元格内容**（加 `'` 前缀），除非用户明确要求，否则不要开

## 详细参考

- `references/rules.md` —— 16 个转换算子的配置与示例
- `references/config-format.md` —— `clean` / `map` / `validate` / `reconcile` 的配置结构
- `references/troubleshooting.md` —— 常见报错与处理
