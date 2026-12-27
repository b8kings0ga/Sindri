from __future__ import annotations

import json
from pathlib import Path

import pytest
import trimesh
import yaml

from sindri_structure.frame import (
    FrameRequest,
    _catalog_from_assets,
    _fem_input,
    _member,
    _pack_bars,
    _pack_panels,
    _panel,
    _validate_wall_anchor_instance,
    _validate_site_context,
    _vertical_panel_spans,
    generate_frame,
    load_explicit_assembly,
)


ROOT = Path(__file__).parents[1]
CATALOG = ROOT / "catalog" / "euro-metric-frame-v1.yaml"


def request() -> dict:
    return {
        "schema_version": "1.0",
        "metadata": {"name": "Frame test", "intended_use": "Indoor equipment frame", "human_support": False},
        "envelope": {"width_mm": 1200, "depth_mm": 500, "height_mm": 2400},
        "layout": {"bay_count": 2, "shelf_heights_mm": [800, 1600], "back_panel": True, "shelf_panels": True, "side_panels": False, "doors": False},
        "installation": {"adjustable_feet": True, "ceiling_mount": True, "ceiling_type": "concrete-slab", "wall_anchors": True, "accessible_fastener_sides": ["front", "left", "right"]},
        "external_components": [{"id": "lift-motor", "kind": "motor", "quantity": 2, "envelope_mm": [80, 120, 80], "center_mm": [600, 1200, 250], "mass_kg": 3.2, "purchasing_ref": "external-motor-lock"}],
        "loads": [{"id": "service", "position_mm": [300, 1600, 250], "force_n": [0, -500, 0]}],
    }


def write_request(path: Path, value: dict | None = None) -> Path:
    path.write_text(yaml.safe_dump(value or request(), sort_keys=False), encoding="utf-8")
    return path


def test_frame_generation_exports_complete_package_and_external_component(tmp_path: Path) -> None:
    specification = write_request(tmp_path / "frame.yaml")
    supplier_ids = ["euro-3030-slot8", "birch-marine-plywood-18", "euro30-corner-bracket", "euro30-m8-tnut-bolt", "euro30-panel-fastener", "euro30-leveling-foot", "euro30-compression-jack", "euro30-wall-anchor", "external-motor-lock"]
    supplier_map = {"schema_version": "1.0", "verified": True, "items": {item_id: {"supplier": "test", "sku": item_id, "url": "https://example.invalid/item", "pack_quantity": 1} for item_id in supplier_ids}}
    supplier_path = tmp_path / "supplier.json"
    supplier_path.write_text(json.dumps(supplier_map), encoding="utf-8")
    result = generate_frame(specification, CATALOG, tmp_path / "out", supplier_path)
    expected = {
        "optimization.json", "plan.json", "screening.json", "bom.json", "procurement.json", "cut-list.csv",
        "extrusion-cut-list.csv", "extrusion-nesting.json", "panel-cut-list.csv", "panel-layout.json",
        "panel-layout.svg", "assembly.json", "preview.glb", "assembly.step", "panel-parts.step", "fem-input.yaml", "dimensions.json",
    }
    assert expected <= {path.name for path in (tmp_path / "out").iterdir()}
    assert result["status"] == "GENERATED_UNVERIFIED"
    plan = json.loads((tmp_path / "out" / "plan.json").read_text())
    motor = next(item for item in plan["components"] if item["id"] == "lift-motor")
    assert motor["role"] == "drive"
    assert motor["profile_series"] == "external"
    bom = json.loads((tmp_path / "out" / "bom.json").read_text())
    assert next(item for item in bom["items"] if item["item_id"] == "external-motor-lock")["kind"] == "external-component"
    scene = trimesh.load(tmp_path / "out" / "preview.glb", force="scene")
    assert any("back-panel" in name for name in scene.graph.nodes)
    assert any("lift-motor" in name for name in scene.graph.nodes)
    assert (tmp_path / "out" / "assembly.step").stat().st_size > 1000
    assert (tmp_path / "out" / "panel-parts.step").stat().st_size > 1000
    fem = yaml.safe_load((tmp_path / "out" / "fem-input.yaml").read_text())
    assert any(item["id"].startswith("shear-back-panel") for item in fem["members"])
    assert any(item["id"].endswith("-fem-2") for item in fem["members"])
    generate_frame(specification, CATALOG, tmp_path / "second", supplier_path)
    assert json.loads((tmp_path / "second" / "procurement.json").read_text())["status"] == "MAPPED"
    for name in ("optimization.json", "preview.glb", "assembly.step", "extrusion-nesting.json", "panel-layout.json"):
        assert (tmp_path / "out" / name).read_bytes() == (tmp_path / "second" / name).read_bytes()


def test_cut_nesting_is_deterministic_and_accounts_for_kerf() -> None:
    cuts = [("a", 2400), ("b", 2400), ("c", 1000)]
    first = _pack_bars(cuts, 6000, 3, 1)
    second = _pack_bars(cuts, 6000, 3, 1)
    assert first == second
    assert first["bar_count"] == 1
    assert first["bars"][0]["used_mm"] == 5809


def test_panel_layout_rotates_free_grain_but_rejects_oversized_fixed_panel() -> None:
    free = [{"id": "shelf", "cut_width_mm": 2000, "cut_length_mm": 1000, "grain_direction": "free"}]
    layout = _pack_panels(free, 1220, 2440, 3)
    assert layout["sheets"][0]["placements"][0]["rotated"] is True
    fixed = [{"id": "back", "cut_width_mm": 1300, "cut_length_mm": 2500, "grain_direction": "fixed"}]
    with pytest.raises(ValueError, match="exceeds"):
        _pack_panels(fixed, 1220, 2440, 3)


def test_tall_panels_split_at_declared_shelf_rails() -> None:
    spans = _vertical_panel_spans(2600, [520, 1040, 1560, 2080], 2440)
    assert spans == [(0.0, 520), (520, 1040), (1040, 1560), (1560, 2080), (2080, 2600)]


def test_suspended_ceiling_is_preserved_as_explicit_blocker(tmp_path: Path) -> None:
    value = request()
    value["installation"]["ceiling_type"] = "suspended"
    generate_frame(write_request(tmp_path / "frame.yaml", value), CATALOG, tmp_path / "out")
    screening = json.loads((tmp_path / "out" / "screening.json").read_text())
    assert screening["checks"]["ceiling_compression_valid"] is False
    assert any("concrete slab" in blocker for blocker in screening["blockers"])


def test_site_context_blocks_ordering_until_dimensions_and_obstacles_are_confirmed(tmp_path: Path) -> None:
    value = request(); value["site_file"] = "site.sindri.yaml"
    specification = write_request(tmp_path / "frame.yaml", value)
    site = {
        "schema_version": "1.0", "units": "mm", "coordinate_system": "right-handed-y-up",
        "capture_id": "capture", "status": "SCANNED_UNVERIFIED", "obstacles": [],
        "required_confirmations": [
            {"id": name, "value_mm": amount, "confirmed": False}
            for name, amount in {"wall_width": 1300, "maximum_depth": 600, "ceiling_height": 2500, "baseboard_height": 0, "fixed_obstacles": 0, "fixing_surface": 1}.items()
        ],
    }
    (tmp_path / "site.sindri.yaml").write_text(yaml.safe_dump(site), encoding="utf-8")
    unverified = _validate_site_context(specification, FrameRequest.model_validate(value))
    assert unverified["manufacturing_status"] == "UNVERIFIED_DO_NOT_ORDER"
    for item in site["required_confirmations"]: item["confirmed"] = True
    site["status"] = "MEASURED_CONFIRMED"
    site["obstacles"] = [{"id": "socket", "origin_mm": [100, 100, 100], "size_mm": [80, 80, 80], "confirmed": True}]
    (tmp_path / "site.sindri.yaml").write_text(yaml.safe_dump(site), encoding="utf-8")
    collision = _validate_site_context(specification, FrameRequest.model_validate(value))
    assert collision["checks"]["site_obstacles_clear"] is False
    assert "socket" in collision["collision_ids"]


def test_incompatible_profile_slot_and_fastener_are_rejected(tmp_path: Path) -> None:
    catalog = yaml.safe_load(CATALOG.read_text())
    catalog["profiles"][0]["slot_width_mm"] = 6
    catalog_path = tmp_path / "catalog.yaml"
    catalog_path.write_text(yaml.safe_dump(catalog, sort_keys=False), encoding="utf-8")
    with pytest.raises(ValueError, match="slot is incompatible"):
        generate_frame(write_request(tmp_path / "frame.yaml"), catalog_path, tmp_path / "out")


def test_human_support_and_missing_front_access_are_rejected(tmp_path: Path) -> None:
    human = request()
    human["metadata"]["human_support"] = True
    with pytest.raises(ValueError, match="human-support"):
        generate_frame(write_request(tmp_path / "human.yaml", human), CATALOG, tmp_path / "human-out")
    inaccessible = request()
    inaccessible["installation"]["accessible_fastener_sides"] = ["left", "right"]
    with pytest.raises(ValueError, match="front fastener access"):
        generate_frame(write_request(tmp_path / "inaccessible.yaml", inaccessible), CATALOG, tmp_path / "inaccessible-out")


def test_default_frame_system_locks_assets_and_instances_profile_geometry(tmp_path: Path) -> None:
    specification = write_request(tmp_path / "frame.yaml")
    result = generate_frame(specification, None, tmp_path / "out")
    assert result["status"] == "GENERATED_UNVERIFIED"
    lock = json.loads((tmp_path / "out" / "mechanical-asset-lock.json").read_text())
    assert lock["frame_system"] == "sindri-reference.euro30-frame-system@1.1.0"
    assert {item["role"] for item in lock["assets"]} >= {"profile", "corner_bracket", "t_nut", "bolt", "panel"}
    optimization = json.loads((tmp_path / "out" / "optimization.json").read_text())
    candidate = optimization["candidates"][0]
    assert candidate["geometry_validation"]["status"] == "PASS"
    assert candidate["geometry_validation"]["actual_bounds_mm"] == {
        "minimum": [0.0, 0.0, 0.0], "maximum": [1200.0, 2400.0, 500.0]
    }
    assert candidate["geometry_validation"]["overflow"] == []
    assert candidate["geometry_validation"]["overlaps"] == []
    extrusion = next(item for item in candidate["members"] if item["profile_series"] == "3030")
    assert extrusion["asset_ref"] == "sindri-reference.euro-3030-slot8@1.0.1"
    assert extrusion["geometry"]["primitive"] == "asset-profile"
    front_rail = next(item for item in candidate["members"] if item["id"] == "bottom-front-1")
    depth_rail = next(item for item in candidate["members"] if item["id"] == "bottom-depth-1")
    assert (front_rail["node_span_mm"], front_rail["cut_length_mm"], front_rail["end_insets_mm"]) == (585.0, 555.0, [15.0, 15.0])
    assert (depth_rail["node_span_mm"], depth_rail["cut_length_mm"], depth_rail["end_insets_mm"]) == (470.0, 440.0, [15.0, 15.0])
    dimensions = candidate["dimensions"]
    assert [item["value_mm"] for item in dimensions["overall"]] == [1200.0, 2400.0, 500.0]
    assert len(dimensions["joint_extensions"]) == len(candidate["joints"]) * 2
    assert candidate["joints"]
    assert all(item["asset_ref"] == "misumi.hblfsn6@1.0.0" for item in candidate["joints"])
    bom = json.loads((tmp_path / "out" / "bom.json").read_text())
    brackets = next(item for item in bom["items"] if item["item_id"] == "misumi.hblfsn6@1.0.0")
    bolts = next(item for item in bom["items"] if item["item_id"] == "misumi.cbm6-12@1.0.0")
    t_nuts = next(item for item in bom["items"] if item["item_id"] == "misumi.hntt6-6@1.0.0")
    assert brackets["quantity"] == len(candidate["joints"])
    assert bolts["quantity"] == t_nuts["quantity"] == len(candidate["joints"]) * 2
    scene = trimesh.load(tmp_path / "out" / "preview.glb", force="scene")
    # Each joint contributes one bracket, two bolts and two T-nuts.
    assert sum(str(name).startswith("joint") for name in scene.graph.nodes) == len(candidate["joints"]) * 5
    generate_frame(specification, None, tmp_path / "second")
    for name in ("optimization.json", "plan.json", "bom.json", "mechanical-asset-lock.json", "preview.glb", "assembly.step"):
        assert (tmp_path / "out" / name).read_bytes() == (tmp_path / "second" / name).read_bytes()


def test_incompatible_mechanical_asset_override_is_rejected(tmp_path: Path) -> None:
    value = request()
    value["material_system"] = {
        "asset_overrides": {"corner_bracket": "sindri-reference.birch-marine-plywood-18@1.0.0"}
    }
    with pytest.raises(ValueError, match="corner_bracket must reference a corner-bracket"):
        generate_frame(write_request(tmp_path / "frame.yaml", value), None, tmp_path / "out")


def test_agent_authored_demo_is_an_explicit_asset_assembly() -> None:
    specification = ROOT.parents[1] / "projects" / "aluminum-frame-cabinet" / "inputs" / "assembly.yaml"
    assembly = load_explicit_assembly(specification)
    assert assembly.kind == "explicit-asset-assembly"
    assert assembly.preset_ref == "sindri.furniture.euro30-birch-cost-first@1.0.0"
    assert assembly.installation.wall_plane == "depth-min"
    assert len(assembly.members) == 11
    assert len(assembly.panels) == 3
    assert len(assembly.joints) == 12
    assert len(assembly.hardware_instances) == 10
    assert {item.role for item in assembly.hardware_instances} == {
        "leveling-foot", "compression-jack", "wall-anchor"
    }
    assert [item.id for item in assembly.members if item.role == "upright"] == ["upright-left", "upright-right"]
    assert {item.start_mm[2] for item in assembly.members if item.role == "upright"} == {475.0}
    wall_anchors = [item for item in assembly.hardware_instances if item.role == "wall-anchor"]
    assert {item.asset_ref for item in wall_anchors} == {"sindri-reference.euro30-wall-anchor-standoff@1.5.0"}
    assert {item.id for item in wall_anchors} == {
        "wall-foot-shelf-1-left", "wall-foot-shelf-1-right",
        "wall-foot-shelf-2-left", "wall-foot-shelf-2-right",
        "wall-foot-shelf-3-left", "wall-foot-shelf-3-right",
    }
    assert {item.position_mm[0] for item in wall_anchors} == {327.0, 1473.0}
    assert {item.position_mm[1] for item in wall_anchors} == {700.0, 1300.0, 1900.0}
    assert {item.position_mm[2] for item in wall_anchors} == {4.0}
    assert {item.rotation_deg_xyz for item in wall_anchors} == {(180.0, 0.0, 0.0)}
    assert not any(item.role in {"diagonal-brace", "lower-arm", "front-vertical"} for item in assembly.members)
    assert not any(item.role == "cantilever-arm" for item in assembly.members)
    assert len([item for item in assembly.members if item.role == "shelf-support"]) == 6
    assert len([item for item in assembly.members if item.role == "shelf-rail"]) == 3
    assert all("depth-rail" in item.id for item in assembly.members if item.role == "shelf-support")
    assert all("center-cross-rail" in item.id for item in assembly.members if item.role == "shelf-rail")
    assert all(item.role == "shelf-panel" for item in assembly.panels)
    assert {item.extents_mm for item in assembly.panels} == {(1800.0, 18.0, 460.0)}
    assert {item.center_mm[0] for item in assembly.panels} == {900.0}
    assert {item.center_mm[2] for item in assembly.panels} == {230.0}
    assert not any(item.role == "back-panel" for item in assembly.panels)
    joint_keys = [(tuple(item.member_ids), tuple(item.position_mm)) for item in assembly.joints]
    assert max(joint_keys.count(key) for key in set(joint_keys)) == 1
    for key in set(joint_keys):
        paired = [item for item in assembly.joints if (tuple(item.member_ids), tuple(item.position_mm)) == key]
        if len(paired) == 2:
            assert paired[0].support_sign == -paired[1].support_sign
    assert sum(item.quantity for item in assembly.hardware if item.asset_ref == "misumi.hblfsn6@1.0.0") == len(assembly.joints)
    assert not any(item.asset_ref == "misumi.hbltba30-set1@1.0.0" for item in assembly.hardware)
    assert {item.accessible_side for item in assembly.joints} <= set(assembly.installation.accessible_fastener_sides)


def test_demo_wall_anchor_direction_is_validated_against_declared_wall_plane() -> None:
    specification = ROOT.parents[1] / "projects" / "aluminum-frame-cabinet" / "inputs" / "assembly.yaml"
    assembly = load_explicit_assembly(specification)
    request = assembly.frame_request()
    catalog, _, _ = _catalog_from_assets(request, None)
    anchor = next(item for item in assembly.hardware_instances if item.role == "wall-anchor")
    hardware = next(item for item in catalog.hardware if item.id == anchor.asset_ref)
    assert hardware.geometry["plate_style"] == "round-pad"
    assert hardware.geometry["standoff_length_mm"] == 2
    assert hardware.geometry["profile_side_ear_depth_mm"] == 24
    assert hardware.geometry["profile_width_mm"] == 30
    _validate_wall_anchor_instance(request, anchor, hardware)
    reversed_anchor = anchor.model_copy(update={"rotation_deg_xyz": (0.0, 0.0, 90.0)})
    with pytest.raises(ValueError, match="standoff points away"):
        _validate_wall_anchor_instance(request, reversed_anchor, hardware)


def test_demo_fem_uses_distributed_load_nodes_and_wall_restraints() -> None:
    specification = ROOT.parents[1] / "projects" / "aluminum-frame-cabinet" / "inputs" / "assembly.yaml"
    assembly = load_explicit_assembly(specification)
    request = assembly.frame_request()
    catalog, _, _ = _catalog_from_assets(request, None)
    profile = catalog.profiles[0]
    panel = catalog.panels[0]
    members = [
        _member(item.id, item.role, profile, item.start_mm, item.end_mm, item.start_inset_mm, item.end_inset_mm)
        for item in assembly.members
    ] + [
        _panel(item.id, item.role, panel, item.center_mm, item.extents_mm, item.grain_direction)
        for item in assembly.panels
    ]
    joints = [
        {"id": item.id, "position_mm": list(item.position_mm), "member_ids": list(item.member_ids)}
        for item in assembly.joints
    ]

    fem = _fem_input(request, catalog, profile, panel, members, joints)

    assert {item["id"] for item in fem["connections"]} >= {"catalogued-corner-x1", "continuous-extrusion"}
    assert "free-angle-bracket" not in {item["id"] for item in fem["connections"]}
    assert "catalogued-corner-x2" not in {item["id"] for item in fem["connections"]}
    assert any(item["connection_i"] == "continuous-extrusion" or item["connection_j"] == "continuous-extrusion" for item in fem["members"])
    wall_nodes = [item for item in fem["nodes"] if item.get("support", {}).get("dx") and not item.get("support", {}).get("rx") and item["y_mm"] in {700, 1300, 1900}]
    assert len(wall_nodes) == 6
    foot_nodes = [item for item in fem["nodes"] if item.get("support", {}).get("dy") and not item.get("support", {}).get("rx") and item["y_mm"] == 45]
    assert len(foot_nodes) == 2
    assert len(fem["load_cases"][0]["nodal_loads"]) == 18
