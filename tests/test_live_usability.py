from __future__ import annotations

import httpx
import pytest

from gallica import Gallica, GallicaResponseError
from gallica.evidence import record_live_evidence

pytestmark = pytest.mark.live


def test_public_search_all_paginates_and_exposes_arks() -> None:
    with Gallica() as gallica:
        records = list(gallica.search_all('gallica all "Verdun"', limit=3, page_size=2))
        assert len(records) == 3
        assert all(record.ark is not None for record in records)

        first_page = gallica.search('gallica all "Verdun"', maximum_records=3)
        assert len(first_page.arks) == 3
        corpus = gallica.corpus(first_page.arks)
        assert len(corpus) == 3

    record_live_evidence("live.search_pagination", service_outcome="operational")


def test_public_categories_exposes_search_refinements() -> None:
    with Gallica() as gallica:
        try:
            categories = gallica.categories('gallica all "Verdun"')
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 403:
                raise
            record_live_evidence(
                "live.search_categories",
                service_outcome="environment-limited",
                detail="Categories returned HTTP 403 from this public runner",
            )
            return
        except GallicaResponseError as exc:
            # Gallica currently returns HTML/403 for Categories from cold public
            # runners. Rejecting that page instead of parsing it as JSON is the
            # expected safe behavior until public machine access is reproducible.
            assert "Categories returned HTML" in str(exc)
            record_live_evidence(
                "live.search_categories",
                service_outcome="environment-limited",
                detail="Categories returned HTML/403 from this public runner",
            )
            return

        assert len(categories) > 0
        assert "language" in categories.categories
        assert "typedoc" in categories.categories

        language = categories.for_category("language")
        assert language
        assert all(item.approximate_count >= 0 for item in language)
        assert all(item.cql_field == "dc.language" for item in language)

        typedoc = categories.for_category("typedoc")
        assert typedoc
        assert all(item.cql_field == "dc.type" for item in typedoc)
        assert all(item.clean_value for item in typedoc)

    record_live_evidence("live.search_categories", service_outcome="operational")


def test_public_iiif_presentation_manifest() -> None:
    with Gallica() as gallica:
        try:
            manifest = gallica.document("btv1b550076223").iiif_manifest()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 403:
                raise
            record_live_evidence(
                "live.iiif_presentation",
                service_outcome="environment-limited",
                detail="IIIF Presentation returned HTTP 403 from this public runner",
            )
            return
        except GallicaResponseError as exc:
            if "IIIF Presentation manifest returned HTML" not in str(exc):
                raise
            record_live_evidence(
                "live.iiif_presentation",
                service_outcome="environment-limited",
                detail="IIIF Presentation returned HTML from this public runner",
            )
            return

        assert manifest.version in {"2", "3"}
        assert manifest.identifier is not None
        assert manifest.context
        assert manifest.canvas_count is not None
        assert manifest.canvas_count > 0
        assert f"presentation/{manifest.version}/" in " ".join(manifest.context).lower()

    record_live_evidence("live.iiif_presentation", service_outcome="operational")
