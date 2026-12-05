"""Argument checks shared by the public methods, run before any request."""

from __future__ import annotations

from datetime import date, datetime


def check_int(name: str, value: object, *, minimum: int = 1, maximum: int | None = None) -> int:
    """Return ``value`` if it is an ``int`` (not a ``bool``) within the bounds."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, not {type(value).__name__}")
    if maximum is not None and not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def check_optional_int(
    name: str, value: object, *, minimum: int = 1, maximum: int | None = None
) -> int | None:
    return None if value is None else check_int(name, value, minimum=minimum, maximum=maximum)


def check_text(name: str, value: object) -> str:
    """Return ``value`` if it is a non-blank string."""
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string, not {type(value).__name__}")
    if not value.strip():
        raise ValueError(f"{name} must not be empty")
    return value


def check_date(name: str, value: object) -> date:
    """Return a :class:`datetime.date`; a ``datetime`` (or pandas ``Timestamp``) gives its date."""
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, date):
        raise TypeError(f"{name} must be a datetime.date, not {type(value).__name__}")
    return value
