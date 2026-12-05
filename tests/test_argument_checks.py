"""Arguments are checked before any request, and dates accept datetime values."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Self

import httpx
import pytest
from test_gateway_fixtures import Replay

from gallica import Gallica, GallicaRateLimitError, Transport
from gallica.cli import main


def _no_network() -> Gallica:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"no request expected, got {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(refuse))
    return Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))


@pytest.mark.parametrize(
    ("call", "error"),
    [
        (lambda g: g.search(""), ValueError),
        (lambda g: g.search(None), TypeError),
        (lambda g: g.search("x", maximum_records=2.5), TypeError),
        (lambda g: g.search("x", maximum_records=51), ValueError),
        (lambda g: g.search("x", start_record=1.5), TypeError),
        (lambda g: g.search("x", start_record=True), TypeError),
        (lambda g: g.search_all("x", limit=0), ValueError),
        (lambda g: g.search_all("x", page_size="10"), TypeError),
        (lambda g: g.categories(None), TypeError),
        (lambda g: g.categories("  "), ValueError),
        (lambda g: g.document("bpt6k1").search_text(""), ValueError),
        (lambda g: g.document("bpt6k1").search_text("x", page=True), TypeError),
        (lambda g: g.document("bpt6k1").search_text("x", start_result=0), ValueError),
        (lambda g: g.document("bpt6k1").search_text_all("x", limit=1.5), TypeError),
        (lambda g: g.document("bpt6k1").page(1).image(width=2.5), TypeError),
        (lambda g: g.document("bpt6k1").page(1).image(width=True), TypeError),
        (lambda g: g.document("bpt6k1").page(1).image(width=0), ValueError),
        (lambda g: g.document("bpt6k1").page(1).image(fmt=None), TypeError),
        (lambda g: g.periodical("cb344551004").issue("1840-01-02"), TypeError),
        (lambda g: g.periodical("cb344551004").issues_on(None), TypeError),
        (lambda g: g.periodical("cb344551004").issues("1840"), TypeError),
        (lambda g: g.periodical("cb344551004").issues(0), ValueError),
        (lambda g: g.corpus("bpt6k1"), TypeError),
    ],
)
def test_invalid_arguments_fail_before_any_request(call: Any, error: type[Exception]) -> None:
    with pytest.raises(error):
        result = call(_no_network())
        if hasattr(result, "__next__"):
            next(result)


def test_a_datetime_finds_the_issue_of_its_day() -> None:
    client = httpx.Client(transport=httpx.MockTransport(Replay()))
    gallica = Gallica(transport=Transport(client=client, intervals={}, sleeper=lambda _: None))
    periodical = gallica.periodical("cb344551004")

    expected = periodical.issue(date(1840, 1, 2))
    assert expected is not None
    assert periodical.issue(datetime(1840, 1, 2, 18, 30)) == expected
    assert periodical.issues_on(datetime(1840, 1, 2)) == (expected,)


def test_retry_after_is_only_what_the_service_announced() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(429)))
    transport = Transport(client=client, retries=0, intervals={}, sleeper=lambda _: None)

    with pytest.raises(GallicaRateLimitError) as raised:
        Gallica(transport=transport).document("bpt6k1").metadata()
    assert raised.value.retry_after is None


def test_cli_prints_its_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_:
        main(["--version"])
    assert exit_.value.code == 0
    assert capsys.readouterr().out.startswith("gallica ")


class _Int64:
    """Stands for numpy.int64: an integer type that is not int but has __index__."""

    def __init__(self, value: int) -> None:
        self.value = value

    def __index__(self) -> int:
        return self.value


def test_integer_types_other_than_int_are_accepted() -> None:
    document = _no_network().document("bpt6k1")
    assert document.page(_Int64(10)).number == 10  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        document.page(10.0)  # type: ignore[arg-type]


class _NaT(datetime):
    """Stands for pandas.NaT, a datetime without a date."""

    def __new__(cls) -> Self:
        return super().__new__(cls, 1, 1, 1)

    def date(self) -> date:
        raise ValueError("NaTType does not support date")


def test_a_missing_date_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="valid date"):
        _no_network().periodical("cb344551004").issue(_NaT())


@pytest.mark.parametrize(
    "options",
    [{"views": [1.5]}, {"views": ["1"]}, {"views": [1], "image_width": 2.5}, {"views": [1], "image_width": "600"}],
)
def test_corpus_options_of_the_wrong_type_are_type_errors(tmp_path: Any, options: dict[str, Any]) -> None:
    with pytest.raises(TypeError):
        _no_network().corpus(["bpt6k1"]).fetch(tmp_path, text=True, images=True, **options)
