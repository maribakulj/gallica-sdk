"""JSON form of the SDK's results and its JSON Schema (2020-12), from the dataclasses
themselves (roadmap G; ADR 0005: no pydantic).

:func:`to_json` is the one conversion of a result to JSON (the command line uses it);
:func:`type_schema` describes what it produces, read from the type hints of the
dataclasses, so the schema cannot drift from the code: the tests validate real
outputs against it with ``jsonschema``.

Rules of the JSON form:

- a dataclass becomes an object of its fields; ``raw_xml``, ``raw_json`` and ``raw``
  (the responses as received) only with ``raw=True``; bytes (``raw_content``) never;
- a :class:`~gallica.models.DublinCoreRecord` becomes ``{"ark", "fields"}``;
- tuples and lists become arrays, mappings objects, enums their value, dates ISO 8601.
"""

from __future__ import annotations

import dataclasses
import datetime as _datetime
import enum
import types
import typing
from collections.abc import Iterable, Mapping
from pathlib import PurePath
from typing import Any

from .models import DublinCoreRecord, SearchResults

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
#: The responses as received: in the JSON form only on request (``--raw``).
RAW_FIELDS = frozenset({"raw_xml", "raw_json", "raw"})
#: Never in the JSON form: bytes have no faithful JSON form, and ``raw_content`` is
#: the byte-exact copy of ``raw_xml``, which the raw form gives.
BYTES_FIELDS = frozenset({"raw_content"})
#: Fields that repeat another field of the same result.
DUPLICATES: Mapping[type, frozenset[str]] = types.MappingProxyType(
    {SearchResults: frozenset({"records"})}
)


def _skipped(cls: type, *, raw: bool) -> frozenset[str]:
    skipped = DUPLICATES.get(cls, frozenset()) | BYTES_FIELDS
    return skipped if raw else skipped | RAW_FIELDS


def to_json(value: object, *, raw: bool = False) -> object:
    """The JSON form of a result (see the module rules)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        if isinstance(value, DublinCoreRecord):
            return value.as_dict()
        skipped = _skipped(type(value), raw=raw)
        return {
            item.name: to_json(getattr(value, item.name), raw=raw)
            for item in dataclasses.fields(value)
            if item.name not in skipped
        }
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): to_json(item, raw=raw) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [to_json(item, raw=raw) for item in value]
    if isinstance(value, (_datetime.date, _datetime.datetime)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


_DUBLIN_CORE = {
    "type": "object",
    "required": ["ark", "fields"],
    "properties": {
        "ark": {"type": ["string", "null"]},
        "fields": {
            "type": "object",
            "additionalProperties": {"type": "array", "items": {"type": "string"}},
        },
    },
    "additionalProperties": False,
}


def type_schema(hint: object, defs: dict[str, Any]) -> dict[str, Any]:
    """The schema of the JSON form of a value of type ``hint``; dataclasses are put
    in ``defs`` (by class name) and referenced."""
    if hint is typing.Any or hint is object:
        return {}
    if hint is type(None):
        return {"type": "null"}
    if hint is bool:
        return {"type": "boolean"}
    if hint is int:
        return {"type": "integer"}
    if hint is float:
        return {"type": "number"}
    if hint is str or (isinstance(hint, type) and issubclass(hint, PurePath)):
        return {"type": "string"}
    if hint is _datetime.datetime:
        return {"type": "string", "format": "date-time"}
    if hint is _datetime.date:
        return {"type": "string", "format": "date"}
    if isinstance(hint, type) and issubclass(hint, enum.Enum):
        return {"enum": [member.value for member in hint]}
    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        if hint.__name__ not in defs:
            defs[hint.__name__] = {}  # reserve the name: recursive references
            defs[hint.__name__] = _dataclass_schema(hint, defs)
        return {"$ref": f"#/$defs/{hint.__name__}"}
    origin = typing.get_origin(hint)
    arguments = typing.get_args(hint)
    if origin is typing.Literal:
        return {"enum": list(arguments)}
    if origin in (typing.Union, types.UnionType):
        return {"anyOf": [type_schema(argument, defs) for argument in arguments]}
    if origin is tuple:
        if len(arguments) == 2 and arguments[1] is Ellipsis:
            return {"type": "array", "items": type_schema(arguments[0], defs)}
        items = [type_schema(argument, defs) for argument in arguments]
        return {"type": "array", "prefixItems": items, "items": False}
    if origin in (list, set, frozenset) or (
        isinstance(origin, type)
        and issubclass(origin, Iterable)
        and origin is not tuple
        and not issubclass(origin, Mapping)
    ):
        return {"type": "array", "items": type_schema(arguments[0], defs) if arguments else {}}
    if origin is dict or (isinstance(origin, type) and issubclass(origin, Mapping)):
        value = arguments[1] if len(arguments) == 2 else typing.Any
        return {"type": "object", "additionalProperties": type_schema(value, defs)}
    raise TypeError(f"no JSON schema for {hint!r}")


def _dataclass_schema(cls: type, defs: dict[str, Any]) -> dict[str, Any]:
    if cls is DublinCoreRecord:
        return dict(_DUBLIN_CORE)
    hints = typing.get_type_hints(cls)
    properties: dict[str, Any] = {}
    required: list[str] = []
    for item in dataclasses.fields(cls):
        if item.name in _skipped(cls, raw=True):
            continue
        properties[item.name] = type_schema(hints[item.name], defs)
        if item.name not in RAW_FIELDS:
            required.append(item.name)
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
    if cls.__doc__ and not cls.__doc__.startswith(f"{cls.__name__}("):
        schema["description"] = " ".join(cls.__doc__.split())
    return schema
