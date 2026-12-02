"""极简 JSON Schema 校验器（零依赖）。

只实现本项目 schema 实际用到的关键字：
``type`` / ``required`` / ``properties`` / ``items`` / ``enum`` / ``minimum`` /
``maximum`` / ``minItems`` / ``additionalProperties``。

不追求与 draft-2020-12 完全兼容——如果需要完整校验，装 ``jsonschema`` 后
用官方 ``Draft202012Validator`` 跑同一份 schema 文件即可。

存在的意义：**在 AI 生成的配置进入确定性引擎之前挡一道**。配置错得越早发现，
用户看到的错误信息越准确。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..exceptions import SchemaValidationError

# schema 作为包内数据文件随 core 分发：databridge_core/schemas/definitions/
SCHEMA_DIR = Path(__file__).resolve().parent / "definitions"

_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _type_of(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    return type(value).__name__


def validate_instance(instance: Any, schema: Mapping[str, Any], path: str = "$") -> list[str]:
    """返回错误列表（空表示通过）。每条错误带 JSON 路径，便于定位。"""
    errors: list[str] = []

    expected_type = schema.get("type")
    if expected_type:
        checker = _TYPE_CHECKS.get(expected_type)
        if checker is not None and not checker(instance):
            errors.append(f"{path}: 期望 {expected_type}，实际是 {_type_of(instance)}")
            return errors  # 类型都不对，下面的检查没意义

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: 值 {instance!r} 不在允许范围 {schema['enum']}")

    if isinstance(instance, Mapping):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: 缺少必需字段 {key}")

        props = schema.get("properties") or {}
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                errors.extend(validate_instance(value, props[key], f"{path}.{key}"))
            elif additional is False:
                errors.append(f"{path}: 不允许的字段 {key}")

    if isinstance(instance, (list, tuple)):
        min_items = schema.get("minItems")
        if min_items is not None and len(instance) < min_items:
            errors.append(f"{path}: 至少需要 {min_items} 项，实际 {len(instance)} 项")
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(instance):
                errors.extend(validate_instance(item, item_schema, f"{path}[{i}]"))

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} 小于最小值 {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: {instance} 大于最大值 {schema['maximum']}")

    return errors


def load_schema(name: str) -> dict[str, Any]:
    """按文件名加载 schema（如 ``"validation.schema.json"``）。"""
    path = SCHEMA_DIR / name
    if not path.exists():
        raise SchemaValidationError(
            f"schema 文件缺失: {path}",
            hint="发布包不完整，重新构建（python3 tools/build_skill_dist.py）",
        )
    return json.loads(path.read_text(encoding="utf-8"))


def validate_config(config: Any, schema_name: str, *, context: str = "配置") -> None:
    """校验配置，不通过抛 ``SchemaValidationError``（退出码 2）。"""
    schema = load_schema(schema_name)
    errors = validate_instance(config, schema)
    if errors:
        head = errors[:5]
        more = f"（还有 {len(errors) - len(head)} 处）" if len(errors) > len(head) else ""
        raise SchemaValidationError(
            f"{context}不符合 {schema_name}：" + "；".join(head) + more,
            hint="对照 references/config-format.md 修正；路径 $ 表示配置根",
        )


__all__ = ["SCHEMA_DIR", "validate_instance", "load_schema", "validate_config"]
