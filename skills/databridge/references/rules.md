# 转换算子参考

每条规则形如：

```json
{"rule_type": "算子名", "config": {...}}
```

规则挂在**目标字段**上，按数组顺序依次执行，前一条的输出是后一条的输入。

```json
{
  "rules": {
    "credit_limit": [
      {"rule_type": "regex_replace", "config": {"pattern": "USD|CNY", "replacement": ""}},
      {"rule_type": "currency_parse", "config": {"quantize": "0.01"}}
    ]
  }
}
```

## 通用约定

- 空值（`null` / `""`）大多原样传给下一步，由 `default` 或字段类型处理
- 算子抛错 → 该行进隔离文件，`__errors__` 列写明原因
- 所有算子都是确定性的：无随机、无时间依赖

---

## 文本类

### trim
去首尾空格。无配置。

| 输入 | 输出 |
|---|---|
| `"  甲公司  "` | `"甲公司"` |
| `123` | `123`（非字符串原样返回） |

### lower / upper
转小写 / 大写。无配置。非字符串原样返回。

### regex_replace
正则替换。

```json
{"pattern": "\\s+", "replacement": ""}
```

| 配置 | 输入 | 输出 |
|---|---|---|
| `\s+` → `""` | `"a  b"` | `"ab"` |
| `(\d{3})\d+` → `\1***` | `"13800001111"` | `"138***"` |

⚠️ 正则非法会在配置校验阶段报错（退出码 2），不会等到执行。

### default
空值填充。

```json
{"value": "N/A"}
```

| 输入 | 输出 |
|---|---|
| `""` | `"N/A"` |
| `"有值"` | `"有值"` |

### normalize_code
编码标准化：抽数字 → 去前导零 → 补零到指定宽度 → 加前缀。

```json
{"prefix": "C", "width": 6}
```

| 输入 | 输出 |
|---|---|
| `"c-12"` | `"C000012"` |
| `"CUST000031"` | `"C000031"` |

`width` 必须在 1–20 之间。

---

## 枚举类

### enum_map
值映射。未命中的处理由 `on_unknown` 决定。

```json
{
  "mapping": {"KA": "KEY_ACCOUNT", "VIP": "VIP"},
  "case_insensitive": true,
  "default": "STANDARD",
  "on_unknown": "keep"
}
```

| 输入 | 输出 | 说明 |
|---|---|---|
| `"ka"` | `"KEY_ACCOUNT"` | `case_insensitive` 生效 |
| `"黑金"` | `"STANDARD"` | 有 `default` 时用默认值 |
| `"黑金"` | `"黑金"` | 无 `default` + `on_unknown=keep` |
| `"黑金"` | **报错** | `on_unknown=error` |

优先级：大小写不敏感命中 → 精确命中 → `default` → `on_unknown` 策略。

---

## 数值类

### number_parse
通用数字解析。支持千分位、百分比、中文数量单位（万/千/亿/k/m/b）。

```json
{"quantize": "0.01", "percent": false, "default": null}
```

| 输入 | 配置 | 输出 |
|---|---|---|
| `"1,234.5"` | 默认 | `1234.50` |
| `"12%"` | 默认 | `0.12`（百分号自动除以 100） |
| `"12"` | `{"percent": true}` | `0.12`（无百分号也除以 100） |
| `"12.5万"` | 默认 | `125000.00` |
| `"abc"` | 默认 | **报错**，进隔离 |

### currency_parse
金额解析，比 `number_parse` 多认货币符号与会计负数格式。

```json
{"quantize": "0.01", "default": null}
```

| 输入 | 输出 |
|---|---|
| `"USD 1,000.00"` | `1000.00` |
| `"¥12,345.67"` | `12345.67` |
| `"(1,200.00)"` | `-1200.00`（会计负数） |
| `"-100"` | `-100.00` |

### boolean_parse
严格布尔解析。**不会把任意非空字符串当 true。**

```json
{"strict": false}
```

| 输入 | 输出 |
|---|---|
| `"true"` / `"1"` / `"yes"` / `"y"` / `"是"` | `true` |
| `"false"` / `"0"` / `"no"` / `"n"` / `"否"` | `false` |
| `"有"` / `"无"` | `true` / `false`（仅 `strict: false`） |
| `"maybe"` / `"2"` / `"待定"` | **报错**，进隔离 |

`strict: true` 时不认「有/无」。

---

## 日期类

### date_parse
多格式日期解析，输出 `date` 或 `datetime`。

```json
{"formats": ["%Y/%m/%d"], "as_datetime": false, "allow_unix_timestamp": false}
```

| 输入 | 输出 |
|---|---|
| `"2024/02/03"` | `2024-02-03` |
| `"2024-13-45"` | **报错**，进隔离 |
| `"1380000111"` | 默认当时间戳 → `2013-09-24`；`allow_unix_timestamp: false` 时报错 |

⚠️ **10 位纯数字编号会被当 Unix 时间戳**。编号列务必设 `allow_unix_timestamp: false`。

---

## 联系方式

### phone_normalize
去空格/横线/括号，去国际前缀。

| 输入 | 输出 |
|---|---|
| `"+86 138-0000-1111"` | `"13800001111"` |
| `"008613800001111"` | `"13800001111"` |
| `"8613800001111"` | `"13800001111"` |

只做格式清洗，**不校验号码是否真实存在**。

---

## 组合类

### multi_value_split
拆分多值字段。

```json
{"separator": "|", "join": " / ", "index": 1}
```

| 配置 | 输入 | 输出 |
|---|---|---|
| `join=" / "` | `"红\|M\|棉"` | `"红 / M / 棉"` |
| `index=1` | `"红\|M"` | `"M"` |
| `index=9` | `"红\|M"` | `null`（越界） |

同时给 `index` 和 `join` 时 `index` 优先。

### concat
从整行取值拼接。

```json
{"fields": ["省", "市"], "separator": "-"}
```

行数据 `{"省": "上海", "市": "上海市"}` → `"上海-上海市"`。空值自动跳过。

### lookup
关联查表。表数据由调用方注入（`TransformContext.lookups`），CLI 目前未开放外部表注入，此算子主要用于 Workbench。

```json
{"dataset": "ds", "key_field": "code", "value_field": "tier", "fallback": "UNKNOWN"}
```

### expression
受控表达式。**AST 白名单沙箱**，不是完整 Python。

```json
{"expr": "upper(strip(value)) + '_' + digits(value)"}
```

可用函数：`len upper lower strip replace split int int_strict float str Decimal abs min max round coalesce regex_extract datefmt digits norm_code phone_norm to_bool to_bool_strict percent zfill concat`

不允许：属性访问（`x.y`）、下标（`x[0]`）、推导式、lambda、赋值、`import`、`eval`、`exec`。

⚠️ `int()` 保持历史语义（`int("2.7") == 2`，截断）。要严格报错用 `int_strict()`。
