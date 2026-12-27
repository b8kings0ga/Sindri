from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import trimesh
import yaml
from build123d import Compound, export_step


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPOSITORY_ROOT / "modules" / "structure-planning" / "src"))

from sindri_structure.mechanical_geometry import fixed_asset_shape, shape_to_mesh  # noqa: E402


BRACKET_PAGE = "https://us.misumi-ec.com/vona2/detail/110300442340/?HissuCode=HBLFSN6"
BRACKET_DRAWING = "https://us.misumi-ec.com/pdf/fa/2019/2019_US_2734.pdf"
BOLT_PAGE = "https://uk.misumi-ec.com/vona2/detail/110302261370/?HissuCode=CBM6-12"
NUT_DRAWING = "https://us.misumi-ec.com/pdf/fa/2019/2019_US_2756.pdf"


BRACKET_GEOMETRY = {
    "schema_version": "1.0",
    "kind": "corner-bracket",
    "units": "mm",
    "visual_fidelity": "official-drawing-derived",
    "parameters": {
        "leg_length_mm": 28,
        "width_mm": 20,
        "thickness_mm": 4.5,
        "hole_diameter_mm": 6.3,
        "hole_center_offset_mm": 12,
        "tab_height_mm": 0.7,
        "tab_width_mm": 8,
    },
}

BOLT_GEOMETRY = {
    "schema_version": "1.0",
    "kind": "bolt",
    "units": "mm",
    "visual_fidelity": "official-drawing-derived",
    "parameters": {
        "diameter_mm": 6,
        "pitch_mm": 1,
        "length_mm": 12,
        "head_diameter_mm": 10,
        "head_height_mm": 6,
        "socket_width_mm": 5,
        "socket_depth_mm": 3,
        "thread": "M6x1",
    },
}

TNUT_GEOMETRY = {
    "schema_version": "1.0",
    "kind": "t-nut",
    "units": "mm",
    "visual_fidelity": "official-drawing-derived",
    "parameters": {
        "length_mm": 16.5,
        "width_mm": 14,
        "height_mm": 5.5,
        "neck_width_mm": 7.8,
        "neck_height_mm": 2,
        "thread_diameter_mm": 6,
        "thread": "M6x1",
        "envelope_mm": [16.5, 14, 5.5],
    },
}


def write_yaml(path: Path, value: dict[str, Any]) -> None:
    path.write_text(yaml.safe_dump(value, sort_keys=False, allow_unicode=True), encoding="utf-8")


def render_package(directory: Path, definition: dict[str, Any]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    write_yaml(directory / "geometry.yaml", definition["geometry"])
    write_yaml(directory / "engineering.yaml", definition["engineering"])
    write_yaml(directory / "compatibility.yaml", definition["compatibility"])
    write_yaml(directory / "sources.yaml", definition["sources"])
    shape = fixed_asset_shape(definition["geometry"]["kind"], definition["geometry"]["parameters"])
    export_step(Compound(children=[shape]), directory / "model.step")
    scene = trimesh.Scene()
    scene.add_geometry(shape_to_mesh(shape, definition["color"]), node_name=f"asset:{definition['asset_id']}", geom_name=f"asset:{definition['asset_id']}")
    (directory / "preview.glb").write_bytes(trimesh.exchange.gltf.export_glb(scene))
    spec = {
        "asset_id": definition["asset_id"],
        "revision": definition["revision"],
        "manufacturer": definition["manufacturer"],
        "manufacturer_slug": definition["manufacturer_slug"],
        "model": definition["model"],
        "model_slug": definition["model_slug"],
        "category": definition["category"],
        "status": definition["status"],
        "description": definition["description"],
        "search": definition["search"],
        "files": {
            "geometry": "geometry.yaml",
            "engineering": "engineering.yaml",
            "compatibility": "compatibility.yaml",
            "preview": "preview.glb",
            "model_file": "model.step",
            "sources": "sources.yaml",
        },
    }
    spec_path = directory / "source-spec.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return spec_path


def definitions() -> list[dict[str, Any]]:
    limitations = [
        "Geometry is reconstructed from the official dimensional drawing; casting fillets and screw threads are simplified.",
        "This package is not a redistributed MISUMI manufacturing CAD file.",
    ]
    parts = [
        {
            "asset_id": "misumi.hblfsn6", "revision": "1.0.0", "manufacturer": "MISUMI", "manufacturer_slug": "misumi",
            "model": "HBLFSN6", "model_slug": "hblfsn6", "category": "corner-bracket", "status": "SOURCE_VERIFIED",
            "description": "MISUMI HBLFSN6 reversing tabbed right-angle bracket for HFS6 30-series 8 mm slots.",
            "geometry": BRACKET_GEOMETRY, "color": [150, 153, 156, 255],
            "engineering": {"schema_version": "1.0", "material": "ADC12 aluminum casting alloy", "unit_mass_kg": 0.015, "unit_cost_cny": 18, "allowable_load_n": 1176, "force_capacity_n": 1176, "verified": True, "source": BRACKET_DRAWING},
            "compatibility": {"schema_version": "1.0", "profile_series": "3030", "slot_width_mm": 8, "thread": "M6", "compatible_system": "MISUMI HFS6", "requires": ["misumi.cbm6-12@1.0.0", "misumi.hntt6-6@1.0.0"]},
            "search": {"series": "3030", "slot_width_mm": 8, "thread": "M6", "envelope_mm": [28, 20, 28]},
            "sources": {"schema_version": "1.0", "sources": [{"type": "manufacturer-product-page", "url": BRACKET_PAGE, "verified": True}, {"type": "manufacturer-dimensional-drawing", "url": BRACKET_DRAWING, "verified": True}], "limitations": limitations},
        },
        {
            "asset_id": "misumi.cbm6-12", "revision": "1.0.0", "manufacturer": "MISUMI", "manufacturer_slug": "misumi",
            "model": "CBM6-12", "model_slug": "cbm6-12", "category": "bolt", "status": "SOURCE_VERIFIED",
            "description": "MISUMI CBM6-12 M6 x 12 hexagon socket head cap screw specified for HBLFSN6.",
            "geometry": BOLT_GEOMETRY, "color": [62, 66, 70, 255],
            "engineering": {"schema_version": "1.0", "material": "4137 alloy steel", "surface_treatment": "bright chromate", "unit_mass_kg": 0.009, "unit_cost_cny": 1.2, "verified": True, "source": BOLT_PAGE},
            "compatibility": {"schema_version": "1.0", "thread": "M6", "requires": []},
            "search": {"thread": "M6", "envelope_mm": [10, 10, 18]},
            "sources": {"schema_version": "1.0", "sources": [{"type": "manufacturer-product-page", "url": BOLT_PAGE, "verified": True}, {"type": "manufacturer-application-table", "url": BRACKET_DRAWING, "verified": True}], "limitations": limitations},
        },
        {
            "asset_id": "misumi.hntt6-6", "revision": "1.0.0", "manufacturer": "MISUMI", "manufacturer_slug": "misumi",
            "model": "HNTT6-6", "model_slug": "hntt6-6", "category": "t-nut", "status": "SOURCE_VERIFIED",
            "description": "MISUMI HNTT6-6 pre-assembly insertion M6 T-slot nut for HFS6 8 mm slots.",
            "geometry": TNUT_GEOMETRY, "color": [76, 80, 84, 255],
            "engineering": {"schema_version": "1.0", "material": "1010 carbon steel", "surface_treatment": "trivalent chromate", "unit_mass_kg": 0.012, "unit_cost_cny": 1.5, "reference_tightening_torque_nm": 11.7, "verified": True, "source": NUT_DRAWING},
            "compatibility": {"schema_version": "1.0", "profile_series": "3030", "slot_width_mm": 8, "thread": "M6", "compatible_system": "MISUMI HFS6", "requires": []},
            "search": {"series": "3030", "slot_width_mm": 8, "thread": "M6", "envelope_mm": [16.5, 14, 5.5]},
            "sources": {"schema_version": "1.0", "sources": [{"type": "manufacturer-dimensional-drawing", "url": NUT_DRAWING, "verified": True}, {"type": "manufacturer-application-table", "url": BRACKET_DRAWING, "verified": True}], "limitations": limitations},
        },
    ]
    frame_members = {
        "profile": "sindri-reference.euro-3030-slot8@1.0.1",
        "corner_bracket": "misumi.hblfsn6@1.0.0",
        "t_nut": "misumi.hntt6-6@1.0.0",
        "bolt": "misumi.cbm6-12@1.0.0",
        "panel_fastener": "sindri-reference.euro30-panel-bracket@1.0.0",
        "leveling_foot": "sindri-reference.euro30-m8-leveling-foot@1.0.0",
        "compression_jack": "sindri-reference.m12-compression-jack@1.0.0",
        "wall_anchor": "sindri-reference.euro30-wall-anchor-plate@1.0.0",
        "splice_plate": "sindri-reference.euro30-dual-splice-plate@1.0.0",
    }
    profile_preview = {
        "width_mm": 30, "depth_mm": 30, "slot_opening_mm": 8, "slot_depth_mm": 6,
        "center_bore_diameter_mm": 6.8, "center_hub_diameter_mm": 10,
        "wall_thickness_mm": 1.5, "web_thickness_mm": 1, "corner_radius_mm": 1.5,
    }
    parts.append({
        "asset_id": "sindri-reference.euro30-frame-system", "revision": "1.1.0", "manufacturer": "Sindri Reference", "manufacturer_slug": "sindri-reference",
        "model": "Euro 30 Frame System", "model_slug": "euro30-frame-system", "category": "frame-system", "status": "GENERATED_UNVERIFIED",
        "description": "Supplier-neutral Euro 3030 slot-8 frame system mapped to source-backed MISUMI HBLFSN6 M6 joint hardware.",
        "geometry": {"schema_version": "1.0", "kind": "frame-system", "units": "mm", "visual_fidelity": "mixed-source-reference", "parameters": {"profile_preview": profile_preview, "bracket_preview": BRACKET_GEOMETRY["parameters"]}},
        "color": [145, 149, 152, 255],
        "engineering": {"schema_version": "1.0", "verified": False, "design_scope": "non-human-support rectilinear frames", "source": "Sindri integration of locked mechanical Asset revisions"},
        "compatibility": {"schema_version": "1.0", "profile_series": "3030", "slot_width_mm": 8, "joint_thread": "M6", "members": frame_members, "requires": list(frame_members.values())},
        "search": {"series": "3030", "slot_width_mm": 8, "thread": "M6"},
        "sources": {"schema_version": "1.0", "sources": [{"type": "manufacturer-product-page", "url": BRACKET_PAGE, "verified": True}, {"type": "manufacturer-dimensional-drawing", "url": BRACKET_DRAWING, "verified": True}], "limitations": ["The profile remains the supplier-neutral Euro 3030 reference Asset; verify purchased profile fit against MISUMI HFS6 slot geometry.", *limitations]},
    })
    return parts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    specs = [render_package(args.out / definition["model_slug"], definition) for definition in definitions()]
    print(json.dumps({"source_specs": [str(path) for path in specs]}, indent=2))


if __name__ == "__main__":
    main()
