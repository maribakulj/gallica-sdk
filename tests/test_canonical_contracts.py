from __future__ import annotations

import inspect
import json

import pytest

from gallica import Corpus, Document, Gallica, Page, Periodical, capabilities, operational_contract

CLASSES = {
    "Gallica": Gallica,
    "Document": Document,
    "Page": Page,
    "Periodical": Periodical,
    "Corpus": Corpus,
}


def test_export_preserves_actual_signature_facts() -> None:
    for spec in capabilities():
        owner, method = spec["call"].split(".")
        signature = inspect.signature(getattr(CLASSES[owner], method))
        parameters = [p for p in signature.parameters.values() if p.name not in {"self", "cls"}]
        assert [p["name"] for p in spec["parameters"]] == [p.name for p in parameters]
        assert spec["returns"] == signature.return_annotation
        for parameter, declared in zip(parameters, spec["parameters"], strict=True):
            assert declared["kind"] == parameter.kind.name
            assert declared["type"] == (
                "datetime.date" if parameter.annotation == "date" else parameter.annotation
            )
            required = parameter.default is inspect.Parameter.empty
            assert declared["required"] is required
            if required:
                assert "default" not in declared
            else:
                assert declared["default"] == parameter.default


def test_changed_python_default_is_reflected_without_editing_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def replacement(self, *, width: int = 321, fmt: str = "jpg") -> bytes:
        raise AssertionError("signature inspection must not invoke the operation")

    monkeypatch.setattr(Page, "image", replacement)
    params = operational_contract("page_image")["parameters"]
    width = next(item for item in params if item["name"] == "width")
    assert width["default"] == 321
    assert width["kind"] == "KEYWORD_ONLY"


def test_numeric_bounds_and_service_conditions_are_machine_readable() -> None:
    search = operational_contract("search")
    maximum = next(p for p in search["parameters"] if p["name"] == "maximum_records")
    assert maximum["bounds"] == {"minimum": 1, "maximum": 50}
    assert search["service_requirements"] == ({"service": "sru"},)
    corpus = operational_contract("corpus_fetch")
    assert corpus["service_requirements"] == (
        {"service": "oai-record", "when_parameter": "metadata", "equals": True},
        {"service": "text", "when_parameter": "text", "equals": True},
        {"service": "alto", "when_parameter": "alto", "equals": True},
        {"service": "iiif-image", "when_parameter": "images", "equals": True},
    )
    assert operational_contract("document_view")["service_requirements"] == ()
    assert {item["service"] for item in corpus["service_requirements"]} == {
        item["id"] for item in corpus["services"]
    }
    json.dumps(corpus)


def test_conditions_reference_real_boolean_parameters() -> None:
    for spec in capabilities():
        contract = operational_contract(spec["id"])
        parameters = {p["name"]: p for p in spec["parameters"]}
        for requirement in contract["service_requirements"]:
            if "when_parameter" in requirement:
                assert parameters[requirement["when_parameter"]]["type"] == "bool"
                assert isinstance(requirement["equals"], bool)


def test_export_mutation_does_not_change_signature_or_bounds() -> None:
    first = next(item for item in capabilities() if item["id"] == "search")
    parameter = next(p for p in first["parameters"] if p["name"] == "maximum_records")
    parameter["default"] = 999
    parameter["bounds"]["maximum"] = 999
    second = next(item for item in capabilities() if item["id"] == "search")
    actual = next(p for p in second["parameters"] if p["name"] == "maximum_records")
    assert actual["default"] == 50
    assert actual["bounds"]["maximum"] == 50
