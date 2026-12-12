"""Small stdlib JSON Schema (Draft 2020-12) checker for the capability-profile schemas.

It covers only the keywords those schemas use. An unsupported keyword raises
instead of passing silently, so a schema edit cannot quietly weaken validation.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

SCHEMAS_DIR = Path(__file__).resolve().parent / "schemas"

_ANNOTATIONS = frozenset({"$schema", "$id", "$comment", "title", "description", "format", "default", "examples"})
_SUPPORTED = _ANNOTATIONS | frozenset({
    "type", "enum", "const", "properties", "required", "additionalProperties", "items",
    "minItems", "minLength", "pattern", "minimum", "if", "then", "else", "allOf", "not",
    "propertyNames",
})


def load_schema(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS_DIR / name).read_text(encoding="utf-8"))


def _is_type(value: Any, type_name: str) -> bool:
    if type_name == "null":
        return value is None
    if type_name == "boolean":
        return type(value) is bool
    if type_name == "integer":
        return type(value) is int or (type(value) is float and value.is_integer())
    if type_name == "number":
        return type(value) in (int, float)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "object":
        return isinstance(value, dict)
    raise NotImplementedError(f"unsupported JSON Schema type {type_name!r}")


def _json_equal(left: Any, right: Any) -> bool:
    """JSON equality: booleans never equal numbers."""
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    return left == right


def schema_errors(value: Any, schema: Any, path: str = "") -> list[str]:
    """Return one message per violation, each prefixed with a JSON pointer."""
    if schema is True:
        return []
    if schema is False:
        return [f"{path or '/'}: not allowed"]
    unknown = set(schema) - _SUPPORTED
    if unknown:
        raise NotImplementedError(f"unsupported JSON Schema keyword(s) {sorted(unknown)} at {path or '/'}")

    where = path or "/"
    errors: list[str] = []

    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(value, t) for t in types):
            return [f"{where}: expected type {' or '.join(types)}"]
    if "const" in schema and not _json_equal(value, schema["const"]):
        errors.append(f"{where}: expected {json.dumps(schema['const'])}")
    if "enum" in schema and not any(_json_equal(value, option) for option in schema["enum"]):
        errors.append(f"{where}: expected one of {json.dumps(schema['enum'])}")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{where}: shorter than {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{where}: does not match pattern {schema['pattern']!r}")
    if type(value) in (int, float) and "minimum" in schema and value < schema["minimum"]:
        errors.append(f"{where}: less than {schema['minimum']}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{where}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for idx, item in enumerate(value):
                errors.extend(schema_errors(item, schema["items"], f"{path}/{idx}"))

    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}/{key}: required")
        for key, item in value.items():
            if key in props:
                errors.extend(schema_errors(item, props[key], f"{path}/{key}"))
            elif "additionalProperties" in schema:
                errors.extend(schema_errors(item, schema["additionalProperties"], f"{path}/{key}"))
        if "propertyNames" in schema:
            for key in value:
                errors.extend(schema_errors(key, schema["propertyNames"], f"{path}/{key}(name)"))

    for sub in schema.get("allOf", []):
        errors.extend(schema_errors(value, sub, path))
    if "not" in schema and not schema_errors(value, schema["not"], path):
        errors.append(f"{where}: matches a disallowed schema")
    if "if" in schema:
        if not schema_errors(value, schema["if"], path):
            if "then" in schema:
                errors.extend(schema_errors(value, schema["then"], path))
        elif "else" in schema:
            errors.extend(schema_errors(value, schema["else"], path))
    return errors
