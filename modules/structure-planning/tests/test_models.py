from __future__ import annotations

import pytest
from pydantic import ValidationError

from sindri_structure.models import Catalog, StructureRequest


def test_example_request_is_numeric_and_non_human_support(request_data: dict) -> None:
    request = StructureRequest.model_validate(request_data)
    assert request.metadata.human_support is False
    assert request.supports[0].id == "support-fl"


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda value: value["metadata"].update(human_support=True), "human-support"),
        (lambda value: value["supports"].append(value["supports"][0]), "duplicate support"),
        (lambda value: value.update(supports=[]), "at least 4"),
        (lambda value: value.update(load_cases=[]), "at least 1"),
        (lambda value: value["mounting_points"][0].update(y_mm=699), "top plane"),
        (lambda value: value["load_cases"][0]["point_loads"][0].update(fy_n=0), "nonzero"),
        (lambda value: value["optimization"].update(max_candidates=5001), "less than or equal to 5000"),
    ],
)
def test_invalid_requests_are_rejected(mutable_request: dict, mutate, message: str) -> None:
    mutate(mutable_request)
    with pytest.raises(ValidationError, match=message):
        StructureRequest.model_validate(mutable_request)


def test_catalog_references_and_duplicate_ids_are_checked(mutable_catalog: dict) -> None:
    mutable_catalog["connections"][0]["fastener_id"] = "missing"
    with pytest.raises(ValidationError, match="unknown fastener"):
        Catalog.model_validate(mutable_catalog)


def test_catalog_rejects_impossible_section_geometry(mutable_catalog: dict) -> None:
    mutable_catalog["profiles"][0]["area_mm2"] = 9999
    with pytest.raises(ValidationError, match="area exceeds"):
        Catalog.model_validate(mutable_catalog)


def test_generic_catalog_is_never_verified(catalog_data: dict) -> None:
    catalog = Catalog.model_validate(catalog_data)
    assert catalog.verified is False
    assert all(not profile.verified for profile in catalog.profiles)
