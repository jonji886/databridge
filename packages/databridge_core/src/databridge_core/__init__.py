"""DataBridge Core —— 确定性数据处理内核。

设计边界（强制，由测试守住）：

- 不依赖 FastAPI / SQLAlchemy / PostgreSQL / pydantic
- 不读取全局配置，不创建目录，不在 import 时产生副作用
- 外部资源（文件、数据库查询结果、lookup 字典）通过参数注入
- 同一输入的输出必须完全相同（无随机、无时间戳、无环境依赖）

模块：
    exceptions   领域异常树
    types        输入输出 DTO
    transform    转换算子与受控表达式
    parsing      表格读取与类型推断
    mapping      字段映射评分
    profiling    列画像统计
    validation   质量校验
    reconciliation 核对
    reporting    报告渲染
    security     PII 脱敏与输入安全校验
"""

from __future__ import annotations

__version__ = "0.2.5"
ENGINE_VERSION = f"databridge-core/{__version__}"

__all__ = ["__version__", "ENGINE_VERSION"]
