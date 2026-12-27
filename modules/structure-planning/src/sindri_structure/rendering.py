from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import trimesh


COLORS = {
    "top-rail": [181, 194, 176, 255],
    "cross-rail": [155, 225, 93, 255],
    "base-rail": [116, 128, 111, 255],
    "leg": [211, 218, 207, 255],
    "brace": [226, 189, 112, 255],
    "joint": [90, 101, 86, 255],
    "support": [112, 168, 220, 255],
    "load": [237, 123, 103, 255],
    "keepout": [237, 123, 103, 60],
    "printed": [226, 189, 112, 255],
}


def _member_mesh(member: dict[str, Any], profile_width: float) -> trimesh.Trimesh:
    start = np.array(member["start"], dtype=float)
    end = np.array(member["end"], dtype=float)
    vector = end - start
    length = float(np.linalg.norm(vector))
    mesh = trimesh.creation.box(extents=[profile_width, profile_width, length])
    direction = vector / length
    source = np.array([0.0, 0.0, 1.0])
    cross = np.cross(source, direction)
    sine = float(np.linalg.norm(cross))
    cosine = float(np.dot(source, direction))
    transform = np.eye(4)
    if sine > 1e-12:
        axis = cross / sine
        skew = np.array([
            [0.0, -axis[2], axis[1]],
            [axis[2], 0.0, -axis[0]],
            [-axis[1], axis[0], 0.0],
        ])
        transform[:3, :3] = np.eye(3) + skew * sine + (skew @ skew) * (1.0 - cosine)
    elif cosine < 0:
        transform[:3, :3] = np.diag([1.0, -1.0, -1.0])
    transform[:3, 3] = (start + end) / 2
    mesh.apply_transform(transform)
    mesh.visual.vertex_colors = np.tile(COLORS[member["role"]], (len(mesh.vertices), 1))
    return mesh


def write_glb(candidate: dict[str, Any], catalog: dict[str, Any], request: dict[str, Any], path: Path) -> None:
    profile = next(item for item in catalog["profiles"] if item["id"] == candidate["profile_id"])
    profile_width = min(profile["width_mm"], profile["depth_mm"])
    scene = trimesh.Scene()
    for member in candidate["members"]:
        scene.add_geometry(_member_mesh(member, profile_width), node_name=f"member:{member['id']}", geom_name=f"member:{member['id']}")
    for joint in candidate["joints"]:
        radius = max(5.0, profile_width * 0.22)
        mesh = trimesh.creation.icosphere(subdivisions=1, radius=radius)
        mesh.apply_translation(joint["position"])
        mesh.visual.vertex_colors = np.tile(
            COLORS["printed" if joint["requires_printed_connector"] else "joint"],
            (len(mesh.vertices), 1),
        )
        scene.add_geometry(mesh, node_name=f"joint:{joint['id']}", geom_name=f"joint:{joint['id']}")
    for support in request["supports"]:
        mesh = trimesh.creation.cylinder(radius=max(6.0, profile_width * 0.3), height=max(4.0, profile_width * 0.15))
        mesh.apply_translation([support["x_mm"], support["y_mm"] - 2, support["z_mm"]])
        mesh.visual.vertex_colors = np.tile(COLORS["support"], (len(mesh.vertices), 1))
        scene.add_geometry(mesh, node_name=f"support:{support['id']}", geom_name=f"support:{support['id']}")
    for case in request["load_cases"]:
        for load in case["point_loads"]:
            magnitude = math.sqrt(load["fx_n"] ** 2 + load["fy_n"] ** 2 + load["fz_n"] ** 2)
            height = max(30.0, min(120.0, magnitude * 0.12))
            mesh = trimesh.creation.cylinder(radius=max(3.0, profile_width * 0.12), height=height)
            mesh.apply_translation([load["x_mm"], load["y_mm"] + height / 2, load["z_mm"]])
            mesh.visual.vertex_colors = np.tile(COLORS["load"], (len(mesh.vertices), 1))
            scene.add_geometry(mesh, node_name=f"load:{load['id']}", geom_name=f"load:{load['id']}")
    for zone in request["keepout_zones"]:
        extents = [
            zone["max_x_mm"] - zone["min_x_mm"],
            zone["max_y_mm"] - zone["min_y_mm"],
            zone["max_z_mm"] - zone["min_z_mm"],
        ]
        mesh = trimesh.creation.box(extents=extents)
        mesh.apply_translation([
            (zone["min_x_mm"] + zone["max_x_mm"]) / 2,
            (zone["min_y_mm"] + zone["max_y_mm"]) / 2,
            (zone["min_z_mm"] + zone["max_z_mm"]) / 2,
        ])
        mesh.visual.vertex_colors = np.tile(COLORS["keepout"], (len(mesh.vertices), 1))
        scene.add_geometry(mesh, node_name=f"keepout:{zone['id']}", geom_name=f"keepout:{zone['id']}")
    path.write_bytes(trimesh.exchange.gltf.export_glb(scene))
