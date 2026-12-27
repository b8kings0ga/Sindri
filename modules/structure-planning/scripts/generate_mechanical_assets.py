from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import trimesh
import yaml
from build123d import Compound, export_step


MODULE_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = MODULE_ROOT.parents[1]
sys.path.insert(0, str(MODULE_ROOT / "src"))

from sindri_structure.mechanical_geometry import fixed_asset_shape, profile_shape, shape_to_mesh  # noqa: E402


ASSET_ROOT = REPOSITORY_ROOT / "assets" / "mechanical"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_yaml(path: Path, value: object) -> None:
    path.write_text(yaml.safe_dump(value, sort_keys=False, allow_unicode=True), encoding="utf-8")


def normalize_step(path: Path) -> None:
    normalized = re.sub(
        r"(FILE_NAME\('Open CASCADE Shape Model',)'[^']+'",
        r"\1'1970-01-01T00:00:00'",
        path.read_text(encoding="utf-8"),
        count=1,
    )
    path.write_text(normalized, encoding="utf-8")


PROFILE_GEOMETRY = {
    "schema_version": "1.0", "kind": "extrusion-profile", "units": "mm", "visual_fidelity": "representative",
    "parameters": {"width_mm": 30, "depth_mm": 30, "slot_opening_mm": 8, "slot_depth_mm": 6, "center_bore_diameter_mm": 6.8, "center_hub_diameter_mm": 10, "wall_thickness_mm": 1.5, "web_thickness_mm": 1, "corner_radius_mm": 1.5, "preview_length_mm": 300},
}
BRACKET_GEOMETRY = {
    "schema_version": "1.0", "kind": "corner-bracket", "units": "mm", "visual_fidelity": "representative",
    "parameters": {"leg_length_mm": 30, "width_mm": 28, "thickness_mm": 3, "hole_diameter_mm": 6.5, "hole_center_offset_mm": 15},
}


ASSETS: list[dict[str, Any]] = [
    {
        "id": "sindri-reference.euro-3030-slot8", "revision": "1.0.1", "model": "Euro 3030 Slot 8", "slug": "euro-3030-slot8", "category": "extrusion-profile",
        "description": "Supplier-neutral Euro metric 30 x 30 mm slot-8 extrusion profile.", "geometry": PROFILE_GEOMETRY,
        "engineering": {"material": "6063-T5 baseline", "elastic_modulus_mpa": 69000, "shear_modulus_mpa": 25800, "poisson_ratio": 0.33, "yield_strength_mpa": 110, "area_mm2": 224, "iy_mm4": 29472, "iz_mm4": 29472, "torsion_j_mm4": 58944, "mass_kg_per_m": 0.605, "cost_cny_per_m": 48, "stock_lengths_mm": [6000], "verified": False},
        "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "standard_family": "metric-tslot-euro", "requires": []},
        "search": {"series": "3030", "slot_width_mm": 8, "envelope_mm": [30, 30, 6000]},
    },
    {
        "id": "sindri-reference.euro30-corner-bracket", "model": "Euro 30 Corner Bracket", "slug": "euro30-corner-bracket", "category": "corner-bracket",
        "description": "Supplier-neutral external right-angle bracket for Euro 30-series slot-8 profiles.", "geometry": BRACKET_GEOMETRY,
        "engineering": {"unit_mass_kg": 0.065, "unit_cost_cny": 8, "force_capacity_n": 3000, "moment_capacity_nmm": 150000, "translational_stiffness_n_per_mm": 20000, "rotational_stiffness_nmm_per_rad": 500000, "fasteners_per_instance": 2, "verified": False},
        "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "thread": "M8", "requires": ["sindri-reference.slot8-m8-tnut@1.0.0", "sindri-reference.m8x16-bracket-bolt@1.0.0"]},
        "search": {"series": "3030", "slot_width_mm": 8, "thread": "M8", "envelope_mm": [30, 28, 30]},
    },
    {
        "id": "sindri-reference.slot8-m8-tnut", "model": "Slot 8 M8 T Nut", "slug": "slot8-m8-tnut", "category": "t-nut",
        "description": "Representative M8 sliding T-nut for an 8 mm profile slot.",
        "geometry": {"schema_version": "1.0", "kind": "t-nut", "units": "mm", "visual_fidelity": "representative", "parameters": {"envelope_mm": [16, 8, 5], "thread": "M8"}},
        "engineering": {"unit_mass_kg": 0.012, "unit_cost_cny": 0.8, "verified": False},
        "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "thread": "M8", "requires": []}, "search": {"series": "3030", "slot_width_mm": 8, "thread": "M8", "envelope_mm": [16, 8, 5]},
    },
    {
        "id": "sindri-reference.m8x16-bracket-bolt", "model": "M8 x 16 Bracket Bolt", "slug": "m8x16-bracket-bolt", "category": "bolt",
        "description": "Representative M8 x 16 socket-head bolt for external profile brackets.",
        "geometry": {"schema_version": "1.0", "kind": "bolt", "units": "mm", "visual_fidelity": "representative", "parameters": {"diameter_mm": 8, "length_mm": 16, "head_diameter_mm": 13, "head_height_mm": 8, "thread": "M8"}},
        "engineering": {"unit_mass_kg": 0.016, "unit_cost_cny": 0.7, "verified": False},
        "compatibility": {"thread": "M8", "requires": []}, "search": {"thread": "M8", "envelope_mm": [13, 13, 24]},
    },
    {
        "id": "sindri-reference.euro30-panel-bracket", "model": "Euro 30 Panel Bracket", "slug": "euro30-panel-bracket", "category": "panel-bracket",
        "description": "Representative slot-8 bracket for attaching rectangular sheet panels.",
        "geometry": {"schema_version": "1.0", "kind": "panel-bracket", "units": "mm", "visual_fidelity": "representative", "parameters": {"leg_length_mm": 20, "width_mm": 18, "thickness_mm": 2, "hole_diameter_mm": 5}},
        "engineering": {"unit_mass_kg": 0.035, "unit_cost_cny": 4, "verified": False},
        "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "requires": []}, "search": {"series": "3030", "slot_width_mm": 8, "envelope_mm": [20, 18, 20]},
    },
    {
        "id": "sindri-reference.euro30-m8-leveling-foot", "model": "Euro 30 M8 Leveling Foot", "slug": "euro30-m8-leveling-foot", "category": "leveling-foot",
        "description": "Representative M8 adjustable leveling foot with load spreader.",
        "geometry": {"schema_version": "1.0", "kind": "leveling-foot", "units": "mm", "visual_fidelity": "representative", "parameters": {"stem_diameter_mm": 8, "adjustment_length_mm": 45, "pad_diameter_mm": 38, "pad_thickness_mm": 6}},
        "engineering": {"unit_mass_kg": 0.08, "unit_cost_cny": 12, "verified": False},
        "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "thread": "M8", "requires": []}, "search": {"series": "3030", "slot_width_mm": 8, "thread": "M8", "envelope_mm": [38, 38, 51]},
    },
    {
        "id": "sindri-reference.m12-compression-jack", "model": "M12 Compression Jack", "slug": "m12-compression-jack", "category": "compression-jack",
        "description": "Representative M12 ceiling compression jack with a 100 mm spreader pad.",
        "geometry": {"schema_version": "1.0", "kind": "compression-jack", "units": "mm", "visual_fidelity": "representative", "parameters": {"stem_diameter_mm": 12, "adjustment_length_mm": 80, "pad_diameter_mm": 100, "pad_thickness_mm": 8}},
        "engineering": {"unit_mass_kg": 0.22, "unit_cost_cny": 35, "verified": False},
        "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "thread": "M12", "requires": []}, "search": {"series": "3030", "slot_width_mm": 8, "thread": "M12", "envelope_mm": [100, 100, 88]},
    },
    {
        "id": "sindri-reference.euro30-wall-anchor-plate", "model": "Euro 30 Wall Anchor Plate", "slug": "euro30-wall-anchor-plate", "category": "wall-anchor-plate",
        "description": "Representative anti-tip wall connection plate; substrate anchor remains project-specific.",
        "geometry": {"schema_version": "1.0", "kind": "wall-anchor-plate", "units": "mm", "visual_fidelity": "representative", "parameters": {"envelope_mm": [80, 30, 3], "hole_diameter_mm": 8}},
        "engineering": {"unit_mass_kg": 0.12, "unit_cost_cny": 18, "verified": False},
        "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "requires": []}, "search": {"series": "3030", "slot_width_mm": 8, "envelope_mm": [80, 30, 3]},
    },
    {
        "id": "sindri-reference.euro30-dual-splice-plate", "model": "Euro 30 Dual Splice Plate", "slug": "euro30-dual-splice-plate", "category": "splice-plate",
        "description": "Representative metal splice plate for transported 30-series extrusion segments.",
        "geometry": {"schema_version": "1.0", "kind": "splice-plate", "units": "mm", "visual_fidelity": "representative", "parameters": {"envelope_mm": [120, 28, 4], "hole_diameter_mm": 8}},
        "engineering": {"unit_mass_kg": 0.1, "unit_cost_cny": 15, "verified": False},
        "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "requires": []}, "search": {"series": "3030", "slot_width_mm": 8, "envelope_mm": [120, 28, 4]},
    },
    {
        "id": "sindri-reference.birch-marine-plywood-18", "model": "Birch Marine Plywood 18 mm", "slug": "birch-marine-plywood-18", "category": "panel-stock",
        "description": "Supplier-neutral 18 mm birch marine plywood sheet, 1220 x 2440 mm.",
        "geometry": {"schema_version": "1.0", "kind": "panel-stock", "units": "mm", "visual_fidelity": "representative", "parameters": {"thickness_mm": 18, "sheet_sizes_mm": [[1220, 2440]], "preview_envelope_mm": [300, 180, 18]}},
        "engineering": {"density_kg_per_m3": 700, "elastic_modulus_mpa": 8000, "shear_modulus_mpa": 700, "poisson_ratio": 0.3, "allowable_strength_mpa": 20, "cost_cny_per_sheet": 520, "structural_shear": True, "verified": False},
        "compatibility": {"requires": []}, "search": {"envelope_mm": [1220, 2440, 18]},
    },
]


FRAME_MEMBERS = {
    "profile": "sindri-reference.euro-3030-slot8@1.0.1",
    "corner_bracket": "sindri-reference.euro30-corner-bracket@1.0.0",
    "t_nut": "sindri-reference.slot8-m8-tnut@1.0.0",
    "bolt": "sindri-reference.m8x16-bracket-bolt@1.0.0",
    "panel_fastener": "sindri-reference.euro30-panel-bracket@1.0.0",
    "leveling_foot": "sindri-reference.euro30-m8-leveling-foot@1.0.0",
    "compression_jack": "sindri-reference.m12-compression-jack@1.0.0",
    "wall_anchor": "sindri-reference.euro30-wall-anchor-plate@1.0.0",
    "splice_plate": "sindri-reference.euro30-dual-splice-plate@1.0.0",
}


ASSETS.append({
    "id": "sindri-reference.euro30-frame-system", "revision": "1.0.1", "model": "Euro 30 Frame System", "slug": "euro30-frame-system", "category": "frame-system",
    "description": "Immutable supplier-neutral default frame system locking Euro 3030 slot-8 members and compatible hardware.",
    "geometry": {"schema_version": "1.0", "kind": "frame-system", "units": "mm", "visual_fidelity": "representative", "parameters": {"profile_preview": PROFILE_GEOMETRY["parameters"], "bracket_preview": BRACKET_GEOMETRY["parameters"]}},
    "engineering": {"verified": False, "design_scope": "non-human-support rectilinear frames"},
    "compatibility": {"profile_series": "3030", "slot_width_mm": 8, "members": FRAME_MEMBERS, "requires": list(FRAME_MEMBERS.values())},
    "search": {"series": "3030", "slot_width_mm": 8},
})


def main() -> None:
    for definition in ASSETS:
        revision = definition.get("revision", "1.0.0")
        directory = ASSET_ROOT / "sindri-reference" / definition["slug"] / revision
        if directory.exists():
            continue
        directory.mkdir(parents=True)
        geometry = definition["geometry"]
        engineering = {"schema_version": "1.0", **definition["engineering"], "source": "Sindri supplier-neutral engineering baseline; verify against purchased supplier evidence."}
        compatibility = {"schema_version": "1.0", **definition["compatibility"]}
        sources = {"schema_version": "1.0", "sources": [{"type": "generated-reference", "retrieved_at": None, "redistribution": "repository", "verified": False}], "limitations": ["Representative geometry is not supplier manufacturing CAD."]}
        write_yaml(directory / "geometry.yaml", geometry)
        write_yaml(directory / "engineering.yaml", engineering)
        write_yaml(directory / "compatibility.yaml", compatibility)
        write_yaml(directory / "sources.yaml", sources)
        kind, parameters = geometry["kind"], geometry["parameters"]
        shape = profile_shape(parameters, parameters["preview_length_mm"]) if kind == "extrusion-profile" else fixed_asset_shape(kind, parameters)
        export_step(Compound(children=[shape]), directory / "model.step")
        normalize_step(directory / "model.step")
        scene = trimesh.Scene()
        scene.add_geometry(shape_to_mesh(shape, [112, 119, 121, 255]), node_name=f"asset:{definition['id']}", geom_name=f"asset:{definition['id']}")
        (directory / "preview.glb").write_bytes(trimesh.exchange.gltf.export_glb(scene))
        tracked = [directory / name for name in ("geometry.yaml", "engineering.yaml", "compatibility.yaml", "sources.yaml", "preview.glb", "model.step")]
        asset = {
            "schema_version": "1.0", "domain": "mechanical", "asset_id": definition["id"], "revision": revision,
            "manufacturer": "Sindri Reference", "manufacturer_slug": "sindri-reference", "model": definition["model"], "model_slug": definition["slug"],
            "category": definition["category"], "status": "GENERATED_UNVERIFIED", "description": definition["description"],
            "geometry": "geometry.yaml", "engineering": "engineering.yaml", "compatibility": "compatibility.yaml", "preview": "preview.glb", "model_file": "model.step", "sources": "sources.yaml",
            "search": definition["search"], "files": [{"path": path.name, "bytes": path.stat().st_size, "sha256": digest(path)} for path in tracked],
        }
        (directory / "asset.json").write_text(json.dumps(asset, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sys.path.insert(0, str(REPOSITORY_ROOT / "modules" / "component-assets"))
    import mechanical_asset_tool

    mechanical_asset_tool.rebuild_catalog()


if __name__ == "__main__":
    main()
