"""ResourceRef keeps every qualifier of a Gallica link (roadmap D1)."""

from __future__ import annotations

import httpx
import pytest

from gallica import Gallica, GallicaNotFoundError, ResourceRef, Transport
from gallica.ark import normalize_ark
from gallica.ids import check_character_is_valid, noid_check_character

# ARK names observed on gallica.bnf.fr and on the gateway.
REAL_ARKS = (
    "bpt6k5738219s",
    "btv1b8427279v",
    "cb344551004",
    "bpt6k2692367",
    "btv1b10022508f",
    "bd6t5324868r",
)


@pytest.mark.parametrize("ark", REAL_ARKS)
def test_real_arks_have_a_valid_check_character(ark: str) -> None:
    assert check_character_is_valid(ark)
    assert noid_check_character(ark[:-1]) == ark[-1]


@pytest.mark.parametrize(
    "link",
    [
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s",
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item",
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f1n10.texteBrut",
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f2.thumbnail?lang=fr",
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s.texteBrut",
        "https://gallica.bnf.fr/ark:/12148/cb344551004/date",
        "https://gallica.bnf.fr/ark:/12148/cb344551004/date1840",
        "https://gallica.bnf.fr/ark:/12148/cb344551004/date18400102.item",
        "https://gallica.bnf.fr/ark:/12148/cb344551004/date184001",
        # What the address bar shows once a search is made or the zoom is open.
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item.r=Etretat",
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item.zoom",
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item.texteImage",
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.image.r=plage%20d'Etretat?rk=21459;2",
        "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f10.item#haut",
    ],
)
def test_permalinks_round_trip(link: str) -> None:
    assert ResourceRef.parse(link).permalink() == link


def test_fields() -> None:
    ref = ResourceRef.parse("ark:/12148/bpt6k5738219s/f1n10.texteBrut")
    assert (ref.ark, ref.view, ref.view_count, ref.suffix) == ("bpt6k5738219s", 1, 10, ".texteBrut")
    assert str(ref) == "ark:/12148/bpt6k5738219s/f1n10.texteBrut"
    assert ResourceRef.parse("cb344551004/date").date is True
    assert ResourceRef.parse("cb344551004/date1840").date == "1840"
    assert ResourceRef.parse("bpt6k5738219s").qualifiers == ""


def test_mistyped_ark_is_refused_unless_asked() -> None:
    with pytest.raises(ValueError, match="check character"):
        ResourceRef.parse("bpt6k5738219t")
    assert ResourceRef.parse("bpt6k5738219t", verify_check_character=False).ark == "bpt6k5738219t"


@pytest.mark.parametrize("value", ["hello", "bpt6k5738219s/f10/extra", "bpt6k5738219s/fx"])
def test_invalid_links(value: str) -> None:
    with pytest.raises(ValueError):
        ResourceRef.parse(value)


def test_characters_outside_the_noid_alphabet_count_as_zero() -> None:
    # Vowels are not in the alphabet: "a" weighs 0, "b" (index 10) weighs its position.
    assert noid_check_character("a") == "0"
    assert noid_check_character("ab") == noid_check_character("0b") == "p"


def test_check_character_needs_a_name() -> None:
    assert check_character_is_valid("") is False
    assert check_character_is_valid("b") is False
    assert check_character_is_valid("0") is False  # the empty name would give "0"
    assert check_character_is_valid("bb") is True


def test_messages() -> None:
    with pytest.raises(ValueError) as raised:
        ResourceRef.parse("bpt6k5738219t")
    assert str(raised.value) == (
        "'bpt6k5738219t' does not end with its check character ('s' expected): mistyped ARK?"
    )
    with pytest.raises(ValueError) as raised:
        ResourceRef.parse("bpt6k5738219s/fx")
    assert str(raised.value) == "Unsupported qualifiers after the ARK: '/fx'"


def test_the_ark_repeated_in_the_query_is_kept_in_the_query() -> None:
    link = "https://gallica.bnf.fr/ark:/12148/bpt6k5738219s/f2.item?ref=bpt6k5738219s"
    ref = ResourceRef.parse(link)
    assert (ref.view, ref.suffix, ref.query) == (2, ".item", "?ref=bpt6k5738219s")
    assert ref.permalink() == link


def test_a_name_of_another_form_is_accepted_after_ark() -> None:
    """The form of the names is not published: an explicit ARK is the service's to judge."""
    assert normalize_ark("ark:/12148/0abc9") == "0abc9"
    assert normalize_ark("https://gallica.bnf.fr/ark:/12148/0abc9/f1.item") == "0abc9"
    for word in ("0abc9", "hello", "ark:/12148/", "ark:/12149/bpt6k5738219s"):
        with pytest.raises(ValueError, match="Invalid Gallica ARK"):
            normalize_ark(word)


def test_a_document_not_found_under_a_mistyped_ark_says_so() -> None:
    body = {"status": 404, "message": "unknown"}
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(404, json=body))
    )
    gallica = Gallica(transport=Transport(client=client, intervals={}))
    with pytest.raises(GallicaNotFoundError, match="bpt6k5738219t is not its check character"):
        gallica.document("bpt6k5738219t").pagination()
    with pytest.raises(GallicaNotFoundError) as raised:
        gallica.document("bpt6k5738219s").pagination()
    assert "check character" not in str(raised.value)
