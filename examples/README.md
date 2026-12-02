# 示例

## 文件

| 文件 | 说明 |
|---|---|
| `dirty_customers.csv` | 7 行脏数据：空行、重复行、7 位电话、非法日期 `2024-13-45`、`USD`/`¥` 混用金额、`黑金` 枚举外值 |
| `customers_part2.csv` | 列顺序不同、多一列 `城市`，用于演示 `merge` 的按名对齐 |
| `mapping-example.json` | 目标 Schema + 映射 + 转换规则，演示 `clean --config` |
| `generate_demo.py` | 生成 1 万行演示数据（不随仓库提交生成结果） |

## 案例 1：看结构

```bash
python3 skills/databridge/scripts/databridge.py inspect --input examples/dirty_customers.csv
```

会指出 9 列的类型推断、编码（utf-8-sig）、以及潜在风险。

## 案例 2：看数据质量

```bash
python3 skills/databridge/scripts/databridge.py profile \
    --input examples/dirty_customers.csv --output-json /tmp/profile.json
```

关键输出：

```json
{"total_rows": 7, "column_count": 9, "columns_with_nulls": 9,
 "columns_with_anomalies": 3, "pii_columns": ["联系电话", "电子邮箱"]}
```

3 列格式异常：联系电话 2 处（7 位号码、带国际前缀），信用额度 1 处（`USD 2,000.00`），创建日期 1 处（`2024-13-45`）。

## 案例 3：清洗（规范化 + 隔离）

```bash
python3 skills/databridge/scripts/databridge.py clean \
    --input examples/dirty_customers.csv \
    --output /tmp/clean.csv \
    --normalize \
    --quarantine /tmp/bad_rows.csv \
    --report /tmp/report.json
```

退出码 **4**（有隔离行，不是失败）。

- `¥1,000.00` → `1000`，`USD 2,000.00` → `2000`，`3,000.00` → `3000`
- `2024/02/03` → `2024-02-03`
- `2024-13-45` 的那行进 `/tmp/bad_rows.csv`，`__errors__` 列写着「无法解析日期」

## 案例 4：按目标结构转换

```bash
python3 skills/databridge/scripts/databridge.py clean \
    --input examples/dirty_customers.csv \
    --output /tmp/ready.csv \
    --config examples/mapping-example.json \
    --quarantine /tmp/ready_bad.csv
```

`KA` → `KEY_ACCOUNT`，`黑金` → `PROSPECT`，`ACTIVE` → `true`。

## 案例 5：格式转换

```bash
python3 skills/databridge/scripts/databridge.py convert \
    --input examples/customers_part2.csv --output /tmp/part2.jsonl
```

## 案例 6：合并两个不同结构的表

```bash
python3 skills/databridge/scripts/databridge.py merge \
    --inputs examples/dirty_customers.csv examples/customers_part2.csv \
    --output /tmp/merged.csv --add-source --dedupe
```

输出里 `partial_columns` 会列出 `手机`、`城市`、`信用额度` 等"只在部分文件出现"的列——这正是两份表结构不一致的证据。

## 案例 7：1 万行规模

```bash
python3 examples/generate_demo.py
python3 skills/databridge/scripts/databridge.py clean \
    --input examples/customers_10k.xlsx --output /tmp/clean_10k.csv \
    --normalize --quarantine /tmp/bad_10k.csv --report /tmp/report_10k.json
```

参考耗时（M 系列 Mac，含解析与写盘）：inspect 全量 3.9s，profile 3.8s，clean 4.3s。
