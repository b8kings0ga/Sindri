"""Export a STEP compound as an A1 mini plate-ready, multipart 3MF."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from build123d import import_step


PLATE_WIDTH = 180.0
PLATE_DEPTH = 180.0
EDGE_MARGIN = 5.0
TESSELLATION_TOLERANCE = 0.05
ANGULAR_TOLERANCE = 0.1
BED_TOLERANCE = 0.05
MIN_BED_CONTACT_AREA = 20.0
MAX_UNSUPPORTED_HORIZONTAL_AREA = 100.0


def number(value: float) -> str:
    return f"{value:.5f}".rstrip("0").rstrip(".")


def export_3mf(step_path: Path, output_path: Path, title: str) -> dict:
    shape = import_step(step_path)
    solids = list(shape.solids())
    if not solids:
        raise ValueError("STEP contains no printable solids")

    box = shape.bounding_box()
    width, depth, height = box.size.X, box.size.Y, box.size.Z
    usable_width = PLATE_WIDTH - EDGE_MARGIN * 2
    usable_depth = PLATE_DEPTH - EDGE_MARGIN * 2
    offset_x = (PLATE_WIDTH - width) / 2 - box.min.X
    offset_y = (PLATE_DEPTH - depth) / 2 - box.min.Y
    offset_z = -box.min.Z

    part_bed_state = []
    for index, solid in enumerate(solids, 1):
        part_box = solid.bounding_box()
        transformed_min_z = part_box.min.Z + offset_z
        bed_contact_area = 0.0
        unsupported_horizontal_area = 0.0
        for face in solid.faces():
            face_box = face.bounding_box()
            try:
                normal_z = face.normal_at().Z
            except Exception:
                continue
            is_horizontal = abs(face_box.max.Z - face_box.min.Z) <= BED_TOLERANCE
            if (
                is_horizontal
                and abs(face_box.min.Z - part_box.min.Z) <= BED_TOLERANCE
            ):
                bed_contact_area += face.area
            if (
                is_horizontal
                and normal_z < -0.95
                and face_box.min.Z > part_box.min.Z + BED_TOLERANCE
            ):
                unsupported_horizontal_area += face.area
        on_bed = abs(transformed_min_z) <= BED_TOLERANCE
        stable_contact = bed_contact_area >= MIN_BED_CONTACT_AREA
        support_free = unsupported_horizontal_area <= MAX_UNSUPPORTED_HORIZONTAL_AREA
        part_bed_state.append(
            {
                "part": index,
                "min_z_mm": round(transformed_min_z, 4),
                "on_bed": on_bed,
                "bed_contact_area_mm2": round(bed_contact_area, 3),
                "stable_contact": stable_contact,
                "unsupported_horizontal_area_mm2": round(
                    unsupported_horizontal_area, 3
                ),
                "support_free": support_free,
            }
        )

    within_plate = width <= PLATE_WIDTH and depth <= PLATE_DEPTH
    within_safe_area = width <= usable_width and depth <= usable_depth
    all_parts_on_bed = all(part["on_bed"] for part in part_bed_state)
    all_parts_stable = all(part["stable_contact"] for part in part_bed_state)
    support_free = all(part["support_free"] for part in part_bed_state)
    support_required = not support_free
    validation = {
        "target": "Bambu Lab A1 mini",
        "plate_mm": [PLATE_WIDTH, PLATE_DEPTH],
        "safe_area_mm": [usable_width, usable_depth],
        "layout_mm": [round(width, 3), round(depth, 3), round(height, 3)],
        "center_offset_mm": [round(offset_x, 3), round(offset_y, 3), round(offset_z, 3)],
        "part_count": len(solids),
        "parts_on_bed": sum(1 for part in part_bed_state if part["on_bed"]),
        "part_bed_state": part_bed_state,
        "within_plate": within_plate,
        "within_safe_area": within_safe_area,
        "all_parts_on_bed": all_parts_on_bed,
        "all_parts_stable": all_parts_stable,
        "support_free": support_free,
        "support_required": support_required,
        "support_strategy": (
            "normal(auto) / snug / build-plate-only"
            if support_required
            else "none"
        ),
        "valid": within_safe_area and all_parts_on_bed and all_parts_stable,
    }

    objects = []
    for object_id, solid in enumerate(solids, 1):
        vertices, triangles = solid.tessellate(
            TESSELLATION_TOLERANCE, ANGULAR_TOLERANCE
        )
        vertex_xml = "".join(
            f'<vertex x="{number(vertex.X)}" y="{number(vertex.Y)}" z="{number(vertex.Z)}"/>'
            for vertex in vertices
        )
        triangle_xml = "".join(
            f'<triangle v1="{triangle[0]}" v2="{triangle[1]}" v3="{triangle[2]}"/>'
            for triangle in triangles
        )
        objects.append(
            f'<object id="{object_id}" name="part-{object_id}" type="model">'
            f"<mesh><vertices>{vertex_xml}</vertices><triangles>{triangle_xml}</triangles></mesh>"
            "</object>"
        )

    transform = (
        f'1 0 0 0 1 0 0 0 1 {number(offset_x)} {number(offset_y)} {number(offset_z)}'
    )
    build_items = "".join(
        f'<item objectid="{object_id}" transform="{transform}"/>'
        for object_id in range(1, len(solids) + 1)
    )
    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" xml:lang="zh-CN" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<metadata name="Title">{escape(title)}</metadata>'
        '<metadata name="Application">Sindri 3D AgentCAD</metadata>'
        f"<resources>{''.join(objects)}</resources><build>{build_items}</build></model>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        '<Default Extension="json" ContentType="application/json"/>'
        "</Types>"
    )
    relationships = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        "</Relationships>"
    )
    print_profile = {
        "target": "Bambu Lab A1 mini",
        "plate_mm": [PLATE_WIDTH, PLATE_DEPTH],
        "nozzle_mm": 0.4,
        "material": "PLA",
        "layer_height_mm": 0.2,
        "parts": len(solids),
        "layout_mm": [round(width, 3), round(depth, 3), round(height, 3)],
        "center_offset_mm": [round(offset_x, 3), round(offset_y, 3), round(offset_z, 3)],
        "support_type": "normal(auto)",
        "support_style": "snug",
        "support_on_build_plate_only": True,
        "support_note": "Shallow support beneath the rear back plate is generated by Bambu Studio.",
        "validation": validation,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output_path, "w", ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", relationships)
        archive.writestr("3D/3dmodel.model", model_xml)
        archive.writestr(
            "Metadata/sindri-print-profile.json",
            json.dumps(print_profile, ensure_ascii=False, indent=2),
        )
    validation_path = output_path.with_name("print-validation.json")
    validation_path.write_text(
        json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return validation


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: export_print_3mf.py INPUT.step OUTPUT.3mf TITLE")
    profile = export_3mf(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
    print(json.dumps(profile, ensure_ascii=False))
