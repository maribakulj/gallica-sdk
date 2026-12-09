"""URLs of the BnF API gateway services used by the SDK.

All requests go through the official gateway (``https://openapi.bnf.fr``). The
``gallica.bnf.fr`` website is not used for programmatic access.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal
from urllib.parse import urlsplit

GATEWAY_URL = "https://openapi.bnf.fr"
ARK_NAAN = "12148"
#: Base of the stable public links to documents (``…/ark:/12148/<name>/f<n>.item``).
PERMALINK_BASE = "https://gallica.bnf.fr"
#: Base of the BnF catalogue records (``…/ark:/12148/cb…``).
CATALOGUE_BASE = "https://catalogue.bnf.fr"

#: Path of every gateway service, relative to the gateway URL; ``{ark}`` is the ARK
#: name, ``{view}`` the view number, ``{size}`` a precomputed size. The single source
#: of the gateway's URL layout: :class:`Routes` and :func:`gallica.capabilities` use it.
PATHS = MappingProxyType(
    {
        "sru": "/recherche/sru/gallica/1.0.0/sru",
        "categories": "/recherche/sru/gallica/1.0.0/categories",
        "oai_record": "/document/oaidc/gallica/1.0.0/OAIRecord",
        "pagination": "/document/pagination/gallica/1.0.0/Pagination",
        "toc": "/document/tdm/gallica/1.0.0/Toc",
        "issues": "/date/periodique/gallica/1.0.0/Issues",
        "content_search_occurrences": "/occurence/texte/gallica/1.0.0/ContentSearch",
        "content_search_positions": "/position/texte/gallica/1.0.0/ContentSearch",
        "alto": "/texte/ocr/gallica/1.0.0/RequestDigitalElement",
        "text_document": f"/texte/brut/gallica/1.0.0/ark:/{ARK_NAAN}/{{ark}}.texteBrut",
        "text_view": f"/texte/brut/gallica/1.0.0/ark:/{ARK_NAAN}/{{ark}}/f{{view}}.texteBrut",
        "iiif_image": f"/image/iiif/gallica/1.0.0/image/v3/ark:/{ARK_NAAN}/{{ark}}/f{{view}}",
        "iiif_presentation": (
            f"/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/{ARK_NAAN}/{{ark}}"
        ),
        "precomputed_image": f"/image/gallica/1.0.0/ark:/{ARK_NAAN}/{{ark}}/f{{view}}.{{size}}",
    }
)


def permalink(ark: str, view: int | None = None) -> str:
    """Stable public link to a document (``…/<name>``) or to one view (``…/f<n>.item``)."""
    base = f"{PERMALINK_BASE}/ark:/{ARK_NAAN}/{ark}"
    return base if view is None else f"{base}/f{view}.item"

PrecomputedSize = Literal["thumbnail", "lowres", "medres", "highres"]
PRECOMPUTED_SIZES: tuple[PrecomputedSize, ...] = ("thumbnail", "lowres", "medres", "highres")


@dataclass(frozen=True, slots=True)
class Routes:
    """Service URLs relative to one gateway base URL."""

    base_url: str = GATEWAY_URL

    def __post_init__(self) -> None:
        if not isinstance(self.base_url, str):
            raise TypeError("base_url must be a string")
        try:
            parts = urlsplit(self.base_url)
            parts.port  # noqa: B018 - validates the port
        except ValueError as exc:
            raise ValueError(f"invalid base_url {self.base_url!r}") from exc
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or any(character.isspace() for character in self.base_url)
        ):
            raise ValueError(
                "base_url must be an http(s) URL with a host and no credentials, "
                f"query or fragment: {self.base_url!r}"
            )
        object.__setattr__(self, "base_url", self.base_url.rstrip("/"))

    @property
    def sru(self) -> str:
        return self.base_url + PATHS["sru"]

    @property
    def categories(self) -> str:
        return self.base_url + PATHS["categories"]

    @property
    def oai_record(self) -> str:
        return self.base_url + PATHS["oai_record"]

    @property
    def pagination(self) -> str:
        return self.base_url + PATHS["pagination"]

    @property
    def toc(self) -> str:
        return self.base_url + PATHS["toc"]

    @property
    def issues(self) -> str:
        return self.base_url + PATHS["issues"]

    @property
    def content_search_occurrences(self) -> str:
        return self.base_url + PATHS["content_search_occurrences"]

    @property
    def content_search_positions(self) -> str:
        return self.base_url + PATHS["content_search_positions"]

    @property
    def alto(self) -> str:
        return self.base_url + PATHS["alto"]

    def text_document(self, ark: str) -> str:
        return self.base_url + PATHS["text_document"].format(ark=ark)

    def text_view(self, ark: str, view: int) -> str:
        return self.base_url + PATHS["text_view"].format(ark=ark, view=view)

    def iiif_image(self, ark: str, view: int) -> str:
        """Base URI of the IIIF Image API 3 service for one view."""
        return self.base_url + PATHS["iiif_image"].format(ark=ark, view=view)

    def iiif_presentation(self, ark: str) -> str:
        """Base URI of the IIIF Presentation API 3 resources of one document."""
        return self.base_url + PATHS["iiif_presentation"].format(ark=ark)

    def precomputed_image(self, ark: str, view: int, size: PrecomputedSize) -> str:
        return self.base_url + PATHS["precomputed_image"].format(ark=ark, view=view, size=size)
