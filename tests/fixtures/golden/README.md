# Golden Dataset

10 类脏数据的回归基线。**已于 2026-12-02 人工复核确认。**

## 状态说明

`cases.json` 里 `ground_truth_source` 是 `human_reviewed`，10 条用例全部 `confirmed`，
复核记录在顶层 `review` 字段。

**5 项产品取舍已于 2026-12-02 全部裁定**，`review.open_questions` 为空，
裁定过程记录在 `review.resolved`。其中 g03、g07 的裁定改变了行为或示例，
预期值已相应更新并重新验证。

复核过程与逐条证据见同目录的 `review.html`。

## 用例

| ID | 类别 | 考察点 | 状态 |
|---|---|---|---|
| g01 | Excel 脏数据 | 表头不在第 1 行、全空行、首尾空格 | confirmed |
| g02 | CSV 编码 | GBK 自动探测 | confirmed |
| g03 | 重复数据 | 按键去重保留首次出现 + 值冲突告警 | confirmed |
| g04 | 空值 | profile 的空值统计口径 | confirmed |
| g05 | 日期混合 | 多格式解析 + 非法日期隔离（⚠ 歧义格式已接受风险） | confirmed |
| g06 | 金额混合 | 货币符号/千分位/会计负数/垃圾值（列数不符已修） | confirmed |
| g07 | 联系信息 | 手机号（宽松）+ 邮箱格式校验 | confirmed |
| g08 | 映射歧义 | 两个源列抢同一目标 | confirmed |
| g09 | 类型不兼容 | 小数转整数必须拒绝而不是截断 | confirmed |
| g10 | 跨表关联 | lookup 集合由外部注入 | confirmed |

## 跑评测

```bash
python3 tools/run_golden.py
```

全部通过时返回 0。这个脚本的用途是**回归**：改动之后看哪些用例的实际结果发生了偏移。

由于预期值已人工确认，通过率现在可以作为质量指标引用，但要注明数据集只有 10 条、
覆盖的是典型脏数据形态而非全部分布。

## 新增用例的要求

1. 数据文件放 `data/`，命名 `gNN_xxx.csv`（或 `.xlsx`）
2. 在 `cases.json` 加条目，`status` 必须是 `draft`
3. 跑一遍，把**实测值**填进 `expected`——不要凭推演填
4. 人工复核后才改 `confirmed`，并在 `review` 字段记一笔

第 3 步最容易出错。这个数据集第一版就是凭推演填的，结果 10 条里有 3 条推演错了
（`total_rows` 是否含表头、行号是数据序号还是文件行号、金额报错的文案）。
