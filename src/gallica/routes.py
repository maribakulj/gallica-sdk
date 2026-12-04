"""URLs of the BnF API gateway services used by the SDK.

All requests go through the official gateway (``https://openapi.bnf.fr``). The
``gallica.bnf.fr`` website is not used for programmatic access.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

GATEWAY_URL = "https://openapi.bnf.fr"
ARK_NAAN = "12148"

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
        return f"{self.base_url}/recherche/sru/gallica/1.0.0/sru"

    @property
    def categories(self) -> str:
        return f"{self.base_url}/recherche/sru/gallica/1.0.0/categories"

    @property
    def oai_record(self) -> str:
        return f"{self.base_url}/document/oaidc/gallica/1.0.0/OAIRecord"

    @property
    def pagination(self) -> str:
        return f"{self.base_url}/document/pagination/gallica/1.0.0/Pagination"

    @property
    def toc(self) -> str:
        return f"{self.base_url}/document/tdm/gallica/1.0.0/Toc"

    @property
    def issues(self) -> str:
        return f"{self.base_url}/date/periodique/gallica/1.0.0/Issues"

    @property
    def content_search_occurrences(self) -> str:
        return f"{self.base_url}/occurence/texte/gallica/1.0.0/ContentSearch"

    @property
    def content_search_positions(self) -> str:
        return f"{self.base_url}/position/texte/gallica/1.0.0/ContentSearch"

    @property
    def alto(self) -> str:
        return f"{self.base_url}/texte/ocr/gallica/1.0.0/RequestDigitalElement"

    def text_document(self, ark: str) -> str:
        return f"{self.base_url}/texte/brut/gallica/1.0.0/ark:/{ARK_NAAN}/{ark}.texteBrut"

    def text_view(self, ark: str, view: int) -> str:
        return f"{self.base_url}/texte/brut/gallica/1.0.0/ark:/{ARK_NAAN}/{ark}/f{view}.texteBrut"

    def iiif_image(self, ark: str, view: int) -> str:
        """Base URI of the IIIF Image API 3 service for one view."""
        return f"{self.base_url}/image/iiif/gallica/1.0.0/image/v3/ark:/{ARK_NAAN}/{ark}/f{view}"

    def iiif_presentation(self, ark: str) -> str:
        """Base URI of the IIIF Presentation API 3 resources of one document."""
        return (
            f"{self.base_url}/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/{ARK_NAAN}/{ark}"
        )

    def precomputed_image(self, ark: str, view: int, size: PrecomputedSize) -> str:
        return f"{self.base_url}/image/gallica/1.0.0/ark:/{ARK_NAAN}/{ark}/f{view}.{size}"
