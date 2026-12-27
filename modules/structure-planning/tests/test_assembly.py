from __future__ import annotations

import json
from pathlib import Path

import pytest
import trimesh
import yaml

from sindri_structure.assembly import write_assembly_optimization


def specification() -> dict:
    return {
        "schema_version": "1.0",
        "metadata": {"name": "Generic equipment assembly", "intended_use": "indoor equipment", "human_support": False},
        "verified": False,
        "fem_input": "fem.yaml",
        "variables": {"width": 600, "height": 400},
        "constraints": {"max_cost_cny": 1000, "max_mass_kg": 20, "max_part_count": 20},
        "objective_order": ["estimated_cost_cny", "part_count", "estimated_mass_kg"],
        "candidates": [
            {"key": "standard", "profile_id": "2020", "profile_series": "20", "estimated_cost_cny": 500, "estimated_mass_kg": 8, "part_count": 8, "variables": {"profile": "2020", "size": 20}, "screening": {"estimated_deflection_mm": 1.2, "failures": []}},
            {"key": "strong", "profile_id": "3030", "profile_series": "30", "estimated_cost_cny": 650, "estimated_mass_kg": 10, "part_count": 8, "variables": {"profile": "3030", "size": 30}, "screening": {"estimated_deflection_mm": 0.8, "failures": []}},
            {"key": "light", "profile_id": "1515", "profile_series": "15", "estimated_cost_cny": 300, "estimated_mass_kg": 5, "part_count": 8, "variables": {"profile": "1515", "size": 15}, "screening": {"estimated_deflection_mm": 8, "failures": ["deflection"]}},
        ],
        "components": [
            {"id": "rail-{side}", "role": "top-rail", "profile_id": "{profile}", "repeat": [{"side": "left", "sign": -1}, {"side": "right", "sign": 1}], "primitive": "box", "extents": ["size", "size", "width"], "center": ["sign * width / 2", "height", 0], "length": "width", "color": "primary"},
            {"id": "shaft", "role": "drive", "profile_id": "shaft-12", "primitive": "cylinder", "radius": 6, "height": "height", "axis": "y", "center": [0, "height / 2", 0], "length": "height", "color": "drive"},
        ],
        "markers": [{"kind": "support", "id": "floor", "center": [0, 0, 0], "radius": 20, "height": 5}],
        "electronics_requirements": [{"id": "controller", "quantity": 1}],
        "printed_requirements": [{"id": "guard", "quantity": 1, "load_class": "non-structural"}],
        "assembly_steps": [
            {"id": "frame", "title": "Build frame", "depends_on": [], "member_ids": ["rail-left", "rail-right"]},
            {"id": "drive", "title": "Install drive", "depends_on": ["frame"], "member_ids": ["shaft"]},
        ],
        "engineering_notes": ["Generic test assembly"],
    }


def write_input(root: Path, value: dict | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    fem = {"schema_version": "1.0", "metadata": {"name": "test", "human_support": False}}
    (root / "fem.yaml").write_text(yaml.safe_dump(fem), encoding="utf-8")
    target = root / "assembly.yaml"
    target.write_text(yaml.safe_dump(value or specification(), sort_keys=False), encoding="utf-8")
    return target


def test_generic_assembly_ranks_feasible_candidates_and_rejects_failures(tmp_path):
    source = write_input(tmp_path / "input")
    result = write_assembly_optimization(tmp_path / "out", source)
    optimization = json.loads((tmp_path / "out" / "optimization.json").read_text())
    assert [candidate["key"] for candidate in optimization["candidates"]] == ["standard", "strong"]
    assert optimization["recommended_candidate_id"] == result["candidate_id"]
    assert optimization["rejected_reasons"] == {"light": ["deflection"]}
    assert optimization["objective_order"] == ["estimated_cost_cny", "part_count", "estimated_mass_kg"]


def test_generic_assembly_is_deterministic_and_exports_pickable_previews(tmp_path):
    source = write_input(tmp_path / "input")
    first = write_assembly_optimization(tmp_path / "first", source)
    second = write_assembly_optimization(tmp_path / "second", source)
    assert first["candidate_id"] == second["candidate_id"]
    assert (tmp_path / "first" / "preview.glb").read_bytes() == (tmp_path / "first" / "candidates" / "standard" / "preview.glb").read_bytes()
    scene = trimesh.load(tmp_path / "first" / "candidates" / "standard" / "preview.glb", force="scene")
    assert any("rail-left" in name for name in scene.graph.nodes)
    assert any("shaft" in name for name in scene.graph.nodes)
    assert any(name.startswith("support:") for name in scene.graph.nodes)


def test_generic_assembly_exports_complete_selected_package(tmp_path):
    source = write_input(tmp_path / "input")
    write_assembly_optimization(tmp_path / "out", source)
    for name in ("plan.json", "bom.json", "cut-list.csv", "assembly.json", "screening.json", "printed-requirements.json", "fem-input.yaml"):
        assert (tmp_path / "out" / name).is_file()
    plan = json.loads((tmp_path / "out" / "plan.json").read_text())
    assert len(plan["components"]) == 3
    assert plan["electronics_requirements"] == [{"id": "controller", "quantity": 1}]
    assert plan["printed_part_requirements"][0]["load_class"] == "non-structural"


def test_generic_assembly_refuses_human_support_and_unsafe_expressions(tmp_path):
    human = specification()
    human["metadata"]["human_support"] = True
    source = write_input(tmp_path / "human", human)
    with pytest.raises(ValueError, match="human-support"):
        write_assembly_optimization(tmp_path / "human-out", source)

    unsafe = specification()
    unsafe["components"][0]["extents"][0] = "__import__('os')"
    source = write_input(tmp_path / "unsafe", unsafe)
    with pytest.raises(ValueError, match="unsafe numeric expression"):
        write_assembly_optimization(tmp_path / "unsafe-out", source)


def test_generic_assembly_validates_step_graph_and_component_references(tmp_path):
    cyclic = specification()
    cyclic["assembly_steps"][0]["depends_on"] = ["drive"]
    source = write_input(tmp_path / "cyclic", cyclic)
    with pytest.raises(ValueError, match="cycle"):
        write_assembly_optimization(tmp_path / "cyclic-out", source)

    unknown = specification()
    unknown["assembly_steps"][0]["member_ids"] = ["missing"]
    source = write_input(tmp_path / "unknown", unknown)
    with pytest.raises(ValueError, match="unknown component"):
        write_assembly_optimization(tmp_path / "unknown-out", source)


def test_generic_assembly_replaces_previous_output_atomically(tmp_path):
    source = write_input(tmp_path / "input")
    target = tmp_path / "out"
    target.mkdir()
    (target / "stale.txt").write_text("stale")
    write_assembly_optimization(target, source)
    assert not (target / "stale.txt").exists()
    assert (target / "optimization.json").is_file()
