"""领域异常树。

与传输层异常（HTTP 状态码、错误响应体）严格分离：core 只描述"发生了什么"，
由调用方决定映射成 HTTP 4xx/5xx 还是 CLI 退出码。

分类原则：

- ``DataRowError`` 及其子类：**单行数据**的问题。调用方应捕获并隔离该行，
  继续处理后续行，计入 ``quarantined_records``。
- ``ConfigError`` 及其子类：**配置/规则**的问题。整批任务无法继续，
  应直接失败并返回可执行的修复建议。
- ``InputError`` 及其子类：**输入文件**的问题。整批任务无法开始。
- ``SecurityError``：违反安全策略（路径穿越、恶意文件、注入）。
"""

from __future__ import annotations

from typing import Any


class DataBridgeError(Exception):
    """所有 core 异常的基类。

    ``code`` 是稳定的机器可读标识，用于 CLI 退出码与 JSON 输出的 ``error.code``；
    ``hint`` 是给用户的**可执行**修复建议，不含堆栈信息，也不含原始敏感数据。
    """

    code: str = "DATABRIDGE_ERROR"
    exit_code: int = 5

    def __init__(
        self,
        message: str,
        *,
        hint: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.hint:
            payload["hint"] = self.hint
        if self.details:
            payload["details"] = self.details
        return payload

    def __str__(self) -> str:
        return self.message


# --------------------------------------------------------------------------- #
# 数据行级：可隔离，不中断整批
# --------------------------------------------------------------------------- #
class DataRowError(DataBridgeError):
    """单行数据处理失败，应被隔离到 quarantine 而不是让整批失败。"""

    code = "DATA_ROW_ERROR"
    exit_code = 4


class TransformError(DataRowError):
    """值转换失败（无法解析日期/数字/布尔、超出长度、枚举未映射等）。"""

    code = "TRANSFORM_FAILED"


class CoercionError(TransformError):
    """类型强制转换失败（严格模式下的布尔/整数/金额）。"""

    code = "COERCION_FAILED"


class LossyConversionError(CoercionError):
    """转换会丢失精度（如 2.7 → 2），且未显式允许有损转换。"""

    code = "LOSSY_CONVERSION"


class ValidationFailure(DataRowError):
    """数据未通过质量规则。通常由 runner 汇总，不直接抛出。"""

    code = "VALIDATION_FAILED"


# --------------------------------------------------------------------------- #
# 配置级：整批中止
# --------------------------------------------------------------------------- #
class ConfigError(DataBridgeError):
    """配置或规则定义非法。整批任务不应开始。"""

    code = "CONFIG_ERROR"
    exit_code = 2


class RuleConfigError(ConfigError):
    """规则配置非法（未知算子、缺参数、正则非法、字段不存在）。"""

    code = "RULE_CONFIG_INVALID"


class SandboxError(ConfigError):
    """表达式未通过安全沙箱校验。"""

    code = "EXPRESSION_REJECTED"


class SchemaValidationError(ConfigError):
    """AI 生成或用户提供的 JSON 配置未通过 Schema 校验。"""

    code = "SCHEMA_INVALID"


# --------------------------------------------------------------------------- #
# 输入级：整批中止
# --------------------------------------------------------------------------- #
class InputError(DataBridgeError):
    """输入文件不可用（不存在、格式不支持、编码无法识别、空文件）。"""

    code = "INPUT_ERROR"
    exit_code = 3


class UnsupportedFormatError(InputError):
    code = "UNSUPPORTED_FORMAT"


class EmptyInputError(InputError):
    code = "EMPTY_INPUT"


class EncodingError(InputError):
    code = "ENCODING_UNDETECTABLE"


# --------------------------------------------------------------------------- #
# 安全级
# --------------------------------------------------------------------------- #
class SecurityError(DataBridgeError):
    """违反安全策略。整批中止，且不得回显原始数据。"""

    code = "SECURITY_VIOLATION"
    exit_code = 3


class UnsafePathError(SecurityError):
    code = "UNSAFE_PATH"


class UnsafeArchiveError(SecurityError):
    code = "UNSAFE_ARCHIVE"


class FileTooLargeError(SecurityError):
    code = "FILE_TOO_LARGE"


__all__ = [
    "DataBridgeError",
    "DataRowError",
    "TransformError",
    "CoercionError",
    "LossyConversionError",
    "ValidationFailure",
    "ConfigError",
    "RuleConfigError",
    "SandboxError",
    "SchemaValidationError",
    "InputError",
    "UnsupportedFormatError",
    "EmptyInputError",
    "EncodingError",
    "SecurityError",
    "UnsafePathError",
    "UnsafeArchiveError",
    "FileTooLargeError",
]
