from __future__ import annotations

import inspect
import json
from pathlib import Path

from gallica import Corpus, Document, Gallica, Page, Periodical, SearchResults
from gallica.agent import capabilities
from gallica.routes import GATEWAY_URL, PRECOMPUTED_SIZES, Routes

PUBLIC_CLASSES: dict[str, type] = {
    "Gallica": Gallica,
    "Document": Document,
    "Page": Page,
    "Periodical": Periodical,
    "Corpus": Corpus,
    "SearchResults": SearchResults,
}


def test_capabilities_are_unique_json_serializable_and_exposed() -> None:
    specs = capabilities()
    ids = [spec["id"] for spec in specs]
    assert len(ids) == len(set(ids))
    assert Gallica.capabilities() == specs
    assert len(json.loads(json.dumps(specs))) == len(specs)


def test_every_public_method_is_described() -> None:
    described = {spec["call"] for spec in capabilities()}
    public = {
        f"{name}.{member}"
        for name, owner in PUBLIC_CLASSES.items()
        for member, value in vars(owner).items()
        if not member.startswith("_") and inspect.isfunction(value)
    }
    ignored = {"Gallica.close", "Gallica.capabilities"}
    assert public - ignored <= described, sorted(public - ignored - described)


def test_parameters_are_read_from_the_code() -> None:
    for spec in capabilities():
        class_name, method_name = spec["call"].split(".", 1)
        signature = inspect.signature(getattr(PUBLIC_CLASSES[class_name], method_name))
        expected = [name for name in signature.parameters if name not in {"self", "cls"}]
        assert [parameter["name"] for parameter in spec["parameters"]] == expected, spec["call"]


def _route_paths() -> set[str]:
    routes = Routes()
    ark, view = "bpt6k1", 2
    urls = {
        routes.sru,
        routes.categories,
        routes.oai_record,
        routes.pagination,
        routes.toc,
        routes.issues,
        routes.content_search_occurrences,
        routes.content_search_positions,
        routes.alto,
        routes.text_document(ark),
        routes.text_view(ark, view),
        routes.iiif_image(ark, view),
        routes.iiif_presentation(ark),
        *(routes.precomputed_image(ark, view, size) for size in PRECOMPUTED_SIZES),
    }
    return {url.removeprefix(GATEWAY_URL) for url in urls}


def test_declared_services_are_gateway_routes() -> None:
    paths = _route_paths()
    values = {"{ark}": "bpt6k1", "{view}": "2", "{width}": "1000", "{fmt}": "jpg", "{size}": "thumbnail"}
    for spec in capabilities():
        for service in spec["services"]:
            concrete = service
            for placeholder, value in values.items():
                concrete = concrete.replace(placeholder, value)
            assert any(concrete.startswith(path) for path in paths), (spec["id"], service)


def test_recipes_only_reference_known_capabilities() -> None:
    recipes = Path(__file__).resolve().parents[1] / "agent" / "recipes.json"
    payload = json.loads(recipes.read_text(encoding="utf-8"))
    known = {spec["id"] for spec in capabilities()}
    assert payload["recipes"]
    for recipe in payload["recipes"]:
        assert recipe["capabilities"]
        assert set(recipe["capabilities"]) <= known, recipe["id"]
