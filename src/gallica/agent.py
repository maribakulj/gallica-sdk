from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import TypedDict

from ._contracts import DECLARATIONS, CapabilityDeclaration, NumericBounds


class ParameterSpec(TypedDict, total=False):
    name: str
    type: str
    required: bool
    default: object
    description: str
    kind: str
    bounds: NumericBounds


class CapabilitySpec(TypedDict):
    id: str
    call: str
    description: str
    returns: str
    network_service: str
    parameters: tuple[ParameterSpec, ...]
    constraints: tuple[str, ...]


def _resolve_call(call: str) -> Callable[..., object]:
    # Lazy imports avoid client -> agent -> client import cycles.
    from .client import Gallica
    from .corpus import Corpus
    from .document import Document, Page
    from .periodical import Periodical

    classes = {
        "Gallica": Gallica,
        "Document": Document,
        "Page": Page,
        "Corpus": Corpus,
        "Periodical": Periodical,
    }
    class_name, method_name = call.split(".", 1)
    method: object = getattr(classes[class_name], method_name)
    if not callable(method):
        raise TypeError(f"capability target is not callable: {call}")
    return method


def _annotation(value: object) -> str:
    if value is inspect.Signature.empty:
        raise TypeError("capability signatures require annotations")
    # Future annotations are strings; do not evaluate arbitrary forward references.
    if isinstance(value, str):
        return "datetime.date" if value == "date" else value
    return inspect.formatannotation(value)


def _signature_parameters(
    signature: inspect.Signature,
    descriptions: dict[str, str],
    bounds: dict[str, NumericBounds],
) -> tuple[ParameterSpec, ...]:
    parameters: list[ParameterSpec] = []
    for parameter in signature.parameters.values():
        if parameter.name in {"self", "cls"}:
            continue
        required = parameter.default is inspect.Parameter.empty
        spec: ParameterSpec = {
            "name": parameter.name,
            "type": _annotation(parameter.annotation),
            "required": required,
            "kind": parameter.kind.name,
        }
        if not required:
            spec["default"] = parameter.default
        if parameter.name in descriptions:
            spec["description"] = descriptions[parameter.name]
        if parameter.name in bounds:
            spec["bounds"] = bounds[parameter.name].copy()
        parameters.append(spec)
    if (set(descriptions) | set(bounds)) - {item["name"] for item in parameters}:
        raise ValueError("capability parameter metadata references an unknown parameter")
    return tuple(parameters)


def _capability(declaration: CapabilityDeclaration) -> CapabilitySpec:
    signature = inspect.signature(_resolve_call(declaration["call"]))
    return {
        "id": declaration["id"],
        "call": declaration["call"],
        "description": declaration["description"],
        "returns": _annotation(signature.return_annotation),
        "network_service": declaration["network_service"],
        "parameters": _signature_parameters(
            signature, declaration["parameter_descriptions"], declaration.get("numeric_bounds", {})
        ),
        "constraints": declaration["constraints"],
    }


def capabilities() -> tuple[CapabilitySpec, ...]:
    """Describe registered operations using their actual Python signatures."""
    return tuple(_capability(declaration) for declaration in DECLARATIONS)
