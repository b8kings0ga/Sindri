from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from typing import Any

from .models import Catalog, Connection, Point, Profile, StructureRequest


Coordinate = tuple[float, float, float]


def _round(value: float) -> float:
    return round(float(value), 6)


def _point(point: Point) -> Coordinate:
    return (_round(point.x_mm), _round(point.y_mm), _round(point.z_mm))


def _node_id(point: Coordinate) -> str:
    digest = hashlib.sha256(json.dumps(point).encode()).hexdigest()[:10]
    return f"node-{digest}"


def _member(member_id: str, start: Coordinate, end: Coordinate, role: str, profile: Profile) -> dict[str, Any]:
    length = math.dist(start, end)
    return {
        "id": member_id,
        "role": role,
        "profile_id": profile.id,
        "profile_series": profile.series,
        "start": list(start),
        "end": list(end),
        "length_mm": _round(length),
    }


def _unique_positions(values: list[float], maximum: float) -> list[float]:
    return sorted({_round(value) for value in values if 1e-6 < value < maximum - 1e-6})


def _generate_members(
    request: StructureRequest,
    profile: Profile,
    extra_rails: int,
    brace_axes: tuple[str, ...],
) -> list[dict[str, Any]]:
    width, depth, height = request.envelope.width_mm, request.envelope.depth_mm, request.envelope.height_mm
    top_points = [*request.mounting_points, *(load for case in request.load_cases for load in case.point_loads)]
    required_x = _unique_positions([point.x_mm for point in top_points], width)
    optional_x = [width * index / (extra_rails + 1) for index in range(1, extra_rails + 1)]
    x_breaks = [0.0, *_unique_positions([*required_x, *optional_x], width), width]
    members: list[dict[str, Any]] = []

    for z, label in ((0.0, "front"), (depth, "back")):
        for index, (x0, x1) in enumerate(zip(x_breaks, x_breaks[1:])):
            members.append(_member(f"top-{label}-{index + 1}", (x0, height, z), (x1, height, z), "top-rail", profile))

    for x, label in ((0.0, "left"), (width, "right")):
        relevant_z = [point.z_mm for point in top_points if abs(point.x_mm - x) <= 1e-6]
        z_breaks = [0.0, *_unique_positions(relevant_z, depth), depth]
        for index, (z0, z1) in enumerate(zip(z_breaks, z_breaks[1:])):
            members.append(_member(f"top-{label}-{index + 1}", (x, height, z0), (x, height, z1), "top-rail", profile))

    for index, x in enumerate(x_breaks[1:-1]):
        relevant_z = [
            point.z_mm
            for point in top_points
            if abs(point.x_mm - x) <= 1e-6
        ]
        z_breaks = [0.0, *_unique_positions(relevant_z, depth), depth]
        for segment, (z0, z1) in enumerate(zip(z_breaks, z_breaks[1:])):
            members.append(_member(f"top-cross-{index + 1}-{segment + 1}", (x, height, z0), (x, height, z1), "cross-rail", profile))

    bottom_edges = (
        ("bottom-front", (0.0, 0.0, 0.0), (width, 0.0, 0.0)),
        ("bottom-back", (0.0, 0.0, depth), (width, 0.0, depth)),
        ("bottom-left", (0.0, 0.0, 0.0), (0.0, 0.0, depth)),
        ("bottom-right", (width, 0.0, 0.0), (width, 0.0, depth)),
    )
    members.extend(_member(name, start, end, "base-rail", profile) for name, start, end in bottom_edges)

    for label, x, z in (("fl", 0.0, 0.0), ("fr", width, 0.0), ("bl", 0.0, depth), ("br", width, depth)):
        members.append(_member(f"leg-{label}", (x, 0.0, z), (x, height, z), "leg", profile))

    if "x" in brace_axes:
        members.append(_member("brace-x-front", (0.0, 0.0, 0.0), (width, height, 0.0), "brace", profile))
    if "z" in brace_axes:
        members.append(_member("brace-z-left", (0.0, 0.0, 0.0), (0.0, height, depth), "brace", profile))
    return members


def _intersects_keepout(member: dict[str, Any], request: StructureRequest, profile: Profile) -> str | None:
    margin = max(profile.width_mm, profile.depth_mm) / 2
    start, end = member["start"], member["end"]
    bounds = (
        min(start[0], end[0]) - margin,
        max(start[0], end[0]) + margin,
        min(start[1], end[1]) - margin,
        max(start[1], end[1]) + margin,
        min(start[2], end[2]) - margin,
        max(start[2], end[2]) + margin,
    )
    for zone in request.keepout_zones:
        overlap = (
            bounds[0] < zone.max_x_mm and bounds[1] > zone.min_x_mm
            and bounds[2] < zone.max_y_mm and bounds[3] > zone.min_y_mm
            and bounds[4] < zone.max_z_mm and bounds[5] > zone.min_z_mm
        )
        if overlap:
            return zone.id
    return None


def _connection_for(catalog: Catalog, series: str, kind: str) -> Connection | None:
    return next(
        (item for item in catalog.connections if item.kind == kind and series in item.compatible_series),
        None,
    )


def _build_joints(members: list[dict[str, Any]], corner: Connection | None, brace: Connection | None) -> list[dict[str, Any]]:
    endpoints: dict[Coordinate, list[dict[str, Any]]] = defaultdict(list)
    for member in members:
        endpoints[tuple(member["start"])].append(member)
        endpoints[tuple(member["end"])].append(member)
    joints = []
    for coordinate, connected in sorted(endpoints.items()):
        if len(connected) < 2:
            continue
        brace_count = sum(member["role"] == "brace" for member in connected)
        standard_quantity = max(1, len(connected) - 1 - brace_count)
        joints.append({
            "id": f"joint-{_node_id(coordinate).removeprefix('node-')}",
            "position": list(coordinate),
            "member_ids": sorted(member["id"] for member in connected),
            "connection_id": corner.id if corner else None,
            "standard_bracket_quantity": standard_quantity if corner else 0,
            "brace_connection_id": brace.id if brace_count and brace else None,
            "brace_bracket_quantity": brace_count * 2 if brace else 0,
            "requires_printed_connector": corner is None,
        })
    return joints


def _screen(
    request: StructureRequest,
    catalog: Catalog,
    profile: Profile,
    corner: Connection | None,
    brace: Connection | None,
    members: list[dict[str, Any]],
    joints: list[dict[str, Any]],
    brace_axes: tuple[str, ...],
) -> dict[str, Any]:
    loads = [load for case in request.load_cases for load in case.point_loads]
    vertical_n = sum(max(0.0, -load.fy_n) for load in loads)
    lateral_x_n = sum(abs(load.fx_n) for load in loads)
    lateral_z_n = sum(abs(load.fz_n) for load in loads)
    top_members = [member for member in members if member["role"] in {"top-rail", "cross-rail"}]
    effective_rails = max(2, len({tuple(member["start"])[:1] for member in top_members if member["role"] == "cross-rail"}) + 2)
    span_mm = max((member["length_mm"] for member in top_members), default=0)
    load_per_rail = vertical_n / effective_rails
    elastic_modulus = catalog.material.elastic_modulus_mpa
    inertia = min(profile.iy_mm4, profile.iz_mm4)
    extreme = max(profile.extreme_y_mm, profile.extreme_z_mm)
    deflection = load_per_rail * span_mm**3 / max(48 * elastic_modulus * inertia, 1e-9)
    bending_stress = (load_per_rail * span_mm / 4) * extreme / max(inertia, 1e-9)
    bending_utilization = bending_stress * request.limits.safety_factor / catalog.material.yield_strength_mpa
    leg_load = vertical_n / 4
    buckling_capacity = math.pi**2 * elastic_modulus * inertia / request.envelope.height_mm**2
    buckling_utilization = leg_load * request.limits.safety_factor / max(buckling_capacity, 1e-9)
    resultant = math.sqrt(vertical_n**2 + lateral_x_n**2 + lateral_z_n**2) / 4
    moment = math.sqrt(lateral_x_n**2 + lateral_z_n**2) * request.envelope.height_mm / 4
    if corner:
        connection_force_utilization = resultant * request.limits.safety_factor / corner.force_capacity_n
        connection_moment_utilization = moment * request.limits.safety_factor / corner.moment_capacity_nmm
        connection_utilization = max(connection_force_utilization, connection_moment_utilization)
    else:
        connection_utilization = math.inf

    failures: list[str] = []
    if deflection > request.limits.max_deflection_mm:
        failures.append("deflection")
    if max(bending_utilization, buckling_utilization) > request.limits.max_member_utilization:
        failures.append("member-capacity")
    if corner and connection_utilization > request.limits.max_connection_utilization:
        failures.append("connection-capacity")
    if lateral_x_n > 0 and "x" not in brace_axes:
        failures.append("missing-x-bracing")
    if lateral_z_n > 0 and "z" not in brace_axes:
        failures.append("missing-z-bracing")
    if any(member["length_mm"] > profile.max_stock_length_mm for member in members):
        failures.append("stock-length")

    return {
        "vertical_load_n": _round(vertical_n),
        "lateral_x_n": _round(lateral_x_n),
        "lateral_z_n": _round(lateral_z_n),
        "screened_span_mm": _round(span_mm),
        "estimated_deflection_mm": _round(deflection),
        "bending_utilization": _round(bending_utilization),
        "buckling_utilization": _round(buckling_utilization),
        "connection_utilization": None if math.isinf(connection_utilization) else _round(connection_utilization),
        "failures": sorted(set(failures)),
        "disclaimer": "Conservative screening for candidate ranking only; not a FEM result or release approval.",
    }


def _cost_and_mass(
    catalog: Catalog,
    profile: Profile,
    corner: Connection | None,
    brace: Connection | None,
    members: list[dict[str, Any]],
    joints: list[dict[str, Any]],
) -> tuple[float, float, int, dict[str, int]]:
    total_length_m = sum(member["length_mm"] for member in members) / 1000
    cost = total_length_m * profile.cost_cny_per_m
    mass = total_length_m * profile.mass_kg_per_m
    part_count = len(members)
    fasteners: dict[str, int] = defaultdict(int)
    for joint in joints:
        if corner:
            quantity = joint["standard_bracket_quantity"]
            cost += quantity * corner.unit_cost_cny
            mass += quantity * corner.unit_mass_kg
            part_count += quantity
            fasteners[corner.fastener_id] += quantity * corner.fasteners_per_bracket
        if brace and joint["brace_bracket_quantity"]:
            quantity = joint["brace_bracket_quantity"]
            cost += quantity * brace.unit_cost_cny
            mass += quantity * brace.unit_mass_kg
            part_count += quantity
            fasteners[brace.fastener_id] += quantity * brace.fasteners_per_bracket
    fastener_by_id = {item.id: item for item in catalog.fasteners}
    for fastener_id, quantity in fasteners.items():
        fastener = fastener_by_id[fastener_id]
        cost += quantity * fastener.unit_cost_cny
        mass += quantity * fastener.unit_mass_kg
        part_count += quantity
    return _round(cost), _round(mass), part_count, dict(sorted(fasteners.items()))


def _candidate(
    request: StructureRequest,
    catalog: Catalog,
    profile: Profile,
    extra_rails: int,
    brace_axes: tuple[str, ...],
) -> tuple[dict[str, Any] | None, str | None]:
    members = _generate_members(request, profile, extra_rails, brace_axes)
    for member in members:
        keepout = _intersects_keepout(member, request, profile)
        if keepout:
            return None, f"keepout:{keepout}"
    corner = _connection_for(catalog, profile.series, "corner-bracket")
    brace = _connection_for(catalog, profile.series, "diagonal-brace") if brace_axes else None
    if brace_axes and brace is None:
        return None, "missing-diagonal-brace-connection"
    if corner is None and not request.optimization.allow_printed_connector_requirements:
        return None, "missing-standard-corner"
    joints = _build_joints(members, corner, brace)
    screening = _screen(request, catalog, profile, corner, brace, members, joints, brace_axes)
    cost, mass, part_count, fasteners = _cost_and_mass(catalog, profile, corner, brace, members, joints)
    if cost > request.budget.max_cost_cny:
        screening["failures"].append("budget-cost")
    if mass > request.budget.max_mass_kg:
        screening["failures"].append("budget-mass")
    if screening["failures"]:
        return None, screening["failures"][0]

    printed_requirements = [
        {
            "id": f"printed-{joint['id']}",
            "joint_id": joint["id"],
            "position": joint["position"],
            "member_ids": joint["member_ids"],
            "required_force_n": _round(screening["vertical_load_n"] / 4 * request.limits.safety_factor),
            "required_moment_nmm": _round(
                math.sqrt(screening["lateral_x_n"] ** 2 + screening["lateral_z_n"] ** 2)
                * request.envelope.height_mm / 4 * request.limits.safety_factor
            ),
            "status": "blocked",
            "blocker": "Requires independent CAD, local solid validation and proof-load evidence.",
        }
        for joint in joints if joint["requires_printed_connector"]
    ]
    core = {
        "profile_id": profile.id,
        "profile_series": profile.series,
        "members": members,
        "joints": joints,
    }
    candidate_id = f"candidate-{hashlib.sha256(json.dumps(core, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:12]}"
    blockers = []
    if not catalog.verified:
        blockers.append("Catalog contains unverified material, section, connection, fastener or cost data.")
    if printed_requirements:
        blockers.append("One or more joints require independently validated printed connectors.")
    return {
        "id": candidate_id,
        "status": "BLOCKED_PRINTED_CONNECTOR" if printed_requirements else "UNVERIFIED" if blockers else "SCREENED",
        "profile_id": profile.id,
        "profile_series": profile.series,
        "extra_rail_count": extra_rails,
        "brace_axes": list(brace_axes),
        "estimated_cost_cny": cost,
        "estimated_mass_kg": mass,
        "part_count": part_count,
        "members": members,
        "joints": joints,
        "fastener_quantities": fasteners,
        "screening": screening,
        "printed_connector_requirements": printed_requirements,
        "blockers": blockers,
    }, None


def _dominates(left: dict[str, Any], right: dict[str, Any]) -> bool:
    keys = ("estimated_cost_cny", "part_count", "estimated_mass_kg")
    return all(left[key] <= right[key] for key in keys) and any(left[key] < right[key] for key in keys)


def optimize(request: StructureRequest, catalog: Catalog) -> dict[str, Any]:
    profiles = [profile for profile in catalog.profiles if profile.series in request.allowed_profile_series]
    if not profiles:
        raise ValueError("catalog contains no allowed profile series")
    brace_options: list[tuple[str, ...]] = [()]
    if request.optimization.allow_diagonal_braces:
        brace_options.extend([("x",), ("z",), ("x", "z")])
    rejected: dict[str, int] = defaultdict(int)
    candidates: list[dict[str, Any]] = []
    examined = 0
    for profile in profiles:
        for extra_rails in (0, 1, 2):
            for brace_axes in brace_options:
                if examined >= request.optimization.max_candidates:
                    break
                examined += 1
                candidate, reason = _candidate(request, catalog, profile, extra_rails, brace_axes)
                if candidate:
                    candidates.append(candidate)
                else:
                    rejected[reason or "unknown"] += 1
    candidates = list({candidate["id"]: candidate for candidate in candidates}.values())
    candidates.sort(key=lambda item: (
        bool(item["printed_connector_requirements"]),
        item["estimated_cost_cny"],
        item["part_count"],
        item["estimated_mass_kg"],
        item["id"],
    ))
    pareto = [candidate for candidate in candidates if not any(_dominates(other, candidate) for other in candidates if other is not candidate)]
    selected: list[dict[str, Any]] = []
    for candidate in [*pareto, *candidates]:
        if candidate["id"] not in {item["id"] for item in selected}:
            selected.append(candidate)
        if len(selected) == request.optimization.top_k:
            break
    selected.sort(key=lambda item: (
        bool(item["printed_connector_requirements"]),
        item["estimated_cost_cny"], item["part_count"], item["estimated_mass_kg"], item["id"],
    ))
    return {
        "schema_version": "1.0",
        "status": "CANDIDATES_READY" if selected else "INFEASIBLE",
        "request": request.model_dump(mode="json"),
        "catalog": {
            "name": catalog.metadata.name,
            "source": catalog.metadata.source,
            "verified": catalog.verified,
            "material": catalog.material.model_dump(mode="json"),
            "profiles": [profile.model_dump(mode="json") for profile in catalog.profiles],
            "connections": [connection.model_dump(mode="json") for connection in catalog.connections],
            "fasteners": [fastener.model_dump(mode="json") for fastener in catalog.fasteners],
        },
        "objective_order": ["hard-constraints", "estimated-cost-cny", "part-count", "estimated-mass-kg"],
        "examined_candidates": examined,
        "feasible_candidates": len(candidates),
        "rejected_reasons": dict(sorted(rejected.items())),
        "recommended_candidate_id": selected[0]["id"] if selected else None,
        "candidates": selected,
        "selection_required": True,
        "disclaimer": "Candidate screening does not replace supplier verification, FEM, connection testing or physical proof load.",
    }
