from __future__ import annotations

import csv
import json
import os
import shutil
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import yaml

from .rendering import write_glb


def atomic_directory(target: Path, builder: Callable[[Path], None], *, replace: bool = False) -> None:
    target = target.resolve()
    if target.exists() and not replace:
        raise ValueError(f"output directory already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".{target.name}.tmp-{uuid.uuid4().hex}"
    backup = target.parent / f".{target.name}.old-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        builder(staging)
        if target.exists():
            os.replace(target, backup)
        os.replace(staging, target)
        shutil.rmtree(backup, ignore_errors=True)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        if backup.exists() and not target.exists():
            os.replace(backup, target)
        raise


def write_json(value: Any, path: Path) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_optimization(optimization: dict[str, Any], target: Path) -> None:
    def build(staging: Path) -> None:
        if not optimization["candidates"]:
            write_json({
                "schema_version": "1.0",
                "status": "INFEASIBLE",
                "examined_candidates": optimization["examined_candidates"],
                "rejected_reasons": optimization["rejected_reasons"],
                "disclaimer": optimization["disclaimer"],
            }, staging / "validation.json")
        else:
            candidate_root = staging / "candidates"
            candidate_root.mkdir()
            for candidate in optimization["candidates"]:
                candidate_dir = candidate_root / candidate["id"]
                candidate_dir.mkdir()
                write_glb(candidate, optimization["catalog"], optimization["request"], candidate_dir / "preview.glb")
                candidate["preview_path"] = f"candidates/{candidate['id']}/preview.glb"
        write_json(optimization, staging / "optimization.json")

    atomic_directory(target, build)


def _catalog_index(optimization: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    catalog = optimization["catalog"]
    return (
        {item["id"]: item for item in catalog["profiles"]},
        {item["id"]: item for item in catalog["connections"]},
        {item["id"]: item for item in catalog["fasteners"]},
    )


def _bom(optimization: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    profiles, connections, fasteners = _catalog_index(optimization)
    profile = profiles[candidate["profile_id"]]
    length_by_cut = Counter(round(member["length_mm"], 3) for member in candidate["members"])
    items: list[dict[str, Any]] = [{
        "kind": "profile",
        "item_id": profile["id"],
        "description": f"{profile['series']} extrusion",
        "quantity": len(candidate["members"]),
        "total_length_mm": round(sum(member["length_mm"] for member in candidate["members"]), 3),
        "cut_groups": [{"length_mm": length, "quantity": quantity} for length, quantity in sorted(length_by_cut.items())],
        "source": profile["source"],
        "verified": profile["verified"],
    }]
    connection_counts = Counter()
    for joint in candidate["joints"]:
        if joint["connection_id"]:
            connection_counts[joint["connection_id"]] += joint["standard_bracket_quantity"]
        if joint["brace_connection_id"]:
            connection_counts[joint["brace_connection_id"]] += joint["brace_bracket_quantity"]
    for item_id, quantity in sorted(connection_counts.items()):
        connection = connections[item_id]
        items.append({
            "kind": "connection",
            "item_id": item_id,
            "description": connection["kind"],
            "quantity": quantity,
            "source": connection["source"],
            "verified": connection["verified"],
        })
    for item_id, quantity in candidate["fastener_quantities"].items():
        fastener = fasteners[item_id]
        items.append({
            "kind": "fastener",
            "item_id": item_id,
            "description": fastener["description"],
            "quantity": quantity,
            "source": fastener["source"],
            "verified": fastener["verified"],
        })
    return {
        "schema_version": "1.0",
        "candidate_id": candidate["id"],
        "status": candidate["status"],
        "estimated_cost_cny": candidate["estimated_cost_cny"],
        "estimated_mass_kg": candidate["estimated_mass_kg"],
        "items": items,
        "blockers": candidate["blockers"],
    }


def _assembly(candidate: dict[str, Any]) -> dict[str, Any]:
    role_ids: dict[str, list[str]] = {}
    for role in ("base-rail", "leg", "top-rail", "cross-rail", "brace"):
        role_ids[role] = [member["id"] for member in candidate["members"] if member["role"] == role]
    steps = [
        {"id": "verify-cuts", "title": "Verify every cut and deburr all profile ends", "depends_on": [], "member_ids": [member["id"] for member in candidate["members"]]},
        {"id": "assemble-base", "title": "Assemble and square the base frame", "depends_on": ["verify-cuts"], "member_ids": role_ids["base-rail"]},
        {"id": "install-legs", "title": "Install legs while the base remains supported", "depends_on": ["assemble-base"], "member_ids": role_ids["leg"]},
        {"id": "assemble-top", "title": "Assemble top rails and mounting cross rails", "depends_on": ["install-legs"], "member_ids": [*role_ids["top-rail"], *role_ids["cross-rail"]]},
        {"id": "install-bracing", "title": "Install catalogued diagonal bracing", "depends_on": ["assemble-top"], "member_ids": role_ids["brace"]},
        {"id": "inspect", "title": "Check squareness, fastener torque, stability and all release blockers", "depends_on": ["install-bracing"], "member_ids": []},
    ]
    return {"schema_version": "1.0", "candidate_id": candidate["id"], "steps": steps}


def _fem_input(optimization: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any] | None:
    if candidate["printed_connector_requirements"]:
        return None
    profiles, connections, _ = _catalog_index(optimization)
    profile = profiles[candidate["profile_id"]]
    material = optimization["catalog"]["material"]
    corner_ids = sorted({
        identifier
        for joint in candidate["joints"]
        for identifier in (joint["connection_id"], joint["brace_connection_id"])
        if identifier
    })
    fem_connections = []
    for connection_id in corner_ids:
        connection = connections[connection_id]
        fem_connections.append({
            "id": connection_id,
            "capacities": {
                "fx_n": connection["force_capacity_n"], "fy_n": connection["force_capacity_n"], "fz_n": connection["force_capacity_n"],
                "mx_nmm": connection["moment_capacity_nmm"], "my_nmm": connection["moment_capacity_nmm"], "mz_nmm": connection["moment_capacity_nmm"],
            },
            "stiffness": {
                "kx_n_per_mm": connection["translational_stiffness_n_per_mm"],
                "ky_n_per_mm": connection["translational_stiffness_n_per_mm"],
                "kz_n_per_mm": connection["translational_stiffness_n_per_mm"],
                "krx_nmm_per_rad": connection["rotational_stiffness_nmm_per_rad"],
                "kry_nmm_per_rad": connection["rotational_stiffness_nmm_per_rad"],
                "krz_nmm_per_rad": connection["rotational_stiffness_nmm_per_rad"],
            },
            "source": connection["source"],
            "verified": connection["verified"],
        })
    coordinate_nodes: dict[tuple[float, float, float], str] = {}
    for member in candidate["members"]:
        for coordinate in (tuple(member["start"]), tuple(member["end"])):
            coordinate_nodes.setdefault(coordinate, f"N{len(coordinate_nodes) + 1:03d}")
    support_coordinates = {(item["x_mm"], item["y_mm"], item["z_mm"]) for item in optimization["request"]["supports"]}
    nodes = [{
        "id": node_id,
        "x_mm": coordinate[0], "y_mm": coordinate[1], "z_mm": coordinate[2],
        **({"support": {"dx": True, "dy": True, "dz": True, "rx": True, "ry": True, "rz": True}} if coordinate in support_coordinates else {}),
    } for coordinate, node_id in coordinate_nodes.items()]
    default_connection = corner_ids[0]
    brace_connection = next((identifier for identifier in corner_ids if connections[identifier]["kind"] == "diagonal-brace"), default_connection)
    members = [{
        "id": member["id"],
        "node_i": coordinate_nodes[tuple(member["start"])],
        "node_j": coordinate_nodes[tuple(member["end"])],
        "material": material["id"],
        "section": profile["id"],
        "connection_i": brace_connection if member["role"] == "brace" else default_connection,
        "connection_j": brace_connection if member["role"] == "brace" else default_connection,
    } for member in candidate["members"]]
    load_cases = []
    for case in optimization["request"]["load_cases"]:
        nodal_loads = []
        for load in case["point_loads"]:
            coordinate = (load["x_mm"], load["y_mm"], load["z_mm"])
            if coordinate not in coordinate_nodes:
                raise ValueError(f"load {load['id']} does not coincide with a generated structural node")
            nodal_loads.append({
                "node": coordinate_nodes[coordinate],
                "fx_n": load["fx_n"], "fy_n": load["fy_n"], "fz_n": load["fz_n"],
                "mx_nmm": load["mx_nmm"], "my_nmm": load["my_nmm"], "mz_nmm": load["mz_nmm"],
                "source_system": "engineering.structure-planning",
            })
        load_cases.append({"id": case["id"], "description": case["description"], "include_self_weight": True, "nodal_loads": nodal_loads})
    return {
        "schema_version": "1.0",
        "metadata": {
            "name": f"{optimization['request']['metadata']['name']} / {candidate['id']}",
            "description": "Generated by Sindri structure planning; requires independent FEM review.",
            "units": "mm-N-MPa",
            "intended_use": optimization["request"]["metadata"]["intended_use"],
            "human_support": False,
        },
        "materials": [material],
        "sections": [{
            key: profile[key]
            for key in (
                "id", "area_mm2", "iy_mm4", "iz_mm4", "torsion_j_mm4",
                "extreme_y_mm", "extreme_z_mm", "source", "verified",
            )
        }],
        "connections": fem_connections,
        "nodes": nodes,
        "members": members,
        "load_cases": load_cases,
        "limits": {
            "safety_factor": optimization["request"]["limits"]["safety_factor"],
            "max_deflection_mm": optimization["request"]["limits"]["max_deflection_mm"],
            "max_joint_translation_mm": 0.25,
            "max_joint_rotation_deg": 0.5,
            "proof_load_factor": 1.5,
            "equilibrium_tolerance_n": 0.1,
        },
        "local_solid_analysis": {"enabled": False, "backend": "gmsh-calculix"},
    }


def write_selection(optimization_path: Path, candidate_id: str, target: Path) -> dict[str, Any]:
    optimization = json.loads(optimization_path.read_text(encoding="utf-8"))
    candidate = next((item for item in optimization.get("candidates", []) if item["id"] == candidate_id), None)
    if candidate is None:
        raise ValueError(f"unknown candidate id: {candidate_id}")

    def build(staging: Path) -> None:
        plan = {
            "schema_version": "1.0",
            "status": candidate["status"],
            "candidate_id": candidate["id"],
            "request": optimization["request"],
            "objective_order": optimization["objective_order"],
            "estimated_cost_cny": candidate["estimated_cost_cny"],
            "estimated_mass_kg": candidate["estimated_mass_kg"],
            "part_count": candidate["part_count"],
            "members": candidate["members"],
            "joints": candidate["joints"],
            "screening": candidate["screening"],
            "blockers": candidate["blockers"],
            "disclaimer": optimization["disclaimer"],
        }
        write_json(plan, staging / "plan.json")
        write_json(_bom(optimization, candidate), staging / "bom.json")
        write_json(_assembly(candidate), staging / "assembly.json")
        write_json(candidate["screening"], staging / "screening.json")
        write_json({
            "schema_version": "1.0",
            "candidate_id": candidate["id"],
            "requirements": candidate["printed_connector_requirements"],
        }, staging / "printed-connectors.json")
        with (staging / "cut-list.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["member_id", "role", "profile_id", "length_mm", "quantity"])
            writer.writeheader()
            for member in candidate["members"]:
                writer.writerow({
                    "member_id": member["id"], "role": member["role"], "profile_id": member["profile_id"],
                    "length_mm": member["length_mm"], "quantity": 1,
                })
        source_preview = optimization_path.parent / candidate["preview_path"]
        if not source_preview.is_file() or not source_preview.resolve().is_relative_to(optimization_path.parent.resolve()):
            raise ValueError("candidate preview path is missing or unsafe")
        shutil.copyfile(source_preview, staging / "preview.glb")
        fem = _fem_input(optimization, candidate)
        if fem is not None:
            (staging / "fem-input.yaml").write_text(yaml.safe_dump(fem, sort_keys=False, allow_unicode=True), encoding="utf-8")

    atomic_directory(target, build)
    return candidate
