from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import fields
from datetime import timedelta

import gallica
from gallica import (
    Categories,
    CategoryValue,
    ContentSearchItem,
    ContentSearchMatch,
    ContentSearchResults,
    Corpus,
    CorpusAbsence,
    CorpusArtifactFailure,
    CorpusArtifactRecord,
    CorpusArtifactState,
    CorpusDocumentStatus,
    CorpusItemResult,
    CorpusReport,
    CorpusStatusReport,
    Document,
    DocumentMetadata,
    DublinCoreRecord,
    Gallica,
    IIIFImageInfo,
    IIIFPresentationManifest,
    Page,
    Pagination,
    PaginationPage,
    Periodical,
    SearchRecord,
    SearchResults,
    TocDocument,
)

EXPECTED_ROOT_EXPORTS = (
    "CATEGORY_CQL_FIELDS",
    "DEFAULT_INTERVALS",
    "AltoBlock",
    "AltoBox",
    "AltoLine",
    "AltoPage",
    "AltoWord",
    "CapabilitySpec",
    "Categories",
    "CategoryValue",
    "ContentSearchItem",
    "ContentSearchMatch",
    "ContentSearchResults",
    "CoordinateSpace",
    "Corpus",
    "CorpusAbsence",
    "CorpusArtifactFailure",
    "CorpusArtifactRecord",
    "CorpusArtifactState",
    "CorpusDocumentStatus",
    "CorpusItemResult",
    "CorpusLockedError",
    "CorpusReport",
    "CorpusRun",
    "CorpusStatusReport",
    "CorpusStatusWalk",
    "Document",
    "DocumentMetadata",
    "DublinCoreRecord",
    "Evidence",
    "Fetched",
    "Gallica",
    "GallicaAccessError",
    "GallicaAmbiguousIssueError",
    "GallicaBlockedError",
    "GallicaConnectionError",
    "GallicaError",
    "GallicaGoneError",
    "GallicaHTTPError",
    "GallicaIdentityError",
    "GallicaIncompleteResultsError",
    "GallicaNoOcrError",
    "GallicaNotFoundError",
    "GallicaQueryError",
    "GallicaRateLimitError",
    "GallicaRedirectError",
    "GallicaResponseError",
    "GallicaServerError",
    "GeometryError",
    "IIIFCanvas",
    "IIIFImageInfo",
    "IIIFPresentationManifest",
    "IdentityEvidence",
    "IdentityScope",
    "IdentityStatus",
    "Issue",
    "IssueList",
    "Page",
    "Pagination",
    "PaginationPage",
    "Periodical",
    "RateLimiter",
    "Region",
    "ResourceRef",
    "Rights",
    "SearchRecord",
    "SearchReport",
    "SearchResults",
    "SearchStatus",
    "SearchWalk",
    "TocDocument",
    "TocEntry",
    "TocTarget",
    "Transport",
    "__version__",
    "capabilities",
    "cql_quote",
    "shared_rate_limiter",
)

EXPECTED_MODEL_FIELDS: tuple[tuple[type[object], tuple[str, ...]], ...] = (
    (DublinCoreRecord, ("fields", "languages")),
    (SearchRecord, ("position", "ark", "dublin_core", "extra", "problem")),
    (
        SearchResults,
        (
            "query",
            "total",
            "records",
            "raw_xml",
            "start_record",
            "next_record_position",
            "total_uncollapsed",
        ),
    ),
    (CategoryValue, ("category", "clean_value", "approximate_count", "label")),
    (Categories, ("query", "values", "raw_json")),
    (
        DocumentMetadata,
        (
            "ark",
            "record",
            "indexing_mode",
            "ocr_quality",
            "raw_xml",
            "identity",
            "datestamp",
            "set_specs",
            "document_type",
            "provenance",
            "first_indexation_date",
            "announced_views",
            "catalogue_ark",
            "visibility_rights",
        ),
    ),
    (PaginationPage, ("number", "order", "view", "pagination_type", "legend", "width", "height")),
    (
        Pagination,
        (
            "first_displayed_page",
            "has_toc",
            "toc_location",
            "has_content",
            "digital_id",
            "image_views",
            "audio_views",
            "pages",
            "raw_xml",
            "identity",
            "raw_content",
            "anomalies",
        ),
    ),
    (TocDocument, ("format", "raw", "well_formed", "entries", "identity", "unread_links")),
    (
        IIIFPresentationManifest,
        ("identifier", "context", "raw_json", "identity", "canvases", "rights"),
    ),
    (
        IIIFImageInfo,
        (
            "identifier",
            "context",
            "protocol",
            "profile",
            "width",
            "height",
            "raw_json",
            "identity",
        ),
    ),
    (ContentSearchMatch, ("alto_id", "hpos", "vpos", "width", "height")),
    (
        ContentSearchItem,
        ("page_id", "content_html", "alto_id", "score", "page_width", "page_height", "matches"),
    ),
    (ContentSearchResults, ("query", "total", "items", "raw_xml", "identity")),
    (
        CorpusArtifactRecord,
        (
            "kind",
            "path",
            "fingerprint",
            "sha256",
            "size",
            "parameters",
            "sdk_version",
            "ark",
            "source_url",
            "media_type",
            "retrieved_at",
            "run_id",
            "version",
            "outcome",
            "received_path",
            "received_sha256",
            "received_size",
            "transformation",
            "identity",
            "identity_scopes",
            "encoding",
            "encoding_declared",
            "ocr_date",
            "ocr_software",
            "headers",
        ),
    ),
    (
        CorpusArtifactFailure,
        (
            "kind",
            "path",
            "fingerprint",
            "parameters",
            "error_type",
            "message",
            "retryable",
            "status_code",
            "sdk_version",
            "run_id",
        ),
    ),
    (
        CorpusItemResult,
        (
            "ark",
            "status",
            "metadata_path",
            "text_paths",
            "alto_paths",
            "image_paths",
            "artifacts",
            "failure_details",
            "error",
            "temporal",
            "iiif_manifest_path",
            "absences",
        ),
    ),
    (
        CorpusAbsence,
        ("ark", "kind", "reason", "evidence", "views", "run_id", "checked_at", "probed_views"),
    ),
    (CorpusReport, ("items", "manifest_path", "journal_path", "run_id", "plan_id")),
    (
        CorpusArtifactState,
        ("kind", "path", "state", "error_type", "retryable", "run_id", "version"),
    ),
    (CorpusDocumentStatus, ("ark", "artifacts", "temporal")),
    (CorpusStatusReport, ("plan_id", "plan", "runs", "documents", "selection")),
)


def _parameter_shape(callable_: Callable[..., object]) -> tuple[tuple[str, str, object], ...]:
    shape: list[tuple[str, str, object]] = []
    for parameter in inspect.signature(callable_).parameters.values():
        if parameter.name in {"self", "cls"}:
            continue
        default: object
        if parameter.default is inspect.Parameter.empty:
            default = "<required>"
        else:
            default = parameter.default
        shape.append((parameter.name, parameter.kind.name, default))
    return tuple(shape)


def test_root_exports_are_the_audited_release_surface() -> None:
    assert tuple(gallica.__all__) == EXPECTED_ROOT_EXPORTS
    for name in EXPECTED_ROOT_EXPORTS:
        assert hasattr(gallica, name), name


def test_typed_result_fields_are_the_audited_release_schema() -> None:
    for model, expected in EXPECTED_MODEL_FIELDS:
        assert tuple(field.name for field in fields(model)) == expected, model.__name__


def test_core_constructor_and_factory_shapes_are_stable() -> None:
    assert _parameter_shape(Gallica) == (
        ("transport", "KEYWORD_ONLY", None),
        ("base_url", "KEYWORD_ONLY", "https://openapi.bnf.fr"),
        ("strict", "KEYWORD_ONLY", False),
        ("application", "KEYWORD_ONLY", None),
    )
    assert _parameter_shape(Gallica.close) == ()
    assert _parameter_shape(Gallica.capabilities) == ()
    assert _parameter_shape(Gallica.document) == (("ark", "POSITIONAL_OR_KEYWORD", "<required>"),)
    assert _parameter_shape(Gallica.periodical) == (("ark", "POSITIONAL_OR_KEYWORD", "<required>"),)
    assert _parameter_shape(Gallica.corpus) == (("arks", "POSITIONAL_OR_KEYWORD", "<required>"),)


def test_search_shapes_are_stable() -> None:
    assert _parameter_shape(Gallica.search) == (
        ("query", "POSITIONAL_OR_KEYWORD", "<required>"),
        ("start_record", "KEYWORD_ONLY", 1),
        ("maximum_records", "KEYWORD_ONLY", 50),
        ("collapsing", "KEYWORD_ONLY", True),
    )
    assert _parameter_shape(Gallica.categories) == (
        ("query", "POSITIONAL_OR_KEYWORD", "<required>"),
    )
    assert _parameter_shape(Gallica.search_all) == (
        ("query", "POSITIONAL_OR_KEYWORD", "<required>"),
        ("limit", "KEYWORD_ONLY", None),
        ("page_size", "KEYWORD_ONLY", 50),
        ("collapsing", "KEYWORD_ONLY", True),
        ("start_record", "KEYWORD_ONLY", 1),
    )


def test_document_and_page_shapes_are_stable() -> None:
    for method in (
        Document.metadata,
        Document.pagination,
        Document.page_count,
        Document.toc,
        Document.iiif_manifest,
        Document.text,
        Page.text,
        Page.alto,
        Page.iiif_info,
    ):
        assert _parameter_shape(method) == ()

    assert _parameter_shape(Document.search_text) == (
        ("query", "POSITIONAL_OR_KEYWORD", "<required>"),
        ("page", "KEYWORD_ONLY", None),
        ("start_result", "KEYWORD_ONLY", None),
    )
    assert _parameter_shape(Document.search_text_all) == (
        ("query", "POSITIONAL_OR_KEYWORD", "<required>"),
        ("page", "KEYWORD_ONLY", None),
        ("limit", "KEYWORD_ONLY", None),
    )
    assert _parameter_shape(Document.page) == (
        ("number", "POSITIONAL_OR_KEYWORD", "<required>"),
    )
    assert _parameter_shape(Page.image) == (
        ("region", "KEYWORD_ONLY", None),
        ("width", "KEYWORD_ONLY", None),
        ("height", "KEYWORD_ONLY", None),
        ("fmt", "KEYWORD_ONLY", "jpg"),
    )


def test_result_helper_shapes_are_stable() -> None:
    assert _parameter_shape(DublinCoreRecord.values) == (
        ("name", "POSITIONAL_OR_KEYWORD", "<required>"),
        ("lang", "KEYWORD_ONLY", None),
    )
    assert _parameter_shape(DublinCoreRecord.first) == (
        ("name", "POSITIONAL_OR_KEYWORD", "<required>"),
        ("lang", "KEYWORD_ONLY", None),
    )
    assert _parameter_shape(DublinCoreRecord.as_dict) == ()
    assert _parameter_shape(SearchResults.write_jsonl) == (
        ("path", "POSITIONAL_OR_KEYWORD", "<required>"),
    )
    assert _parameter_shape(Categories.for_category) == (
        ("category", "POSITIONAL_OR_KEYWORD", "<required>"),
    )


def test_periodical_and_corpus_shapes_are_stable() -> None:
    assert _parameter_shape(Periodical.issue) == (
        ("when", "POSITIONAL_OR_KEYWORD", "<required>"),
    )
    assert _parameter_shape(Corpus.fetch) == (
        ("output", "POSITIONAL_OR_KEYWORD", "<required>"),
        ("metadata", "KEYWORD_ONLY", True),
        ("text", "KEYWORD_ONLY", False),
        ("alto", "KEYWORD_ONLY", False),
        ("images", "KEYWORD_ONLY", False),
        ("iiif_manifest", "KEYWORD_ONLY", False),
        ("views", "KEYWORD_ONLY", None),
        ("image_width", "KEYWORD_ONLY", 1000),
        ("resume", "KEYWORD_ONLY", True),
        ("max_age", "KEYWORD_ONLY", None),
        ("revalidate", "KEYWORD_ONLY", "never"),
        ("max_pause", "KEYWORD_ONLY", timedelta(hours=1)),
    )
