# DataBridge

确定性数据处理引擎 —— 给 **AI Agent** 用的 Excel / CSV 清洗与迁移工具。

> 不调用大模型，不连数据库，不需要部署。同一输入永远得到同一输出，每一处改动都可追溯。

[![CI](https://github.com/jonji886/databridge/actions/workflows/ci.yml/badge.svg)](https://github.com/jonji886/databridge/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)](pyproject.toml)

---

## 为什么不用大模型

数据清洗里最要命的不是「不会做」，而是**做了但你不知道它做了什么**。

让 LLM 去改一张 8000 行的客户表，它可能把「黑金」映射成 `PROSPECT`，也可能映射成 `BLACK_GOLD`——
两次运行结果不同，出了问题无法复现，也没法跟审计解释某一行为什么变了。

DataBridge 反着来：所有转换是**声明的**（配置文件里的算子），不是**推断的**。
所以它有这些性质：

- **可复现**：同一份输入 + 同一份配置 → 逐字节相同的输出
- **可追溯**：每个产物带 SHA-256，报告里写明每行为什么被隔离
- **可拒绝**：宁可报错也不静默改值（`2.7` 转整数直接拒绝，不截断成 `2`）

Agent 负责**理解你的意图并生成配置**，执行的永远是确定性代码。这个分工才是对的。

## 快速开始

```bash
git clone https://github.com/jonji886/databridge.git
cd databridge
pip install -e "./packages/databridge_core[readers,dev]"
```

只处理 CSV/JSON 可以不装任何依赖——上面的 `readers` extra 只是为了 Excel 和编码探测。

```bash
# 1. 先看结构，不做任何修改
python3 skills/databridge/scripts/databridge.py inspect --input 你的脏数据.xlsx

# 2. 看质量画像（手机号/邮箱会自动脱敏）
python3 skills/databridge/scripts/databridge.py profile --input 你的脏数据.xlsx

# 3. 清洗（保守模式：只去空行和首尾空格）
python3 skills/databridge/scripts/databridge.py clean \
    --input 你的脏数据.xlsx --output 干净.csv

# 4. 清洗（规范化 + 异常隔离，坏行进单独文件）
python3 skills/databridge/scripts/databridge.py clean \
    --input 你的脏数据.xlsx --output 干净.csv \
    --normalize --quarantine 坏行.csv
```

## 十个命令

| 命令 | 作用 | 典型场景 |
|---|---|---|
| `inspect` | 看结构、编码、类型推断、公式注入风险 | 「这文件有什么问题」 |
| `profile` | 逐列画像：空值率、唯一值、格式异常、PII | 「数据质量怎么样」 |
| `clean` | 去空行 / trim / 去重 / 类型规范化 / 异常隔离 | 「帮我清洗」 |
| `convert` | CSV ⇄ Excel ⇄ JSON ⇄ JSONL | 「转成 jsonl」 |
| `merge` | 多文件按列名对齐合并 | 「把各分公司的表合起来」 |
| `map` | 源列 → 目标字段的映射建议 + 冲突检测 | 「按目标表结构整理」 |
| `validate` | 8 类质量规则校验 | 「检查有没有脏数据」 |
| `reconcile` | 两份数据 6 维度核对 | 「迁移前后对得上吗」 |
| `run` | 按配置文件跑完整流水线 | 「整套流程跑一遍」 |
| `resume` | 从上次中断处续跑 | 「第 3 步失败了，修好了继续」 |

所有命令输出 JSON 到 stdout，进度和错误到 stderr，退出码可用于脚本判断。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功 |
| 2 | 参数或配置错误 |
| 3 | 输入文件错误（不存在、格式不支持、被加密） |
| 4 | 跑完了，但有隔离行或校验发现——**数据不干净，不是程序失败** |
| 5 | 执行异常 |
| 6 | 用户中断 |

`4` 是最容易被误判的：流水线遇到 `4` 会继续往下跑，最后整体返回 `4`。

## 在 Agent 里用

这个仓库同时是一个 **Agent Skill**。目录 `skills/databridge/` 符合 Agent Skills 规范，
已发布到 [SkillHub](https://skillhub.cn)：

```bash
skillhub install databridge --namespace user_c864635a
```

`SKILL.md` 是给 Agent 看的说明书：什么时候该用哪个命令、四个典型工作流怎么走、
哪些情况**必须让用户确认而不能自己拍板**。

## 结构

```
packages/databridge_core/     零第三方依赖的内核，可独立 pip install
  src/databridge_core/
    parsing/                  统一读取（CSV/Excel/JSON/JSONL）、编码探测、ZIP 炸弹防护
    transform/                16 个转换算子
    expression/               沙箱表达式求值（禁 import、禁属性穿透）
    mapping/                  字段映射评分与冲突检测
    profiling/                列画像统计
    validation/               8 类质量规则
    reconciliation/           6 维度核对
    security/                 PII 脱敏、公式注入检测、路径校验
    schemas/                  5 个 JSON Schema

skills/databridge/            Agent Skill（SKILL.md + CLI + references）
  scripts/databridge.py       命令行入口，只做参数解析与编排
  references/                 算子清单、配置格式、故障排查

tests/fixtures/golden/        10 类脏数据的回归基线（已人工复核）
tools/                        构建发布包、格式校验、干净环境验收、跑 Golden Dataset
```

内核和 Skill 分开是刻意的：内核可以被任何 Python 程序直接调用，Skill 只是它的一种
使用方式。企业版 Web 平台用的是同一份内核。

## 测试

```bash
# 内核：221 个用例，不需要任何第三方库
PYTHONPATH=packages/databridge_core/src pytest packages/databridge_core/tests

# CLI：51 个集成用例，真跑子进程，不 mock
pytest skills/databridge/tests

# 回归基线：10 类脏数据
python3 tools/run_golden.py

# 发布包：在干净 venv 里验收（需要 uv）
python3 tools/build_skill_dist.py && python3 tools/verify_dist.py
```

CI 在 Python 3.11 和 3.12 上跑全部四类检查，并额外验证发布包在**没有任何第三方依赖**
的环境里能运行。最后这条不是形式主义——开发环境里的 `.pth` 掩盖过一个真实的路径 bug，
只有干净环境才暴露。

## 已知限制

- **JSONL 字段集合只探测前 500 行**，之后出现的新字段会被静默丢弃
- 跨币种数据只剥离币种符号，不做汇率换算，也没有币种列
- 日期歧义格式（`15/03/2024`）按 日/月/年 解析，源系统若是月/日/年会整体错位
- Excel 只读 `.xlsx`，不支持 `.xls` 和 `.xlsb`

## 许可证

[Apache-2.0](LICENSE)
