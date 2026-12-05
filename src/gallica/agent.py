"""Machine-readable description of the SDK's public operations.

Signatures and return types are read from the code with :mod:`inspect`, so they
cannot drift from the implementation. Only the one-line description, the gateway
services used and a few usage constraints are written by hand.
"""

from __future__ import annotations

import inspect
from typing import TypedDict


class ParameterSpec(TypedDict, total=False):
    name: str
    kind: str
    type: str
    required: bool
    default: object


class CapabilitySpec(TypedDict):
    id: str
    call: str
    description: str
    returns: str
    services: tuple[str, ...]
    parameters: tuple[ParameterSpec, ...]
    constraints: tuple[str, ...]


_SRU = "/recherche/sru/gallica/1.0.0/sru"
_ISSUES = "/date/periodique/gallica/1.0.0/Issues"
_PAGINATION = "/document/pagination/gallica/1.0.0/Pagination"
_CONTENT_SEARCH = (
    "/occurence/texte/gallica/1.0.0/ContentSearch",
    "/position/texte/gallica/1.0.0/ContentSearch",
)
_IIIF_IMAGE = "/image/iiif/gallica/1.0.0/image/v3/ark:/12148/{ark}/f{view}"
_PRESENTATION = "/presentation/iiif/gallica/1.0.0/presentation/v3/ark:/12148/{ark}"

# (id, call, description, gateway services, constraints)
_OPERATIONS: tuple[tuple[str, str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "document", "Gallica.document", "Create a handle for one document (no request).", (),
        ("accepts a bare ARK name, ark:/12148/... or a Gallica or gateway URL",),
    ),
    (
        "periodical", "Gallica.periodical", "Create a handle for a periodical title (no request).",
        (), ("use the title's ARK (cb...), not an issue ARK",),
    ),
    (
        "corpus", "Gallica.corpus", "Create a resumable corpus from ARKs (no request).", (),
        ("ARKs are normalized and deduplicated, first-seen order kept",),
    ),
    (
        "search", "Gallica.search", "Run one SRU (CQL) query and return one page of records.",
        (_SRU,),
        ("maximum_records between 1 and 50", "an invalid query raises GallicaQueryError or a 500"),
    ),
    (
        "search_all", "Gallica.search_all", "Iterate over every record of an SRU query.", (_SRU,),
        (
            "page_size between 1 and 50",
            "pages are requested lazily",
            "raises GallicaIncompleteResultsError if the service stops early",
        ),
    ),
    (
        "categories", "Gallica.categories", "Return refinement categories for an SRU query.",
        ("/recherche/sru/gallica/1.0.0/categories",),
        ("counts are approximate", "the service returns at most 20 values per category"),
    ),
    (
        "document_page", "Document.page", "Create a handle for one view of a document (no request).",
        (), ("view numbers start at 1",),
    ),
    (
        "document_metadata", "Document.metadata", "Return the Dublin Core record of a document.",
        ("/document/oaidc/gallica/1.0.0/OAIRecord",),
        ("the raw XML is kept in raw_xml",),
    ),
    (
        "document_pagination", "Document.pagination", "Return the list of views and page labels.",
        (_PAGINATION,), ("view numbers start at 1",),
    ),
    (
        "document_page_count", "Document.page_count", "Return the number of image views.",
        (_PAGINATION,), (),
    ),
    (
        "document_toc", "Document.toc", "Return the table of contents (TEI or legacy HTML).",
        ("/document/tdm/gallica/1.0.0/Toc",), ("the upstream representation is kept",),
    ),
    (
        "document_text", "Document.text", "Return the plain OCR text of the whole document.",
        ("/texte/brut/gallica/1.0.0/ark:/12148/{ark}.texteBrut",),
        (
            "the whole document in one response; prefer Page.text per view",
            (
                "pages are separated by \\f, but views without text are skipped, "
                "so pieces do not match view numbers"
            ),
        ),
    ),
    (
        "document_search_text", "Document.search_text", "Search the OCR of one document (one page of hits).",
        _CONTENT_SEARCH,
        (
            "item.view is the view number of item.page_id ('PAG_64' -> 64)",
            "page= takes a view number; only then do hits carry word rectangles and alto_id",
            "the raw payload is kept in raw_xml",
        ),
    ),
    (
        "document_search_text_all", "Document.search_text_all", "Iterate over every OCR hit in one document.",
        _CONTENT_SEARCH,
        ("raises GallicaIncompleteResultsError if the service stops early",),
    ),
    (
        "document_iiif_manifest", "Document.iiif_manifest", "Return the IIIF Presentation 3 manifest.",
        (f"{_PRESENTATION}/manifest.json",), ("the raw JSON is kept in raw_json",),
    ),
    (
        "page_text", "Page.text", "Return the plain OCR text of one view.",
        ("/texte/brut/gallica/1.0.0/ark:/12148/{ark}/f{view}.texteBrut",),
        (
            "a view without text returns an empty string",
            (
                "the service also answers a view that does not exist with an empty text; "
                "check page_count()"
            ),
        ),
    ),
    (
        "page_alto", "Page.alto", "Return the ALTO XML of one view, as bytes.",
        ("/texte/ocr/gallica/1.0.0/RequestDigitalElement",),
        ("a mislabelled ISO-8859-1 declaration is corrected", "the gateway answers a view without ALTO, or one that does not exist, with HTTP 500 (GallicaServerError, not retryable)"),
    ),
    (
        "page_iiif_alto", "Page.iiif_alto", "Return the ALTO published with the IIIF manifest, as bytes.",
        (f"{_PRESENTATION}/f{{view}}/alto.xml",), (),
    ),
    (
        "page_iiif_info", "Page.iiif_info", "Return the IIIF Image info.json of one view.",
        (f"{_IIIF_IMAGE}/info.json",), (),
    ),
    (
        "page_image", "Page.image", "Return one view as an image through IIIF.",
        (f"{_IIIF_IMAGE}/full/{{width}},/0/default.{{fmt}}",),
        ("width defaults to 1000 px", "IIIF transfers share a byte budget per minute"),
    ),
    (
        "page_precomputed_image", "Page.precomputed_image", "Return a precomputed image of one view.",
        ("/image/gallica/1.0.0/ark:/12148/{ark}/f{view}.{size}",),
        ("size is thumbnail, lowres, medres or highres",),
    ),
    (
        "search_results_write_jsonl", "SearchResults.write_jsonl",
        "Write the records of one result page to a JSON Lines file (no request).", (),
        ("one line per record; parent directories are created; the file is overwritten",),
    ),
    (
        "periodical_years", "Periodical.years", "Return the years for which issues are listed.",
        (_ISSUES,), (),
    ),
    (
        "periodical_issues", "Periodical.issues", "Return every (date, issue) of one year.",
        (_ISSUES,), ("listings are cached per client",),
    ),
    (
        "periodical_issues_on", "Periodical.issues_on", "Return every issue published on one date.",
        (_ISSUES,), (),
    ),
    (
        "periodical_issue", "Periodical.issue", "Return the issue published on one date, or None.",
        (_ISSUES,), ("raises GallicaError when several issues share the date; use issues_on",),
    ),
    (
        "corpus_fetch", "Corpus.fetch", "Download documents' artifacts into a directory, resumably.",
        (
            "/document/oaidc/gallica/1.0.0/OAIRecord",
            _PAGINATION,
            "/texte/brut/gallica/1.0.0/ark:/12148/{ark}/f{view}.texteBrut",
            "/texte/ocr/gallica/1.0.0/RequestDigitalElement",
            f"{_IIIF_IMAGE}/full/{{width}},/0/default.jpg",
        ),
        (
            "text, ALTO and images need views: view numbers or 'all'",
            "page-level artifacts first read the pagination; views beyond it fail as ViewNotFound",
            "if the pagination fails, no page of that document is requested; resume retries",
            "files are fsynced and journaled one by one; resume checks size and SHA-256",
            "service errors are recorded per artifact; other exceptions propagate",
            "one writer per directory",
        ),
    ),
)


def _owners() -> dict[str, type]:
    from .client import Gallica
    from .corpus import Corpus
    from .document import Document, Page
    from .models import SearchResults
    from .periodical import Periodical

    return {
        "Gallica": Gallica,
        "Document": Document,
        "Page": Page,
        "Periodical": Periodical,
        "Corpus": Corpus,
        "SearchResults": SearchResults,
    }


def _annotation(value: object) -> str:
    if value is inspect.Parameter.empty:
        return "object"
    return value if isinstance(value, str) else inspect.formatannotation(value)


def _parameters(signature: inspect.Signature) -> tuple[ParameterSpec, ...]:
    specs: list[ParameterSpec] = []
    for parameter in signature.parameters.values():
        if parameter.name in {"self", "cls"}:
            continue
        spec: ParameterSpec = {
            "name": parameter.name,
            "kind": "keyword" if parameter.kind is parameter.KEYWORD_ONLY else "positional",
            "type": _annotation(parameter.annotation),
            "required": parameter.default is inspect.Parameter.empty,
        }
        if parameter.default is not inspect.Parameter.empty:
            spec["default"] = parameter.default
        specs.append(spec)
    return tuple(specs)


def capabilities() -> tuple[CapabilitySpec, ...]:
    """Describe every public operation: call, signature, services and constraints."""
    owners = _owners()
    result: list[CapabilitySpec] = []
    for identifier, call, description, services, constraints in _OPERATIONS:
        owner_name, method_name = call.split(".")
        signature = inspect.signature(getattr(owners[owner_name], method_name))
        result.append(
            {
                "id": identifier,
                "call": call,
                "description": description,
                "returns": _annotation(signature.return_annotation),
                "services": services,
                "parameters": _parameters(signature),
                "constraints": constraints,
            }
        )
    return tuple(result)
