from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
import trimesh

from sindri_structure.artifacts import write_optimization, write_selection
from sindri_structure.models import Catalog, StructureRequest
from sindri_structure.planner import optimize


def _result(request_data: dict, catalog_data: dict) -> dict:
    return optimize(StructureRequest.model_validate(request_data), Catalog.model_validate(catalog_data))


def test_selection_exports_all_canonical_artifacts(tmp_path: Path, request_data: dict, catalog_data: dict) -> None:
    result = _result(request_data, catalog_data)
    optimization_dir = tmp_path / "optimization"
    write_optimization(result, optimization_dir)
    selected_dir = tmp_path / "selected"
    candidate = write_selection(optimization_dir / "optimization.json", result["candidates"][0]["id"], selected_dir)

    expected = {
        "plan.json", "bom.json", "cut-list.csv", "assembly.json", "preview.glb",
        "fem-input.yaml", "screening.json", "printed-connectors.json",
    }
    assert expected == {path.name for path in selected_dir.iterdir()}
    plan = json.loads((selected_dir / "plan.json").read_text())
    bom = json.loads((selected_dir / "bom.json").read_text())
    assembly = json.loads((selected_dir / "assembly.json").read_text())
    assert plan["candidate_id"] == candidate["id"]
    assert sum(item["quantity"] for item in bom["items"] if item["kind"] == "profile") == len(candidate["members"])
    assert assembly["steps"][-1]["depends_on"] == ["install-bracing"]
    with (selected_dir / "cut-list.csv").open(newline="") as handle:
        cuts = list(csv.DictReader(handle))
    assert len(cuts) == len(candidate["members"])
    scene = trimesh.load(selected_dir / "preview.glb", force="scene")
    assert len(scene.geometry) > len(candidate["members"])


def test_printed_connector_selection_has_requirement_but_no_fem(
    tmp_path: Path, mutable_request: dict, mutable_catalog: dict,
) -> None:
    mutable_request["allowed_profile_series"] = ["3030"]
    mutable_catalog["connections"] = [
        connection for connection in mutable_catalog["connections"]
        if not (connection["kind"] == "corner-bracket" and "3030" in connection["compatible_series"])
    ]
    result = _result(mutable_request, mutable_catalog)
    optimization_dir = tmp_path / "optimization"
    write_optimization(result, optimization_dir)
    selected_dir = tmp_path / "selected"
    write_selection(optimization_dir / "optimization.json", result["candidates"][0]["id"], selected_dir)
    requirements = json.loads((selected_dir / "printed-connectors.json").read_text())
    assert requirements["requirements"]
    assert not (selected_dir / "fem-input.yaml").exists()


def test_outputs_are_atomic_and_existing_directory_is_not_overwritten(
    tmp_path: Path, request_data: dict, catalog_data: dict,
) -> None:
    target = tmp_path / "optimization"
    result = _result(request_data, catalog_data)
    write_optimization(result, target)
    original = (target / "optimization.json").read_bytes()
    with pytest.raises(ValueError, match="already exists"):
        write_optimization(result, target)
    assert (target / "optimization.json").read_bytes() == original
    assert not list(tmp_path.glob(".optimization.tmp-*"))
