"""Gallica ARK identifiers (NAAN 12148)."""

from __future__ import annotations

import re

# A Gallica ARK name: a lowercase letter prefix, then a digit, then at least one
# lowercase letter or digit (bpt6k5738219s, btv1b8427279v, cb344551004).
_NAME = r"[a-z]{2,}[0-9][a-z0-9]+"
# After ``ark:/12148/`` there is no doubt that it is an ARK: a name of another form
# (a new series) is the service's to refuse, not ours.
_ANY_NAME = r"[a-z0-9]{3,}"
_BARE_RE = re.compile(rf"(?P<id>{_NAME})(?:[/.?#].*)?")
_ARK_RE = re.compile(rf"ark:/12148/(?P<id>{_ANY_NAME})(?:[/.?#].*)?")
_URL_RE = re.compile(
    r"(?:https?://)?(?:(?:www\.)?gallica|openapi)\.bnf\.fr(?:/[^?#]*?)?"
    rf"/ark:/12148/(?P<id>{_ANY_NAME})(?:[/.?#].*)?"
)


def normalize_ark(value: str) -> str:
    """Return the Gallica identifier portion of an ARK.

    Accepted examples include ``bpt6k5738219s``, ``cb32798952c/date``,
    ``ark:/12148/bpt6k5738219s`` and Gallica or gateway URLs such as
    ``https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item``.
    Qualifiers after the identifier (view, format) are dropped. Anything else
    raises :class:`ValueError`.
    """
    if not isinstance(value, str):
        raise TypeError("ARK must be a string")
    candidate = value.strip()
    for pattern in (_BARE_RE, _ARK_RE, _URL_RE):
        match = pattern.fullmatch(candidate)
        if match is not None:
            return match.group("id")
    raise ValueError(f"Invalid Gallica ARK: {value!r}")


def ark_uri(value: str) -> str:
    """Return a canonical ``ark:/12148/...`` URI."""
    return f"ark:/12148/{normalize_ark(value)}"
