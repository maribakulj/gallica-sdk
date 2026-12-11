from __future__ import annotations

import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ._checks import check_int, check_optional_int, check_text
from .exceptions import GallicaIncompleteResultsError
from .geometry import Evidence
from .models import (
    ContentSearchItem,
    ContentSearchResults,
    DocumentMetadata,
    IIIFImageInfo,
    IIIFPresentationManifest,
    Pagination,
    TocDocument,
)

if TYPE_CHECKING:
    from .client import Gallica
    from .formats.alto import AltoPage
    from .geometry import Region
    from .received import Fetched
    from .routes import PrecomputedSize


@dataclass(frozen=True, slots=True)
class Document:
    """One Gallica document, identified by its ARK."""

    _gallica: Gallica = field(repr=False, compare=False)
    ark: str

    def metadata(self) -> DocumentMetadata:
        """Return typed Dublin Core and technical OAIRecord metadata."""
        return self._gallica._metadata(self.ark)

    def fetch_metadata(self) -> Fetched[DocumentMetadata]:
        """:meth:`metadata` with the response it comes from."""
        return self._gallica._fetch_metadata(self.ark)

    def fetch_pagination(self) -> Fetched[Pagination]:
        """:meth:`pagination` with the response it comes from."""
        return self._gallica._fetch_pagination(self.ark)

    def fetch_iiif_manifest(self) -> Fetched[IIIFPresentationManifest]:
        """:meth:`iiif_manifest` with the response it comes from."""
        return self._gallica._fetch_iiif_manifest(self.ark)

    def pagination(self) -> Pagination:
        """Return the complete typed Pagination structure for this document."""
        return self._gallica._pagination(self.ark)

    def page_count(self) -> int:
        """Return the number of image views reported by Pagination."""
        return self.pagination().image_views

    def toc(self) -> TocDocument:
        """Return the table of contents as legacy HTML or TEI XML."""
        return self._gallica._toc(self.ark)

    def iiif_manifest(self) -> IIIFPresentationManifest:
        """Return the IIIF Presentation manifest with explicit version detection."""
        return self._gallica._iiif_manifest(self.ark)

    def text(self) -> str:
        """Return the OCR text of the whole document as plain text.

        Lines are separated by ``\\n`` and pages by a form feed (``\\f``), but the
        service skips views without text, so the n-th piece is not necessarily view n:
        use :meth:`Page.text` for the text of a given view. The whole document comes
        in one response, paced strictly; for large corpora prefer :meth:`Page.text` or
        :meth:`Page.alto`.

        The BnF marks this whole-document service as deprecated: it emits a
        :class:`DeprecationWarning`. Its text cannot be attributed to views, so it
        cannot be checked either.
        """
        warnings.warn(
            "the whole-document text service is deprecated by the BnF; "
            "use Page.text() or Page.alto() per view",
            DeprecationWarning,
            stacklevel=2,
        )
        return self._gallica._text(self.ark)

    def search_text(
        self,
        query: str,
        *,
        page: int | None = None,
        start_result: int | None = None,
    ) -> ContentSearchResults:
        """Search within OCR and return one ContentSearch result page.

        Passing ``page`` asks Gallica for OCR word rectangles relative to the master
        image dimensions for that one physical view.
        """
        return self._gallica._content_search(
            self.ark,
            query,
            page=page,
            start_result=start_result,
        )

    def search_text_all(
        self,
        query: str,
        *,
        page: int | None = None,
        limit: int | None = None,
    ) -> Iterator[ContentSearchItem]:
        """Iterate lazily over ContentSearch results using ``startResult`` pagination."""
        check_text("query", query)
        page = check_optional_int("page", page)
        limit = check_optional_int("limit", limit)
        return self._search_text_all(query, page=page, limit=limit)

    def _search_text_all(
        self, query: str, *, page: int | None, limit: int | None
    ) -> Iterator[ContentSearchItem]:
        yielded = 0
        start_result = 1
        announced: int | None = None
        previous: set[str] = set()
        while True:
            result_page = self.search_text(query, page=page, start_result=start_result)
            if announced is None:
                announced = result_page.total
            expected = announced if limit is None else min(limit, announced)
            if result_page.total != announced:
                raise GallicaIncompleteResultsError(
                    f"ContentSearch total changed from {announced} to {result_page.total} "
                    "during the traversal",
                    expected=expected,
                    received=yielded,
                )
            if not result_page.items:
                if yielded < expected:
                    raise GallicaIncompleteResultsError(
                        f"ContentSearch announced {announced} results but stopped after {yielded}",
                        expected=expected,
                        received=yielded,
                    )
                return
            # A result of the previous page coming back means the pages overlap (or the
            # same page was served twice). Identical items within one page are kept.
            keys = {repr(item) for item in result_page.items}
            if keys & previous:
                raise GallicaIncompleteResultsError(
                    f"ContentSearch returned a result of the previous page "
                    f"(startResult={start_result}); "
                    "pages overlap, so results would be duplicated or missing",
                    expected=expected,
                    received=yielded,
                )
            previous = keys
            for item in result_page.items:
                yield item
                yielded += 1
                if limit is not None and yielded >= limit:
                    return
            start_result += len(result_page.items)
            if start_result > announced:
                return

    def page(self, number: int) -> Page:
        return Page(self._gallica, self.ark, check_int("page number", number))


@dataclass(frozen=True, slots=True)
class Page:
    """One view (physical page image) of a document, numbered from 1."""

    _gallica: Gallica = field(repr=False, compare=False)
    ark: str
    number: int

    def fetch_text(self) -> Fetched[str]:
        """:meth:`text` with the response it comes from and the encoding used."""
        return self._gallica._fetch_text(self.ark, view=self.number)

    def fetch_alto(self) -> Fetched[AltoPage]:
        """:meth:`alto` with the response it comes from and what it identifies."""
        return self._gallica._fetch_alto(self.ark, self.number)

    def _request_alto(self) -> Fetched[AltoPage]:
        """:meth:`fetch_alto` without its explanation of an HTTP 500."""
        return self._gallica._request_alto(self.ark, self.number)

    def fetch_image(
        self,
        *,
        region: Region | None = None,
        width: int | None = None,
        height: int | None = None,
        fmt: str = "jpg",
    ) -> Fetched[bytes]:
        """:meth:`image` with the response it comes from; ``url`` gives the region and the
        size obtained."""
        return self._gallica._fetch_image(
            self.ark, self.number, region=region, width=width, height=height, fmt=fmt
        )

    def text(self) -> str:
        """Return the OCR text of this view as plain text (``""`` when it has none).

        The service also answers ``""`` for a view that does not exist: check the
        number against :meth:`Document.page_count` when unsure (:class:`Corpus` does).
        """
        return self._gallica._text(self.ark, view=self.number)

    def alto(self) -> AltoPage:
        """Return the OCR of this view: its text, blocks, lines and words with their
        place on the page, and the ALTO file itself (``.xml``).

        When the service declares ISO-8859-1 for UTF-8 content, the XML declaration
        is corrected to UTF-8; the content itself is never modified. A blank view has an
        ALTO without words.

        A document without OCR raises :class:`GallicaNoOcrError` (two more
        requests, for the pagination and the text that say so), a view that does not exist
        :class:`GallicaNotFoundError`.
        """
        return self._gallica._alto(self.ark, self.number)

    def iiif_alto(self) -> AltoPage:
        """Return the ALTO published with the IIIF manifest: the same words as :meth:`alto`."""
        return self._gallica._iiif_alto(self.ark, self.number)

    def precomputed_image(self, size: PrecomputedSize = "thumbnail") -> bytes:
        """Return one of the ready-made renditions: thumbnail, lowres, medres or highres."""
        return self._gallica._precomputed_image(self.ark, self.number, size)

    def evidence(self, query: str) -> tuple[Evidence, ...]:
        """Every occurrence of ``query`` on this view, located and checkable.

        Two requests: ContentSearch with positions, then ``info.json`` for the
        image size. Each :class:`~gallica.Evidence` gives the region in image
        pixels, the IIIF URL of that region, the canvas fragment, the permalink
        and the identity status of the responses.
        """
        check_text("query", query)
        return self._gallica._evidence(self.ark, self.number, query)

    def iiif_info(self) -> IIIFImageInfo:
        """Return typed IIIF Image API info.json metadata for this view."""
        return self._gallica._iiif_info(self.ark, self.number)

    def image(
        self,
        *,
        region: Region | None = None,
        width: int | None = None,
        height: int | None = None,
        fmt: str = "jpg",
    ) -> bytes:
        """Return the view, or one region of it, as a ``jpg``, ``png`` or ``webp`` image.

        Give ``width`` or ``height`` in pixels; the other side follows. Without either, a
        whole view is 1000 pixels wide, and a region comes at full resolution, up to the
        1500 pixels per side that the gateway serves (:meth:`tiles` goes beyond).

        ``region`` may come from :meth:`evidence`, from :meth:`Region.from_alto` or be
        your own, in the pixels of any rendition of the page: it is scaled to the full
        image, whose size costs one request, kept for the next regions of the view.

        The gateway never enlarges: an image narrower than ``width`` comes at its own
        width (for a whole view, at the cost of one more request for its ``info.json``).
        """
        return self.fetch_image(region=region, width=width, height=height, fmt=fmt).value

    def tiles(self) -> tuple[Region, ...]:
        """Regions that cover the view at full resolution, row by row, each within what
        the gateway serves: pass each one to :meth:`image`, and place it at its ``x`` and
        ``y``. One request, for the size of the image."""
        return self._gallica._tiles(self.ark, self.number)
