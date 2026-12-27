from __future__ import annotations

import ast
import csv
import hashlib
import json
import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
import yaml

from .artifacts import atomic_directory, write_json


COLORS = {
    "primary": [54, 62, 65, 255],
    "secondary": [96, 109, 111, 255],
    "surface": [154, 111, 74, 255],
    "drive": [214, 151, 67, 255],
    "electronics": [35, 39, 38, 255],
    "control": [123, 225, 93, 255],
    "printed": [72, 181, 198, 255],
    "support": [112, 168, 220, 255],
    "load": [237, 123, 103, 255],
    "keepout": [237, 123, 103, 160],
}

ALLOWED_BINARY = {
    ast.Add: lambda left, right: left + right,
    ast.Sub: lambda left, right: left - right,
    ast.Mult: lambda left, right: left * right,
    ast.Div: lambda left, right: left / right,
    ast.Pow: lambda left, right: left**right,
}
ALLOWED_UNARY = {ast.UAdd: lambda value: value, ast.USub: lambda value: -value}


def _number(value: Any, variables: dict[str, Any]) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"invalid numeric expression: {value!r}")
    tree = ast.parse(value, mode="eval")

    def evaluate(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            candidate = variables.get(node.id)
            if not isinstance(candidate, (int, float)) or isinstance(candidate, bool):
                raise ValueError(f"unknown numeric variable: {node.id}")
            return float(candidate)
        if isinstance(node, ast.BinOp) and type(node.op) in ALLOWED_BINARY:
            return ALLOWED_BINARY[type(node.op)](evaluate(node.left), evaluate(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in ALLOWED_UNARY:
            return ALLOWED_UNARY[type(node.op)](evaluate(node.operand))
        raise ValueError(f"unsafe numeric expression: {value}")

    result = evaluate(tree)
    if not math.isfinite(result):
        raise ValueError(f"numeric expression is not finite: {value}")
    return round(result, 6)


def _format(value: Any, variables: dict[str, Any]) -> Any:
    return value.format_map(variables) if isinstance(value, str) else value


def _resolve_document(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        return {key: _resolve_document(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_document(item, variables) for item in value]
    if isinstance(value, str) and value.startswith("="):
        return _number(value[1:], variables)
    if isinstance(value, str):
        for name, replacement in variables.items():
            value = value.replace(f"${{{name}}}", str(replacement))
        return value
    return value


def _vector(values: Any, variables: dict[str, Any], label: str) -> list[float]:
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError(f"{label} must contain exactly three values")
    return [_number(value, variables) for value in values]


def _contexts(component: dict[str, Any]) -> list[dict[str, Any]]:
    repeat = component.get("repeat")
    if repeat is None:
        return [{}]
    if not isinstance(repeat, list) or not repeat or not all(isinstance(item, dict) for item in repeat):
        raise ValueError("component repeat must be a non-empty list of objects")
    return repeat


def _expand_components(definitions: list[dict[str, Any]], variables: dict[str, Any]) -> list[dict[str, Any]]:
    components: list[dict[str, Any]] = []
    for definition in definitions:
        for context in _contexts(definition):
            scope = {**variables, **context}
            identifier = _format(definition.get("id"), scope)
            if not isinstance(identifier, str) or not identifier:
                raise ValueError("every component requires an id")
            primitive = definition.get("primitive", "box")
            if primitive not in {"box", "cylinder"}:
                raise ValueError(f"unsupported assembly primitive: {primitive}")
            center = _vector(definition.get("center"), scope, f"{identifier}.center")
            if primitive == "box":
                extents = _vector(definition.get("extents"), scope, f"{identifier}.extents")
                if any(value <= 0 for value in extents):
                    raise ValueError(f"{identifier} has non-positive extents")
                geometry = {"primitive": "box", "extents_mm": extents, "center_mm": center}
                default_length = max(extents)
            else:
                radius = _number(definition.get("radius"), scope)
                height = _number(definition.get("height"), scope)
                axis = definition.get("axis", "y")
                if radius <= 0 or height <= 0 or axis not in {"x", "y", "z"}:
                    raise ValueError(f"{identifier} has invalid cylinder geometry")
                geometry = {"primitive": "cylinder", "radius_mm": radius, "height_mm": height, "axis": axis, "center_mm": center}
                default_length = height
            color = _format(definition.get("color", "primary"), scope)
            if color not in COLORS:
                raise ValueError(f"{identifier} uses unknown color layer: {color}")
            components.append({
                "id": identifier,
                "role": _format(definition.get("role", "member"), scope),
                "profile_id": _format(definition.get("profile_id", "unspecified"), scope),
                "profile_series": _format(definition.get("profile_series", definition.get("profile_id", "unspecified")), scope),
                "length_mm": _number(definition.get("length", default_length), scope),
                "color": color,
                "geometry": geometry,
            })
    ids = [item["id"] for item in components]
    if len(ids) != len(set(ids)):
        raise ValueError("expanded assembly contains duplicate component ids")
    return components


def _candidate_id(candidate: dict[str, Any]) -> str:
    normalized = json.dumps(candidate, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"candidate-{hashlib.sha256(normalized.encode()).hexdigest()[:12]}"


def _metric(candidate: dict[str, Any], name: str) -> float:
    value = candidate.get(name)
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"candidate metric {name} must be finite")
    return float(value)


def _render_component(scene: trimesh.Scene, component: dict[str, Any]) -> None:
    geometry = component["geometry"]
    if geometry["primitive"] == "box":
        mesh = trimesh.creation.box(extents=geometry["extents_mm"])
    else:
        mesh = trimesh.creation.cylinder(radius=geometry["radius_mm"], height=geometry["height_mm"], sections=32)
        axis = geometry["axis"]
        if axis == "x":
            mesh.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [0, 1, 0]))
        elif axis == "y":
            mesh.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0]))
    mesh.apply_translation(geometry["center_mm"])
    mesh.visual.vertex_colors = np.tile(COLORS[component["color"]], (len(mesh.vertices), 1))
    name = f"member:{component['id']}"
    scene.add_geometry(mesh, node_name=name, geom_name=name)


def _render_markers(scene: trimesh.Scene, markers: list[dict[str, Any]], variables: dict[str, Any]) -> None:
    for marker in markers:
        scope = {**variables, **marker.get("variables", {})}
        kind = marker.get("kind")
        if kind not in {"support", "load", "keepout"}:
            raise ValueError(f"unknown marker kind: {kind}")
        identifier = marker.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("marker id is required")
        center = _vector(marker.get("center"), scope, f"marker {identifier}.center")
        if "extents" in marker:
            extents = _vector(marker["extents"], scope, f"marker {identifier}.extents")
            mesh = trimesh.creation.box(extents=extents)
        else:
            radius = _number(marker.get("radius", 10), scope)
            height = _number(marker.get("height", 10), scope)
            mesh = trimesh.creation.cylinder(radius=radius, height=height, sections=24)
            mesh.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0]))
        mesh.apply_translation(center)
        mesh.visual.vertex_colors = np.tile(COLORS[kind], (len(mesh.vertices), 1))
        name = f"{kind}:{identifier}"
        scene.add_geometry(mesh, node_name=name, geom_name=name)


def _validate_steps(steps: list[dict[str, Any]], member_ids: set[str]) -> None:
    ids = [step.get("id") for step in steps]
    if any(not isinstance(identifier, str) or not identifier for identifier in ids) or len(ids) != len(set(ids)):
        raise ValueError("assembly steps require unique ids")
    known = set(ids)
    for step in steps:
        dependencies = step.get("depends_on", [])
        if not isinstance(dependencies, list) or not set(dependencies) <= known or step["id"] in dependencies:
            raise ValueError(f"assembly step {step['id']} has invalid dependencies")
        if not set(step.get("member_ids", [])) <= member_ids:
            raise ValueError(f"assembly step {step['id']} references an unknown component")
    pending = {step["id"]: set(step.get("depends_on", [])) for step in steps}
    completed: set[str] = set()
    while pending:
        ready = {identifier for identifier, dependencies in pending.items() if dependencies <= completed}
        if not ready:
            raise ValueError("assembly step dependencies contain a cycle")
        completed |= ready
        for identifier in ready:
            pending.pop(identifier)


def _bom(candidate: dict[str, Any]) -> dict[str, Any]:
    groups: dict[tuple[str, float], dict[str, Any]] = {}
    for member in candidate["members"]:
        key = (member["profile_id"], member["length_mm"])
        groups.setdefault(key, {"profile_id": key[0], "length_mm": key[1], "quantity": 0, "member_ids": []})
        groups[key]["quantity"] += 1
        groups[key]["member_ids"].append(member["id"])
    return {"schema_version": "1.0", "status": candidate["status"], "candidate_id": candidate["id"], "items": sorted(groups.values(), key=lambda item: (item["profile_id"], item["length_mm"]))}


def write_assembly_optimization(target: Path, specification_path: Path) -> dict[str, Any]:
    specification_path = specification_path.resolve()
    specification = yaml.safe_load(specification_path.read_text(encoding="utf-8"))
    if specification.get("schema_version") != "1.0":
        raise ValueError("assembly specification must use schema_version 1.0")
    metadata = specification.get("metadata", {})
    if metadata.get("human_support") is not False:
        raise ValueError("generic assembly optimization refuses human-support structures")
    variables_file = specification.get("variables_file")
    shared_variables: dict[str, Any] = {}
    if variables_file is not None:
        if not isinstance(variables_file, str) or Path(variables_file).is_absolute():
            raise ValueError("assembly variables_file must be relative")
        variables_path = (specification_path.parent / variables_file).resolve()
        if not variables_path.is_file() or not variables_path.is_relative_to(specification_path.parent):
            raise ValueError("assembly variables_file is missing or escapes the project input directory")
        shared_variables = json.loads(variables_path.read_text(encoding="utf-8"))
        if not isinstance(shared_variables, dict):
            raise ValueError("shared assembly variables must be an object")
    variables = {**shared_variables, **specification.get("variables", {})}
    if not isinstance(variables, dict):
        raise ValueError("assembly variables must be an object")
    definitions = specification.get("components", [])
    candidate_specs = specification.get("candidates", [])
    objective_order = specification.get("objective_order", ["estimated_cost_cny", "part_count", "estimated_mass_kg"])
    if not isinstance(definitions, list) or not definitions or not isinstance(candidate_specs, list) or not candidate_specs:
        raise ValueError("assembly specification requires components and candidates")
    allowed_objectives = {"estimated_cost_cny", "part_count", "estimated_mass_kg"}
    if not isinstance(objective_order, list) or not objective_order or not set(objective_order) <= allowed_objectives:
        raise ValueError("assembly objective_order is invalid")
    keys = [item.get("key") for item in candidate_specs]
    if any(not isinstance(key, str) or not key for key in keys) or len(keys) != len(set(keys)):
        raise ValueError("assembly candidates require unique keys")

    constraints = specification.get("constraints", {})
    feasible: list[dict[str, Any]] = []
    rejected: dict[str, list[str]] = {}
    rendered: dict[str, trimesh.Scene] = {}
    for candidate_spec in candidate_specs:
        key = candidate_spec["key"]
        scope = {**variables, **candidate_spec.get("variables", {})}
        members = _expand_components(definitions, scope)
        failures = list(candidate_spec.get("screening", {}).get("failures", []))
        metrics = {
            "estimated_cost_cny": _metric(candidate_spec, "estimated_cost_cny"),
            "estimated_mass_kg": _metric(candidate_spec, "estimated_mass_kg"),
            "part_count": int(_metric(candidate_spec, "part_count")),
        }
        if metrics["estimated_cost_cny"] > float(constraints.get("max_cost_cny", math.inf)):
            failures.append("budget")
        if metrics["estimated_mass_kg"] > float(constraints.get("max_mass_kg", math.inf)):
            failures.append("mass")
        if metrics["part_count"] > int(constraints.get("max_part_count", 2**31 - 1)):
            failures.append("part-count")
        if failures:
            rejected[key] = sorted(set(failures))
            continue
        normalized = {"key": key, "variables": scope, "members": members, "metrics": metrics, "screening": candidate_spec.get("screening", {})}
        identifier = _candidate_id(normalized)
        scene = trimesh.Scene()
        for member in members:
            _render_component(scene, member)
        _render_markers(scene, specification.get("markers", []), scope)
        rendered[key] = scene
        feasible.append({
            "id": identifier,
            "key": key,
            "status": "GENERATED" if specification.get("verified") is True else "GENERATED_UNVERIFIED",
            "profile_id": _format(candidate_spec.get("profile_id", key), scope),
            "profile_series": _format(candidate_spec.get("profile_series", key), scope),
            **metrics,
            "members": members,
            "joints": candidate_spec.get("joints", []),
            "screening": {**candidate_spec.get("screening", {}), "failures": []},
            "printed_connector_requirements": specification.get("printed_requirements", []),
            "blockers": [],
            "engineering_notes": specification.get("engineering_notes", []),
            "preview_path": f"candidates/{key}/preview.glb",
            "variables": scope,
        })
    feasible.sort(key=lambda candidate: tuple(candidate[objective] for objective in objective_order) + (candidate["id"],))
    feasible = feasible[:3]
    if not feasible:
        raise ValueError(f"no feasible assembly candidate: {rejected}")
    selected = feasible[0]
    steps = specification.get("assembly_steps", [])
    _validate_steps(steps, {member["id"] for member in selected["members"]})

    fem_relative = specification.get("fem_input")
    if not isinstance(fem_relative, str) or Path(fem_relative).is_absolute():
        raise ValueError("assembly fem_input must be relative to the specification")
    fem_source = (specification_path.parent / fem_relative).resolve()
    if not fem_source.is_file() or not fem_source.is_relative_to(specification_path.parent):
        raise ValueError("assembly fem_input is missing or escapes the project input directory")
    fem_document = _resolve_document(yaml.safe_load(fem_source.read_text(encoding="utf-8")), selected["variables"])
    if fem_document.get("metadata", {}).get("human_support") is not False:
        raise ValueError("FEM input must explicitly refuse human support")

    optimization = {
        "schema_version": "1.0",
        "status": selected["status"],
        "request": {"metadata": metadata, "variables": variables, "constraints": constraints, "reference_sources": specification.get("reference_sources", [])},
        "recommended_candidate_id": selected["id"],
        "candidates": feasible,
        "objective_order": objective_order,
        "examined_candidates": len(candidate_specs),
        "rejected_reasons": rejected,
        "design_basis": "Generic project-owned candidate geometry ranked by declared hard constraints and lexicographic objectives.",
    }
    plan = {
        "schema_version": "1.0", "status": selected["status"], "candidate_id": selected["id"],
        "candidate_key": selected["key"], "variables": selected["variables"], "components": selected["members"],
        "electronics_requirements": specification.get("electronics_requirements", []),
        "printed_part_requirements": specification.get("printed_requirements", []),
        "engineering_notes": specification.get("engineering_notes", []), "design_basis": optimization["design_basis"],
    }
    assembly = {"schema_version": "1.0", "status": selected["status"], "candidate_id": selected["id"], "steps": steps, "engineering_notes": specification.get("engineering_notes", [])}
    screening = {"schema_version": "1.0", "status": selected["status"], "candidate_id": selected["id"], **selected["screening"]}

    def build(staging: Path) -> None:
        for candidate in feasible:
            candidate_dir = staging / "candidates" / candidate["key"]
            candidate_dir.mkdir(parents=True)
            candidate_dir.joinpath("preview.glb").write_bytes(trimesh.exchange.gltf.export_glb(rendered[candidate["key"]]))
        shutil.copyfile(staging / selected["preview_path"], staging / "preview.glb")
        write_json(optimization, staging / "optimization.json")
        write_json(plan, staging / "plan.json")
        write_json(_bom(selected), staging / "bom.json")
        write_json(assembly, staging / "assembly.json")
        write_json(screening, staging / "screening.json")
        write_json({"schema_version": "1.0", "status": selected["status"], "requirements": specification.get("printed_requirements", [])}, staging / "printed-requirements.json")
        (staging / "fem-input.yaml").write_text(yaml.safe_dump(fem_document, sort_keys=False, allow_unicode=True), encoding="utf-8")
        with (staging / "cut-list.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["member_id", "role", "profile_id", "length_mm", "quantity"])
            writer.writeheader()
            for member in selected["members"]:
                writer.writerow({"member_id": member["id"], "role": member["role"], "profile_id": member["profile_id"], "length_mm": member["length_mm"], "quantity": 1})

    atomic_directory(target, build, replace=True)
    return {"candidate_id": selected["id"], "candidate_key": selected["key"], "optimization": optimization, "plan": plan, "assembly": assembly}
