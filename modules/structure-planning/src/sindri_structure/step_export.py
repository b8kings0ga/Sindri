from __future__ import annotations

import json
import sys
from pathlib import Path

from build123d import Align, Box, Compound
from cadpy.step_export import export_build123d_step_scene

from .mechanical_geometry import joint_hardware_shapes, placed_asset_shape, profile_shape, profile_shape_between


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m sindri_structure.step_export OUTPUT.step")
    document = json.load(sys.stdin)
    members = document["members"]
    solids = []
    for member in members:
        geometry = member["geometry"]
        if geometry["primitive"] == "asset-profile":
            solids.append(
                profile_shape(geometry["parameters"], member["length_mm"], geometry["axis"], tuple(geometry["center_mm"]))
                if geometry.get("axis_aligned", True)
                else profile_shape_between(geometry["parameters"], tuple(geometry["cut_start_mm"]), tuple(geometry["cut_end_mm"]))
            )
        else:
            solids.append(Box(*geometry["extents_mm"], align=(Align.CENTER, Align.CENTER, Align.CENTER)).translate(tuple(geometry["center_mm"])))
    for joint in document["joints"]:
        shapes = joint_hardware_shapes(joint, document["corner_parameters"], document["bolt_parameters"], document["t_nut_parameters"])
        solids.extend(shape for group in shapes.values() for shape in group)
    for item in document.get("hardware_instances", []):
        geometry = item["geometry"]
        solids.append(placed_asset_shape(geometry["kind"], geometry["parameters"], geometry["position_mm"], geometry["rotation_deg_xyz"]))
    target = Path(sys.argv[1])
    # Structure owns its semantic member/joint tree in plan.json and the Viewer
    # overlay. Export the exact B-Rep set as one STEP compound: turning hundreds
    # of nested hardware/profile shapes into an XCAF component tree triggers an
    # upstream OCP 7.8.1 null dereference on large frames.
    assembly = Compound(solids, label="structure-assembly")
    export_build123d_step_scene(
        assembly,
        target,
        text_to_cad_entry_kind="assembly",
        source_path="sindri_structure.step_export",
    )


if __name__ == "__main__":
    main()
