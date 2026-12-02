from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from gallica import Gallica, GallicaResponseError
from gallica.transport import Transport

FIXTURES = Path(__file__).parent / "fixtures" / "reference" / "responses.json"
CASES = json.loads(FIXTURES.read_text(encoding="utf-8"))["cases"]
ARK = "bpt6kfixture1"


def _exercise(g: Gallica, operation: str, body: bytes) -> Any:
    doc = g.document(ARK)
    if operation == "search":
        result = g.search("synthetic", maximum_records=1)
        return {"total": result.total, "count": len(result), "arks": list(result.arks)}
    if operation == "categories":
        categories = g.categories("synthetic")
        return {"count": len(categories), "categories": list(categories.categories)}
    if operation == "metadata":
        metadata = doc.metadata()
        return {
            "title": metadata.record.title,
            "mode": metadata.indexing_mode,
            "quality": metadata.ocr_quality,
        }
    if operation == "pagination":
        pagination = doc.pagination()
        return {
            "count": pagination.image_views,
            "orders": [page.order for page in pagination.pages],
            "labels": [page.number for page in pagination.pages],
        }
    if operation == "toc":
        toc = doc.toc()
        return {"format": toc.format, "well_formed": toc.well_formed}
    if operation == "text":
        return doc.text()
    if operation == "alto":
        assert doc.view(1).alto() == body
        return "identity-bytes"
    if operation == "image":
        assert doc.view(1).image() == body
        return "identity-bytes"
    if operation == "info":
        info = doc.view(1).iiif_info()
        return {"version": info.version, "width": info.width, "height": info.height}
    if operation == "manifest":
        manifest = doc.iiif_manifest()
        return {"version": manifest.version, "count": manifest.canvas_count}
    if operation == "content":
        result = doc.search_text("synthetic", page=1)
        return {
            "total": result.total,
            "count": len(result),
            "pages": [item.page_id for item in result.items],
            "matches": sum(len(item.matches) for item in result.items),
        }
    if operation == "issues":
        return [issue.ark for issue in g.periodical("cbfixture1").issues_on(date(2024, 2, 29))]
    raise AssertionError(f"Unknown operation: {operation}")


def test_reference_inventory_is_explicitly_synthetic_and_unique() -> None:
    assert len(CASES) == len({case["id"] for case in CASES}) == 40
    assert {case["origin"] for case in CASES} == {"synthetic"}
    assert len({case["operation"] for case in CASES}) == 12


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_reference_response_through_real_transport(case: dict[str, Any]) -> None:
    body = bytes.fromhex(case["body_hex"]) if "body_hex" in case else case["body"].encode()
    calls: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            case["status"],
            headers={"Content-Type": case["media_type"]},
            content=body,
        )

    expected = case["expected"]
    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as http,
        Gallica(transport=Transport(client=http, intervals={}, retries=0)) as g,
    ):
        if expected["outcome"] == "invalid-response":
            with pytest.raises(GallicaResponseError):
                _exercise(g, case["operation"], body)
        elif expected["outcome"] == "http-error":
            with pytest.raises(httpx.HTTPStatusError) as caught:
                _exercise(g, case["operation"], body)
            assert caught.value.response.status_code == expected["status"]
        else:
            assert expected["outcome"] == "success"
            assert _exercise(g, case["operation"], body) == expected["value"]
    assert len(calls) == 1


def test_live_selection_keeps_candidates_and_captures_distinct() -> None:
    inventory = json.loads(FIXTURES.with_name("live-selection.json").read_text(encoding="utf-8"))
    assert inventory["kind"] == "live-resource-selection-plan"
    seeds = inventory["seeds"]
    assert len({seed["ark"] for seed in seeds}) == len(seeds)
    assert sum(item["target"] for item in inventory["target_strata"]) == 40
    captures = inventory["verified_captures"]
    assert all(capture["ark"] and capture["sha256"] and capture["observed_at"] for capture in captures)
    captured_arks = {capture["ark"] for capture in captures}
    for seed in seeds:
        assert seed["source"]
        if seed["status"] == "historical-test-seed":
            assert not seed["captures"]
            assert seed["ark"] not in captured_arks
