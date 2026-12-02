"""规则链执行上下文。

``lookups`` 由调用方注入（数据库查询结果、另一个文件的索引、内存字典均可），
core 不主动访问任何存储。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .expression import CompiledExpression


@dataclass
class TransformContext:
    lookups: dict[str, dict[str, str]] = field(default_factory=dict)
    allowed_fields: set[str] = field(default_factory=set)
    expression_cache: dict[str, CompiledExpression] = field(default_factory=dict)
    # 日期解析是否接受 Unix 时间戳。默认 True 与既有 Workbench 行为一致；
    # 处理纯数字编号列时应由调用方显式关闭。
    allow_unix_timestamp: bool = True

    def expression(self, expr: str) -> CompiledExpression:
        if expr not in self.expression_cache:
            self.expression_cache[expr] = CompiledExpression(expr, self.allowed_fields | {"value"})
        return self.expression_cache[expr]


__all__ = ["TransformContext"]
