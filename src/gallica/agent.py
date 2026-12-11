"""Machine-readable description of the SDK's public operations.

Signatures and return types are read from the code with :mod:`inspect`, so they
cannot drift from the implementation. Only the one-line description, the gateway
services used and a few usage constraints are written by hand.
"""

from __future__ import annotations

import inspect
from datetime import timedelta
from typing import TypedDict

from .routes import PATHS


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


_SRU = PATHS["sru"]
_ISSUES = PATHS["issues"]
_PAGINATION = PATHS["pagination"]
_OAI_RECORD = PATHS["oai_record"]
_ALTO = PATHS["alto"]
_TEXT_VIEW = PATHS["text_view"]
_CONTENT_SEARCH = (PATHS["content_search_occurrences"], PATHS["content_search_positions"])
_IIIF_IMAGE = PATHS["iiif_image"]
_PRESENTATION = PATHS["iiif_presentation"]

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
        (
            "ARKs are normalized and deduplicated, first-seen order kept",
            "also takes the result of search or search_all: the query and its report are recorded",
        ),
    ),
    (
        "search", "Gallica.search", "Run one SRU (CQL) query and return one page of records.",
        (_SRU,),
        (
            "maximum_records between 1 and 50",
            "an invalid query raises GallicaQueryError or a 500",
            "each record carries its absolute position and its ARK (uri)",
            "collapsing=False lists every record; total_uncollapsed gives that total",
        ),
    ),
    (
        "search_all", "Gallica.search_all", "Iterate over every record of an SRU query.", (_SRU,),
        (
            "page_size between 1 and 50",
            "pages are requested lazily",
            "raises GallicaIncompleteResultsError if the service stops early",
            "a record seen twice, or a total that changes, raises GallicaIncompleteResultsError",
            "an exhaustive walk asks the total again at the end (one more request)",
            "walk.report gives status, totals, times and anomalies once the walk ends",
        ),
    ),
    (
        "categories", "Gallica.categories", "Return refinement categories for an SRU query.",
        (PATHS["categories"],),
        ("counts are approximate", "the service returns at most 20 values per category"),
    ),
    (
        "document_page", "Document.page", "Create a handle for one view of a document (no request).",
        (), ("view numbers start at 1",),
    ),
    (
        "document_metadata", "Document.metadata", "Return the Dublin Core record of a document.",
        (_OAI_RECORD,),
        ("the raw XML is kept in raw_xml",),
    ),
    (
        "document_pagination", "Document.pagination", "Return the list of views and page labels.",
        (_PAGINATION,), ("view numbers start at 1",),
    ),
    (
        "document_fetch_metadata", "Document.fetch_metadata",
        "Document.metadata with the response it comes from.", (_OAI_RECORD,),
        ("returns a Fetched: value, content as received, url, retrieved_at, identity",),
    ),
    (
        "document_fetch_pagination", "Document.fetch_pagination",
        "Document.pagination with the response it comes from.", (_PAGINATION,),
        ("returns a Fetched: value, content as received, url, retrieved_at, identity",),
    ),
    (
        "document_fetch_iiif_manifest", "Document.fetch_iiif_manifest",
        "Document.iiif_manifest with the response it comes from.",
        (f"{_PRESENTATION}/manifest.json",),
        ("returns a Fetched: value, content as received, url, retrieved_at, identity",),
    ),
    (
        "document_page_count", "Document.page_count", "Return the number of image views.",
        (_PAGINATION,), (),
    ),
    (
        "document_toc", "Document.toc", "Return the table of contents (TEI or legacy HTML).",
        (PATHS["toc"],), ("the upstream representation is kept",),
    ),
    (
        "document_text", "Document.text", "Return the plain OCR text of the whole document.",
        (PATHS["text_document"],),
        (
            "deprecated by the BnF (DeprecationWarning): use Page.text per view",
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
        (_TEXT_VIEW,),
        (
            "a view without text returns an empty string",
            (
                "the service also answers a view that does not exist with an empty text; "
                "check page_count()"
            ),
        ),
    ),
    (
        "page_alto", "Page.alto", "Return the OCR of one view: text, lines, words with their place, and the ALTO XML.",
        (_ALTO, _PAGINATION, _TEXT_VIEW),
        (
            "a mislabelled ISO-8859-1 declaration is corrected",
            "a document without OCR raises GallicaNoOcrError: after an HTTP 500 only, two more requests (pagination and text) check it",
            "a view that does not exist raises GallicaNotFoundError",
        ),
    ),
    (
        "page_fetch_text", "Page.fetch_text", "Page.text with the response it comes from.",
        (_TEXT_VIEW,),
        ("returns a Fetched, with the encoding used and whether the response declared it",),
    ),
    (
        "page_fetch_alto", "Page.fetch_alto", "Page.alto with the response it comes from.",
        (_ALTO, _PAGINATION, _TEXT_VIEW),
        ("returns a Fetched; identity is partial: ALTO gives the ARK's number, not the ARK",),
    ),
    (
        "page_fetch_image", "Page.fetch_image", "Page.image with the response it comes from.",
        (f"{_IIIF_IMAGE}/{{region}}/{{size}}/0/default.{{fmt}}", f"{_IIIF_IMAGE}/info.json"),
        ("returns a Fetched; url gives the region and the size obtained",),
    ),
    (
        "page_iiif_alto", "Page.iiif_alto", "Return the ALTO published with the IIIF manifest.",
        (f"{_PRESENTATION}/f{{view}}/alto.xml",), (),
    ),
    (
        "page_evidence", "Page.evidence",
        "Locate every occurrence of a query on one view, with its IIIF region and permalink.",
        (PATHS["content_search_positions"], f"{_IIIF_IMAGE}/info.json"),
        (
            "two requests: ContentSearch positions, then info.json",
            "boxes are scaled from the page space to the image; different aspect ratios raise",
            "each Evidence carries the identity status of the responses",
        ),
    ),
    (
        "page_iiif_info", "Page.iiif_info", "Return the IIIF Image info.json of one view.",
        (f"{_IIIF_IMAGE}/info.json",), (),
    ),
    (
        "page_image", "Page.image", "Return one view, or a region of it, as an image through IIIF.",
        (f"{_IIIF_IMAGE}/{{region}}/{{size}}/0/default.{{fmt}}", f"{_IIIF_IMAGE}/info.json"),
        ("a whole view defaults to 1000 px wide, a region to full resolution up to 1500 px per side",
         "a region costs one info.json request per view", "IIIF transfers share a byte budget per minute"),
    ),
    (
        "page_tiles", "Page.tiles", "Return the regions that cover one view at full resolution.",
        (f"{_IIIF_IMAGE}/info.json",), ("pass each region to Page.image",),
    ),
    (
        "page_precomputed_image", "Page.precomputed_image", "Return a precomputed image of one view.",
        (PATHS["precomputed_image"],),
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
        "periodical_issues", "Periodical.issues", "Return every issue listed for one year.",
        (_ISSUES,),
        ("date is None when the service only knows the year or month, or contradicts itself (problem says why)",
         "listings are kept ten minutes per client"),
    ),
    (
        "periodical_all_issues", "Periodical.all_issues",
        "Return every issue, and whether the count is the one announced.",
        (_ISSUES,), ("one request per year",),
    ),
    (
        "periodical_issues_on", "Periodical.issues_on", "Return every issue published on one day.",
        (_ISSUES,), (),
    ),
    (
        "periodical_issue", "Periodical.issue", "Return the issue published on one day, or None.",
        (_ISSUES,), ("raises GallicaAmbiguousIssueError when several issues share the day; use issues_on",),
    ),
    (
        "corpus_fetch", "Corpus.fetch", "Download documents' artifacts into a directory, resumably.",
        (
            _OAI_RECORD,
            _PAGINATION,
            _TEXT_VIEW,
            _ALTO,
            f"{_IIIF_IMAGE}/full/{{width}},/0/default.jpg",
            f"{_PRESENTATION}/manifest.json",
        ),
        (
            "text, ALTO and images need views: view numbers or 'all'",
            "page-level artifacts first read the pagination; views beyond it fail as ViewNotFound",
            "a document without OCR has its text and ALTO recorded as absent once the pagination, the notice and up to three views agree",
            "the response as received is stored beside what is derived from it",
            "if the pagination fails, no page of that document is requested; resume retries",
            "files are fsynced and journaled one by one; resume checks size and SHA-256",
            "service errors are recorded per artifact; other exceptions propagate",
            "one writer per directory",
        ),
    ),
    (
        "corpus_fetch_iter", "Corpus.fetch_iter",
        "Like Corpus.fetch, yielding each document's result without keeping them.",
        (
            _OAI_RECORD,
            _PAGINATION,
            _TEXT_VIEW,
            _ALTO,
            f"{_IIIF_IMAGE}/full/{{width}},/0/default.jpg",
            f"{_PRESENTATION}/manifest.json",
        ),
        (
            "same artifacts, journal and resume as Corpus.fetch",
            "memory does not grow with the corpus: the journal is indexed in SQLite",
            "the directory stays locked until the iteration ends or the iterator is closed",
            "returns a CorpusRun that knows its run_id and plan_id before the first document",
        ),
    ),
    (
        "corpus_status", "Corpus.status",
        "Expected against stored artifacts of a corpus directory, document by document.",
        (),
        (
            "no request: reads runs.jsonl, artifacts.jsonl and the stored files",
            "expects what the plan of the last run asked for",
            "verify=True also checks the SHA-256 of every stored file",
        ),
    ),
    (
        "corpus_status_iter", "Corpus.status_iter",
        "Like Corpus.status, yielding each document's status without keeping them.",
        (),
        (
            "memory does not grow with the corpus",
            "returns a CorpusStatusWalk: plan and runs at once, counts and complete as it goes",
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
            default = parameter.default
            spec["default"] = str(default) if isinstance(default, timedelta) else default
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
