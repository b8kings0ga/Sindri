from __future__ import annotations

from sindri_structure.models import Catalog, StructureRequest
from sindri_structure.planner import optimize


def _optimize(request_data: dict, catalog_data: dict) -> dict:
    return optimize(StructureRequest.model_validate(request_data), Catalog.model_validate(catalog_data))


def test_optimization_is_deterministic_ranked_and_capped(request_data: dict, catalog_data: dict) -> None:
    first = _optimize(request_data, catalog_data)
    second = _optimize(request_data, catalog_data)
    assert first == second
    assert len(first["candidates"]) == 3
    assert first["examined_candidates"] <= 5000
    objectives = [
        (candidate["estimated_cost_cny"], candidate["part_count"], candidate["estimated_mass_kg"])
        for candidate in first["candidates"]
    ]
    assert objectives == sorted(objectives)
    assert len({candidate["id"] for candidate in first["candidates"]}) == 3
    assert all(candidate["status"] == "UNVERIFIED" for candidate in first["candidates"])


def test_candidate_limit_is_obeyed(mutable_request: dict, catalog_data: dict) -> None:
    mutable_request["optimization"]["max_candidates"] = 2
    result = _optimize(mutable_request, catalog_data)
    assert result["examined_candidates"] == 2


def test_hard_keepout_constraint_can_make_request_infeasible(mutable_request: dict, catalog_data: dict) -> None:
    mutable_request["keepout_zones"] = [{
        "id": "whole-frame", "min_x_mm": -1, "max_x_mm": 901,
        "min_y_mm": -1, "max_y_mm": 701, "min_z_mm": -1, "max_z_mm": 501,
    }]
    result = _optimize(mutable_request, catalog_data)
    assert result["status"] == "INFEASIBLE"
    assert result["rejected_reasons"]["keepout:whole-frame"] > 0


def test_standard_brackets_are_preferred_over_printed_requirements(request_data: dict, catalog_data: dict) -> None:
    result = _optimize(request_data, catalog_data)
    assert all(not candidate["printed_connector_requirements"] for candidate in result["candidates"])
    assert all(joint["connection_id"] for joint in result["candidates"][0]["joints"])


def test_missing_standard_bracket_only_emits_blocked_print_requirement(mutable_request: dict, mutable_catalog: dict) -> None:
    mutable_request["allowed_profile_series"] = ["3030"]
    mutable_catalog["connections"] = [
        connection for connection in mutable_catalog["connections"]
        if not (connection["kind"] == "corner-bracket" and "3030" in connection["compatible_series"])
    ]
    result = _optimize(mutable_request, mutable_catalog)
    assert result["candidates"]
    candidate = result["candidates"][0]
    assert candidate["status"] == "BLOCKED_PRINTED_CONNECTOR"
    assert candidate["printed_connector_requirements"]
    assert all(item["status"] == "blocked" for item in candidate["printed_connector_requirements"])
