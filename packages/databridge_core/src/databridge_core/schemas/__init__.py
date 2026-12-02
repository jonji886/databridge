"""配置 Schema 与校验。

schema 文件放在 ``definitions/``，随 core 包分发。
``validate_config`` 在配置进入确定性引擎之前挡一道，错误定位到 JSON 路径。
"""

from __future__ import annotations

from .validator import SCHEMA_DIR, load_schema, validate_config, validate_instance

SCHEMAS = {
    "clean": "transform.schema.json",
    "transform": "transform.schema.json",
    "validate": "validation.schema.json",
    "validation": "validation.schema.json",
    "map": "mapping.schema.json",
    "mapping": "mapping.schema.json",
    "reconcile": "reconcile.schema.json",
    "run": "run-manifest.schema.json",
    "result": "result.schema.json",
}

__all__ = ["SCHEMA_DIR", "SCHEMAS", "load_schema", "validate_instance", "validate_config"]
