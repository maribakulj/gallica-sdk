"""Issues of a periodical: precision of the dates, completeness."""

from __future__ import annotations

from datetime import date

import httpx
import pytest
from gateway_replay import Replay

from gallica import (
    Gallica,
    GallicaAmbiguousIssueError,
    GallicaResponseError,
    Transport,
)
from gallica.periodical import date_precision, label_date

#: The 1925 listing of an almanac, as served (observed, December 2026).
ALMANAC = b"""<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<issues compile_time="0:00:00.043" date="1925" listType="issue" parentArk="cb34400618b/date">
    <issue ark="bpt6k9936559" dayOfYear="1">  1925</issue>
</issues>"""


def _gallica(handler: object) -> Gallica:
    client = httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    return Gallica(transport=Transport(client=client, intervals={}, retries=0))


def _listing(*issues: str, year: int = 1900) -> Gallica:
    body = f'<issues date="{year}" parentArk="cb344551004/date">{"".join(issues)}</issues>'
    return _gallica(lambda _: httpx.Response(200, content=body.encode()))


def test_a_yearly_publication_has_no_day() -> None:
    """The service gives it as day 1: it was not published on 1 January."""
    periodical = _gallica(lambda _: httpx.Response(200, content=ALMANAC)).periodical("cb34400618b")
    (issue,) = periodical.issues(1925)
    assert (issue.label, issue.date, issue.precision) == ("1925", None, "year")
    assert issue.ark == issue.document.ark == "bpt6k9936559"
    assert periodical.issue(date(1925, 1, 1)) is None
    assert periodical.issues_on(date(1925, 1, 1)) == ()


@pytest.mark.parametrize(
    ("label", "precision"),
    [
        ("02 janvier 1840", "day"),
        ("1er août 1914 (édition du soir)", "day"),
        ("février 1900", "month"),
        ("  1925", "year"),
        ("1925-1926", "year"),
        ("n° 12", "unknown"),
        ("", "unknown"),
        ("12 1900", "unknown"),
    ],
)
def test_what_a_label_says(label: str, precision: str) -> None:
    assert date_precision(label) == precision


def test_editions_of_a_day_keep_their_label() -> None:
    periodical = _listing(
        '<issue ark="bpt6k111" dayOfYear="32">01 février 1900 (matin)</issue>',
        '<issue ark="bpt6k222" dayOfYear="32">01 février 1900 (soir)</issue>',
    ).periodical("cb344551004")
    editions = periodical.issues_on(date(1900, 2, 1))
    assert [issue.label for issue in editions] == ["01 février 1900 (matin)", "01 février 1900 (soir)"]
    with pytest.raises(GallicaAmbiguousIssueError, match="2 issues") as raised:
        periodical.issue(date(1900, 2, 1))
    assert raised.value.arks == ("bpt6k111", "bpt6k222") and not raised.value.retryable


def test_an_issue_without_a_day_does_not_hide_the_year() -> None:
    periodical = _listing(
        '<issue ark="bpt6k111">1900</issue>', '<issue ark="bpt6k222" dayOfYear="1"/>'
    ).periodical("cb344551004")
    assert [(issue.date, issue.precision) for issue in periodical.issues(1900)] == [
        (None, "year"),
        (date(1900, 1, 1), "day"),
    ]


@pytest.mark.parametrize("day", ["", "0", "366", "x", "45"])
def test_a_day_that_contradicts_the_label_is_not_given(day: str) -> None:
    """And it does not hide the other issues of the year."""
    listing = (
        f'<issue ark="bpt6k111" dayOfYear="{day}">02 janvier 1900</issue>',
        '<issue ark="bpt6k222" dayOfYear="3">03 janvier 1900</issue>',
    )
    periodical = _listing(*listing).periodical("cb344551004")
    doubtful, sure = periodical.issues(1900)
    assert (doubtful.date, doubtful.precision) == (None, "unknown")
    assert doubtful.problem is not None and "dayOfYear" in doubtful.problem
    assert (sure.date, sure.problem) == (date(1900, 1, 3), None)
    assert periodical.issue(date(1900, 1, 3)) == sure
    for ask in (periodical.issue, periodical.issues_on):  # not "no issue that day"
        with pytest.raises(GallicaResponseError, match="cannot be trusted"):
            ask(date(1900, 1, 2))
    strict = _listing(*listing)
    strict.strict = True
    with pytest.raises(GallicaResponseError, match="strict"):
        strict.periodical("cb344551004").issues(1900)


@pytest.mark.parametrize(
    ("label", "day"),
    [
        ("1er août 1914", date(1914, 8, 1)),
        ("02 Février 1900 (soir)", date(1900, 2, 2)),
        ("31 février 1900", None),
        ("12 vendémiaire 1800", None),
        ("janvier 1840", None),
    ],
)
def test_label_date(label: str, day: date | None) -> None:
    assert label_date(label) == day

def test_all_issues_are_counted() -> None:
    """191 issues announced, 104 of them in 1840 (observed: 87 + 104)."""
    replay = Replay()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("date") == "1839":
            days = "".join(
                f'<issue ark="bpt6k{index}" dayOfYear="{index}"/>' for index in range(100, 187)
            )
            body = f'<issues date="1839" parentArk="cb344551004/date">{days}</issues>'
            return httpx.Response(200, content=body.encode())
        return replay(request)

    issues = _gallica(handler).periodical("cb344551004").all_issues()
    assert (len(issues), issues.announced, issues.complete) == (191, 191, True)
    assert len(issues.arks) == 191 and next(iter(issues)).year == 1839


def test_a_missing_issue_is_seen() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "date" in request.url.params:
            return httpx.Response(200, content=ALMANAC)
        years = b'<issues parentArk="cb34400618b/date" totalIssues="2"><year>1925</year></issues>'
        return httpx.Response(200, content=years)

    issues = _gallica(handler).periodical("cb34400618b").all_issues()
    assert (len(issues), issues.announced, issues.complete) == (1, 2, False)


def test_an_unknown_total_is_not_a_complete_list() -> None:
    def years(total: str) -> Gallica:
        body = f'<issues parentArk="cb34400618b/date"{total}/>'.encode()
        return _gallica(lambda _: httpx.Response(200, content=body))

    assert years("").periodical("cb34400618b").all_issues().complete is None
    with pytest.raises(GallicaResponseError, match="totalIssues"):
        years(' totalIssues="many"').periodical("cb34400618b").all_issues()


def test_issues_make_a_corpus() -> None:
    gallica = _gallica(Replay())
    issues = gallica.periodical("cb344551004").issues(1840)
    assert gallica.corpus(issues).arks[:2] == ("bpt6k269235v", "bpt6k2692367")
