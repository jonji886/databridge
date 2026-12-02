# `--config` 格式

`clean --config config.json` 让你按**目标表结构**整理数据，等价于一次迁移演练。

不加 `--config` 时不用看这个文件。

## 完整结构

```json
{
  "target_fields": [
    {"name": "customer_code", "type": "string", "required": true, "max_length": 40},
    {"name": "customer_name", "type": "string", "required": true, "max_length": 200},
    {"name": "credit_limit", "type": "decimal", "scale": 2},
    {"name": "is_active", "type": "boolean"},
    {"name": "created_date", "type": "date"},
    {"name": "phone", "type": "phone", "pii": true}
  ],
  "mappings": {
    "customer_code": "客户编号",
    "customer_name": "客户名称",
    "credit_limit": "信用额度",
    "is_active": "是否有效",
    "created_date": "创建日期",
    "phone": "联系电话"
  },
  "rules": {
    "credit_limit": [
      {"rule_type": "currency_parse", "config": {"quantize": "0.01"}}
    ],
    "created_date": [
      {"rule_type": "date_parse", "config": {"allow_unix_timestamp": false}}
    ]
  },
  "on_lossy": "error"
}
```

## 字段说明

### target_fields（必填）

| 键 | 类型 | 说明 |
|---|---|---|
| `name` | string | 目标字段名，必须唯一 |
| `type` | string | `string` / `integer` / `decimal` / `date` / `datetime` / `boolean` / `phone` / `email` |
| `required` | bool | 只影响 `map` 阶段的覆盖率提示，`clean` 不强制 |
| `max_length` | int | 仅 `string` 类生效，超长即报错 |
| `scale` | int | 仅 `decimal` 生效，默认 2 |
| `enum` | array | 允许值集合，用于建议命中加成 |
| `pii` | bool | 标记为敏感字段 |

### mappings（必填）

`目标字段名 → 源列名`。目标字段必须在 `target_fields` 里声明，否则报错。

源列名必须与 `inspect` 显示的表头**完全一致**（含空格）。表头有重复时工具会自动加后缀（`客户名称`、`客户名称_2`），以 `inspect` 的输出为准。

### rules（可选）

`目标字段名 → 规则数组`。算子清单见 `rules.md`。

### on_lossy（可选）

| 值 | 行为 |
|---|---|
| `"error"`（默认） | 有损转换（如 2.7 → 整数）触发报错，该行进隔离 |
| `"warn"` | 允许转换，在 `warnings` 里记录 |
| `"allow"` | 允许转换，静默 |

**不要为了让任务"跑通"改成 allow。** 那会把数据问题藏起来。

### legacy_bool（可选）

设为 `true` 时，布尔转换复刻旧系统的 `bool(value)` 行为（`"false"` → `true`）。
**这是错的**，只在必须与历史批次结果对齐时使用。

## 最小示例

只有两列、不需要转换规则时：

```json
{
  "target_fields": [
    {"name": "code", "type": "string"},
    {"name": "amount", "type": "decimal"}
  ],
  "mappings": {"code": "编号", "amount": "金额"}
}
```

## 从源文件生成 config

1. 跑 `inspect --input legacy.csv`，拿到 `table.headers` 和 `columns[].name`
2. 目标字段按你的系统表结构写
3. 映射按语义对应，**不确定的先留空，让用户确认**
4. 类型不一致时（源 `string` → 目标 `decimal`）加对应规则，否则整列会被隔离

## 常见配置错误

| 报错 | 原因 | 修法 |
|---|---|---|
| `mappings 里的目标字段不存在` | `mappings` 的 key 拼错或没在 `target_fields` 里声明 | 保持两者一致 |
| `rules 引用了不存在的目标字段` | 同上 | — |
| `配置里缺少 target_fields` | 只写了 mappings | 补上字段定义 |
| `concat 引用了不存在的字段` | `rules` 里 `fields` 用了源列以外的名字 | 用 `inspect` 显示的列名 |
| 整列被隔离 | 源类型和目标类型差太远且没配规则 | 加 `regex_replace` + `currency_parse` 之类 |

---

# 其他命令的配置

三个命令的配置**结构不同**，不要混用。直接复制示例改。

## `map --target-schema`：目标结构

```json
{
  "target_fields": [
    {"name": "customer_code", "type": "string", "required": true, "max_length": 40,
     "aliases": ["客户编号", "客户编码", "客户号"]},
    {"name": "phone", "type": "phone", "pii": true, "aliases": ["手机号", "联系电话"]}
  ],
  "synonyms": {"customer_code": ["客户ID"]}
}
```

**`aliases` 是必需的。** 中文列名匹配英文目标字段全靠它。没有别名的字段只能靠同名
或拼音模糊匹配，实际匹配不上——这是确定性算法的固有限制，不是 bug。

`synonyms` 是全局补充，作用同 aliases，可省略。

输出 `--output mapping.json` 给出可直接用于 `clean --config` 的骨架，未确认的映射
放在 `_unconfirmed` 里。

## `validate --config`：质量规则

```json
{
  "fields": [{"name": "客户编号"}, {"name": "信用额度", "type": "decimal"}],
  "rules": [
    {"code": "REQ-CODE", "rule_type": "required", "target_fields": ["客户编号"]},
    {"code": "UNQ-CODE", "rule_type": "unique", "target_fields": ["客户编号"]},
    {"code": "FMT-PHONE", "rule_type": "regex", "target_fields": ["联系电话"],
     "config": {"pattern": "1[3-9]\\d{9}"}},
    {"code": "RNG-AMT", "rule_type": "range", "target_fields": ["信用额度"],
     "config": {"min": 0, "max": 1000000}},
    {"code": "ENUM-TIER", "rule_type": "enum", "target_fields": ["客户等级"],
     "config": {"allowed": ["KA", "VIP"]}, "severity": "WARNING"},
    {"code": "XFD-DATE", "rule_type": "cross_field", "target_fields": ["start", "end"],
     "config": {"expression": "datefmt(start) <= datefmt(end)"}},
    {"code": "FK-CITY", "rule_type": "foreign_key", "target_fields": ["city"],
     "config": {"ref_table": "cities", "ref_column": "name"}}
  ],
  "lookups": {"cities": ["上海", "北京", "广州"]}
}
```

8 类 `rule_type`：`required` / `unique` / `regex` / `range` / `enum` / `cross_field` /
`foreign_key`（或 `lookup`）/ `expression`。

| 字段 | 说明 |
|---|---|
| `severity` | `ERROR`（默认，该行隔离）或 `WARNING`（只记录不隔离） |
| `message_template` | 自定义失败消息 |
| `lookups` | `foreign_key` 用的取值集合。**没提供该集合时规则会被跳过**，不会全判失败 |

> **`lookups` 必须完整，否则会误杀。**
> 集合外的合法值会被判成 `foreign_key` 失败。上面示例只列了 3 个城市，
> 真实数据里出现「杭州」也会失败，而报错信息写的是「在 cities.name 中不存在」，
> 看起来像数据错了，实际是集合不全。
>
> 值域不封闭时（省份、行业、自由文本分类）不要用 `foreign_key`，
> 改用 `regex` 或 `enum` 的宽松白名单，只拦明显非法值。

`range` 用统一金额解析，所以 `¥1,000.00`、`USD 2,000.00` 都能比较，不是"不是数字"。

## `reconcile --config`：核对口径

```json
{
  "fields": [
    {"name": "客户编号", "type": "string"},
    {"name": "信用额度", "type": "decimal"}
  ],
  "natural_key": ["客户编号"],
  "amount_fields": ["信用额度"],
  "lookups": {"city": ["上海", "北京"]}
}
```

| 字段 | 必需 | 说明 |
|---|---|---|
| `fields` | ✅ | 参与核对的字段及类型 |
| `natural_key` | ✅ | 怎么判断两行是同一条记录，通常主键 |
| `amount_fields` | — | 要做汇总比对的金额列；不填则自动取所有 `decimal` 字段 |
| `lookups` | — | 引用完整性检查用的取值集合 |

**比对口径**：数值字段按 Decimal 比（`100` == `100.00`），其他字段按字符串比
（`00100` ≠ `100`，保留编码特征）。

同一份文件不能跟自己核对（会报配置错误）。
