"""JSON reading shared by the validators: anything unreadable is a ``ValueError``."""

from __future__ import annotations

import json


def _refuse(constant: str) -> object:
    raise ValueError(f"{constant} is not JSON")


def load_json(content: str | bytes) -> object:
    """``json.loads``, refusing ``NaN`` and ``Infinity`` (RFC 8259) and turning a
    document nested beyond Python's recursion limit into a ``ValueError``."""
    try:
        return json.loads(content, parse_constant=_refuse)
    except RecursionError:
        raise ValueError("JSON nested too deeply") from None
