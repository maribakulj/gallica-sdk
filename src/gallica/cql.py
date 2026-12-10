"""Help to write CQL queries."""

from __future__ import annotations


def cql_quote(value: str) -> str:
    """``value`` as a CQL string, between quotes, its own quotes escaped.

    ``f"dc.title all {cql_quote(title)}"`` stays a valid query, and the same query,
    whatever ``title`` holds. The words are then searched as the service does it: it
    ignores case, accents and punctuation.
    """
    if not isinstance(value, str):
        raise TypeError(f"value must be a string, not {type(value).__name__}")
    if not value.strip():
        raise ValueError("value must not be empty")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
