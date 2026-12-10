"""``cql_quote``: a value from elsewhere stays one CQL string."""

from __future__ import annotations

import pytest

from gallica import CATEGORY_CQL_FIELDS, cql_quote


@pytest.mark.parametrize(
    ("value", "quoted"),
    [
        ("Etretat", '"Etretat"'),
        ('l\'auteur de "Monsieur X"', '"l\'auteur de \\"Monsieur X\\""'),
        ("a\\b", '"a\\\\b"'),
        ('x" or gallica all "y', '"x\\" or gallica all \\"y"'),
        ("\\", '"\\\\"'),
    ],
)
def test_quotes_are_escaped(value: str, quoted: str) -> None:
    assert cql_quote(value) == quoted


def test_refusals() -> None:
    with pytest.raises(ValueError, match="empty"):
        cql_quote("  ")
    with pytest.raises(TypeError, match="must be a string"):
        cql_quote(1868)  # type: ignore[arg-type]


def test_the_category_fields_cannot_be_changed() -> None:
    with pytest.raises(TypeError):
        CATEGORY_CQL_FIELDS["language"] = "x"  # type: ignore[index]
