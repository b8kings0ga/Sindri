from __future__ import annotations

import math
import time
from collections.abc import Iterable
from typing import Any

from Pynite import FEModel3D

from .models import Connection, Member, StructuralModel
from .solid import local_solid_analysis_unavailable


DOF_NAMES = ("fx_n", "fy_n", "fz_n", "mx_nmm", "my_nmm", "mz_nmm")


def _length(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.dist(a, b)


def _max_abs(values: Iterable[float]) -> float:
    return max((abs(float(value)) for value in values), default=0.0)


def _build_solver(model: StructuralModel) -> FEModel3D:
    solver = FEModel3D()
    for node in model.nodes:
        solver.add_node(node.id, node.x_mm, node.y_mm, node.z_mm)
        if node.support:
            solver.def_support(node.id, *node.support.as_tuple())
    for material in model.materials:
        solver.add_material(
            material.id,
            material.elastic_modulus_mpa,
            material.shear_modulus_mpa,
            material.poisson_ratio,
            material.unit_weight_n_per_mm3,
            material.yield_strength_mpa,
        )
    for section in model.sections:
        solver.add_section(
            section.id,
            section.area_mm2,
            section.iy_mm4,
            section.iz_mm4,
            section.torsion_j_mm4,
        )
    for member in model.members:
        solver.add_member(
            member.id,
            member.node_i,
            member.node_j,
            member.material,
            member.section,
        )
    for case in model.load_cases:
        if case.include_self_weight:
            solver.add_member_self_weight("FY", -1.0, case.id)
        for load in case.nodal_loads:
            for direction, value in (
                ("FX", load.fx_n),
                ("FY", load.fy_n),
                ("FZ", load.fz_n),
                ("MX", load.mx_nmm),
                ("MY", load.my_nmm),
                ("MZ", load.mz_nmm),
            ):
                if value:
                    solver.add_node_load(load.node, direction, value, case.id)
        for load in case.member_distributed_loads:
            solver.add_member_dist_load(
                load.member,
                load.direction,
                load.start_n_per_mm,
                load.end_n_per_mm,
                case=case.id,
            )
        solver.add_load_combo(case.id, {case.id: 1.0})
    return solver


def _unknown_parameters(model: StructuralModel) -> list[str]:
    unknown: list[str] = []
    for material in model.materials:
        if not material.verified:
            unknown.append(f"material:{material.id} ({material.source})")
    for section in model.sections:
        if not section.verified:
            unknown.append(f"section:{section.id} ({section.source})")
    for connection in model.connections:
        if not connection.verified:
            unknown.append(f"connection:{connection.id} ({connection.source})")
    if model.local_solid_analysis.enabled:
        unknown.append("local solid analysis requested but gmsh-calculix backend is not implemented")
    return unknown


def _member_case_result(
    solver: FEModel3D,
    member: Member,
    model: StructuralModel,
    combo: str,
) -> dict[str, Any]:
    fe_member = solver.members[member.id]
    material = next(item for item in model.materials if item.id == member.material)
    section = next(item for item in model.sections if item.id == member.section)
    node_map = {node.id: node for node in model.nodes}
    a = node_map[member.node_i]
    b = node_map[member.node_j]
    length_mm = _length((a.x_mm, a.y_mm, a.z_mm), (b.x_mm, b.y_mm, b.z_mm))

    # A single deterministic sample pass is substantially faster than repeatedly
    # invoking PyNite's extrema helpers. Twenty-one points include member ends
    # and midspan and are sufficient for v0.1's linear/linearly distributed loads.
    sample_points = 21
    axial_values = fe_member.axial_array(sample_points, combo)[1]
    shear_y_values = fe_member.shear_array("Fy", sample_points, combo)[1]
    shear_z_values = fe_member.shear_array("Fz", sample_points, combo)[1]
    moment_y_values = fe_member.moment_array("My", sample_points, combo)[1]
    moment_z_values = fe_member.moment_array("Mz", sample_points, combo)[1]
    deflection_x = fe_member.deflection_array("dx", sample_points, combo)
    deflection_y = fe_member.deflection_array("dy", sample_points, combo)
    deflection_z = fe_member.deflection_array("dz", sample_points, combo)
    axial_n = _max_abs(axial_values)
    compression_n = max(0.0, -float(min(axial_values)))
    shear_y_n = _max_abs(shear_y_values)
    shear_z_n = _max_abs(shear_z_values)
    moment_y_nmm = _max_abs(moment_y_values)
    moment_z_nmm = _max_abs(moment_z_values)
    torque_nmm = _max_abs((fe_member.max_torque(combo), fe_member.min_torque(combo)))

    normal_stress = (
        axial_n / section.area_mm2
        + moment_y_nmm * section.extreme_z_mm / section.iy_mm4
        + moment_z_nmm * section.extreme_y_mm / section.iz_mm4
    )
    direct_shear = math.hypot(shear_y_n, shear_z_n) / section.area_mm2
    torsion_shear = torque_nmm * max(section.extreme_y_mm, section.extreme_z_mm) / section.torsion_j_mm4
    shear_stress = direct_shear + torsion_shear
    von_mises_mpa = math.sqrt(normal_stress**2 + 3 * shear_stress**2)
    strength_utilization = von_mises_mpa * model.limits.safety_factor / material.yield_strength_mpa

    euler_capacity_n = math.pi**2 * material.elastic_modulus_mpa * min(section.iy_mm4, section.iz_mm4) / length_mm**2
    buckling_utilization = compression_n * model.limits.safety_factor / euler_capacity_n
    utilization = max(strength_utilization, buckling_utilization)
    controlling_mode = "member_strength" if strength_utilization >= buckling_utilization else "member_buckling"
    member_deflections = [
        (math.sqrt(dx**2 + dy**2 + dz**2), x)
        for x, dx, dy, dz in zip(deflection_x[0], deflection_x[1], deflection_y[1], deflection_z[1], strict=True)
    ]
    max_member_deflection, max_member_deflection_x = max(member_deflections)

    return {
        "member": member.id,
        "case": combo,
        "length_mm": length_mm,
        "forces": {
            "axial_n": axial_n,
            "compression_n": compression_n,
            "shear_y_n": shear_y_n,
            "shear_z_n": shear_z_n,
            "moment_y_nmm": moment_y_nmm,
            "moment_z_nmm": moment_z_nmm,
            "torque_nmm": torque_nmm,
        },
        "von_mises_mpa": von_mises_mpa,
        "euler_capacity_n": euler_capacity_n,
        "strength_utilization": strength_utilization,
        "buckling_utilization": buckling_utilization,
        "max_deflection_mm": float(max_member_deflection),
        "max_deflection_x_mm": float(max_member_deflection_x),
        "utilization": utilization,
        "controlling_mode": controlling_mode,
    }


def _connection_result(
    solver: FEModel3D,
    member: Member,
    connection: Connection,
    end: str,
    combo: str,
    safety_factor: float,
) -> dict[str, Any]:
    fe_member = solver.members[member.id]
    x = 0.0 if end == "i" else fe_member.L()
    demand = {
        "fx_n": abs(float(fe_member.axial(x, combo))),
        "fy_n": abs(float(fe_member.shear("Fy", x, combo))),
        "fz_n": abs(float(fe_member.shear("Fz", x, combo))),
        "mx_nmm": abs(float(fe_member.torque(x, combo))),
        "my_nmm": abs(float(fe_member.moment("My", x, combo))),
        "mz_nmm": abs(float(fe_member.moment("Mz", x, combo))),
    }
    capacities = connection.capacities.model_dump()
    utilization_by_dof = {
        dof: demand[dof] * safety_factor / capacities[dof] for dof in DOF_NAMES
    }
    stiffness = connection.stiffness
    movement = {
        "dx_mm": demand["fx_n"] / stiffness.kx_n_per_mm,
        "dy_mm": demand["fy_n"] / stiffness.ky_n_per_mm,
        "dz_mm": demand["fz_n"] / stiffness.kz_n_per_mm,
        "rx_deg": math.degrees(demand["mx_nmm"] / stiffness.krx_nmm_per_rad),
        "ry_deg": math.degrees(demand["my_nmm"] / stiffness.kry_nmm_per_rad),
        "rz_deg": math.degrees(demand["mz_nmm"] / stiffness.krz_nmm_per_rad),
    }
    controlling_dof = max(utilization_by_dof, key=utilization_by_dof.get)
    node = member.node_i if end == "i" else member.node_j
    return {
        "id": f"{member.id}:{end}",
        "member": member.id,
        "node": node,
        "end": end,
        "connection": connection.id,
        "case": combo,
        "demand": demand,
        "movement": movement,
        "utilization_by_dof": utilization_by_dof,
        "utilization": utilization_by_dof[controlling_dof],
        "controlling_mode": f"connection_{controlling_dof}",
    }


def _node_displacements(solver: FEModel3D, combo: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for node in solver.nodes.values():
        dx = float(node.DX[combo])
        dy = float(node.DY[combo])
        dz = float(node.DZ[combo])
        rows.append(
            {
                "node": node.name,
                "dx_mm": dx,
                "dy_mm": dy,
                "dz_mm": dz,
                "magnitude_mm": math.sqrt(dx**2 + dy**2 + dz**2),
            }
        )
    return rows


def _support_reactions(solver: FEModel3D, combo: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for node in solver.nodes.values():
        if not any((node.support_DX, node.support_DY, node.support_DZ, node.support_RX, node.support_RY, node.support_RZ)):
            continue
        rows.append(
            {
                "node": node.name,
                "fx_n": float(node.RxnFX[combo]),
                "fy_n": float(node.RxnFY[combo]),
                "fz_n": float(node.RxnFZ[combo]),
                "mx_nmm": float(node.RxnMX[combo]),
                "my_nmm": float(node.RxnMY[combo]),
                "mz_nmm": float(node.RxnMZ[combo]),
            }
        )
    return rows


def _case_external_force(model: StructuralModel, case_id: str) -> tuple[float, float, float]:
    case = next(item for item in model.load_cases if item.id == case_id)
    fx = sum(load.fx_n for load in case.nodal_loads)
    fy = sum(load.fy_n for load in case.nodal_loads)
    fz = sum(load.fz_n for load in case.nodal_loads)
    node_map = {node.id: node for node in model.nodes}
    material_map = {item.id: item for item in model.materials}
    section_map = {item.id: item for item in model.sections}
    if case.include_self_weight:
        for member in model.members:
            a, b = node_map[member.node_i], node_map[member.node_j]
            member_length = _length((a.x_mm, a.y_mm, a.z_mm), (b.x_mm, b.y_mm, b.z_mm))
            fy -= (
                material_map[member.material].unit_weight_n_per_mm3
                * section_map[member.section].area_mm2
                * member_length
            )
    for load in case.member_distributed_loads:
        member = next(item for item in model.members if item.id == load.member)
        a, b = node_map[member.node_i], node_map[member.node_j]
        member_length = _length((a.x_mm, a.y_mm, a.z_mm), (b.x_mm, b.y_mm, b.z_mm))
        resultant = (load.start_n_per_mm + load.end_n_per_mm) * member_length / 2
        if load.direction.upper() == "FX":
            fx += resultant
        elif load.direction.upper() == "FY":
            fy += resultant
        elif load.direction.upper() == "FZ":
            fz += resultant
    return fx, fy, fz


def _recommendations(
    member_hotspots: list[dict[str, Any]],
    joint_hotspots: list[dict[str, Any]],
    max_deflection: dict[str, Any],
    limits: Any,
) -> list[str]:
    recommendations: list[str] = []
    if max_deflection["magnitude_mm"] > limits.max_deflection_mm:
        recommendations.append(
            f"Reduce the span or add support near {max_deflection['location']} to control deflection."
        )
    if member_hotspots and member_hotspots[0]["utilization"] > 1:
        hotspot = member_hotspots[0]
        if hotspot["controlling_mode"] == "member_buckling":
            recommendations.append(f"Brace or shorten compression member {hotspot['member']}.")
        else:
            recommendations.append(f"Increase section capacity or add a parallel load path at member {hotspot['member']}.")
    if joint_hotspots and joint_hotspots[0]["utilization"] > 1:
        hotspot = joint_hotspots[0]
        recommendations.append(
            f"Replace or reinforce connection {hotspot['connection']} at node {hotspot['node']} ({hotspot['controlling_mode']})."
        )
    if not recommendations:
        recommendations.append("No numerical limit is exceeded for the generated load cases and design inputs.")
    return recommendations


def analyze_model(model: StructuralModel) -> dict[str, Any]:
    started = time.perf_counter()
    solver = _build_solver(model)
    solver.analyze_linear(log=False, check_stability=True, check_statics=False, sparse=True)

    connection_map = {item.id: item for item in model.connections}
    case_results: list[dict[str, Any]] = []
    all_members: list[dict[str, Any]] = []
    all_joints: list[dict[str, Any]] = []

    for case in model.load_cases:
        member_rows = [_member_case_result(solver, member, model, case.id) for member in model.members]
        joint_rows: list[dict[str, Any]] = []
        for member in model.members:
            joint_rows.append(
                _connection_result(
                    solver,
                    member,
                    connection_map[member.connection_i],
                    "i",
                    case.id,
                    model.limits.safety_factor,
                )
            )
            joint_rows.append(
                _connection_result(
                    solver,
                    member,
                    connection_map[member.connection_j],
                    "j",
                    case.id,
                    model.limits.safety_factor,
                )
            )
        displacements = _node_displacements(solver, case.id)
        reactions = _support_reactions(solver, case.id)
        max_node_displacement = max(displacements, key=lambda item: item["magnitude_mm"])
        max_member_displacement = max(member_rows, key=lambda item: item["max_deflection_mm"])
        if max_member_displacement["max_deflection_mm"] > max_node_displacement["magnitude_mm"]:
            max_displacement = {
                "location_type": "member",
                "location": f"{max_member_displacement['member']}@{max_member_displacement['max_deflection_x_mm']:.1f}mm",
                "member": max_member_displacement["member"],
                "x_mm": max_member_displacement["max_deflection_x_mm"],
                "magnitude_mm": max_member_displacement["max_deflection_mm"],
            }
        else:
            max_displacement = max_node_displacement | {
                "location_type": "node",
                "location": max_node_displacement["node"],
            }
        min_vertical_reaction = min((row["fy_n"] for row in reactions), default=0.0)
        external = _case_external_force(model, case.id)
        reaction_sum = (
            sum(row["fx_n"] for row in reactions),
            sum(row["fy_n"] for row in reactions),
            sum(row["fz_n"] for row in reactions),
        )
        equilibrium_error = math.sqrt(sum((external[index] + reaction_sum[index]) ** 2 for index in range(3)))
        max_joint_translation = max(
            max(row["movement"][axis] for axis in ("dx_mm", "dy_mm", "dz_mm")) for row in joint_rows
        )
        max_joint_rotation = max(
            max(row["movement"][axis] for axis in ("rx_deg", "ry_deg", "rz_deg")) for row in joint_rows
        )
        case_failures = []
        if max(row["utilization"] for row in member_rows) > 1:
            case_failures.append("member_capacity")
        if max(row["utilization"] for row in joint_rows) > 1:
            case_failures.append("connection_capacity")
        if max_displacement["magnitude_mm"] > model.limits.max_deflection_mm:
            case_failures.append("deflection")
        connection_limits = {item.id: item for item in model.connections}
        translation_exceeded = any(
            max(row["movement"][axis] for axis in ("dx_mm", "dy_mm", "dz_mm"))
            > (connection_limits[row["connection"]].max_joint_translation_mm or model.limits.max_joint_translation_mm)
            for row in joint_rows
        )
        rotation_exceeded = any(
            max(row["movement"][axis] for axis in ("rx_deg", "ry_deg", "rz_deg"))
            > (connection_limits[row["connection"]].max_joint_rotation_deg or model.limits.max_joint_rotation_deg)
            for row in joint_rows
        )
        if translation_exceeded:
            case_failures.append("joint_translation")
        if rotation_exceeded:
            case_failures.append("joint_rotation")
        if min_vertical_reaction < -model.limits.equilibrium_tolerance_n:
            case_failures.append("support_uplift_or_tipping")
        if equilibrium_error > model.limits.equilibrium_tolerance_n:
            case_failures.append("force_equilibrium")
        case_results.append(
            {
                "id": case.id,
                "description": case.description,
                "failures": case_failures,
                "max_deflection": max_displacement,
                "max_joint_translation_mm": max_joint_translation,
                "max_joint_rotation_deg": max_joint_rotation,
                "min_vertical_reaction_n": min_vertical_reaction,
                "equilibrium_error_n": equilibrium_error,
                "node_displacements": displacements,
                "support_reactions": reactions,
            }
        )
        all_members.extend(member_rows)
        all_joints.extend(joint_rows)

    all_members.sort(key=lambda item: item["utilization"], reverse=True)
    all_joints.sort(key=lambda item: item["utilization"], reverse=True)
    max_deflection = max(
        (case["max_deflection"] | {"case": case["id"]} for case in case_results),
        key=lambda item: item["magnitude_mm"],
    )
    unknown_parameters = _unknown_parameters(model)
    failures = sorted({failure for case in case_results for failure in case["failures"]})
    status = "FAIL" if failures else ("UNVERIFIED" if unknown_parameters else "PASS")
    minimum_safety_factor = min(
        (
            model.limits.safety_factor / item["utilization"]
            for item in [*all_members, *all_joints]
            if item["utilization"] > 0
        ),
        default=math.inf,
    )
    report = {
        "schema_version": "1.0",
        "status": status,
        "model": model.metadata.model_dump(),
        "solver": {
            "name": "PyNiteFEA",
            "version": "3.0.0",
            "analysis": "3D linear elastic frame",
            "units": "mm-N-MPa",
            "runtime_seconds": time.perf_counter() - started,
        },
        "summary": {
            "failures": failures,
            "minimum_safety_factor": minimum_safety_factor,
            "max_deflection": max_deflection,
            "critical_member": all_members[0] if all_members else None,
            "critical_joint": all_joints[0] if all_joints else None,
        },
        "unknown_parameters": unknown_parameters,
        "limitations": [
            "Global joints are solved as rigid; supplied six-DOF stiffness is checked as a local demand/stiffness envelope.",
            "Connection capacities are scalar six-DOF envelopes and do not include interaction surfaces.",
            "Printed connector solid stress, creep, fatigue and layer anisotropy are outside v0.1.",
        ],
        "load_cases": case_results,
        "member_hotspots": all_members,
        "joint_hotspots": all_joints,
        "recommendations": _recommendations(all_members, all_joints, max_deflection, model.limits),
        "proof_load_plan": {
            "required": True,
            "factor": model.limits.proof_load_factor,
            "method": "Apply staged dead weights at distributed, center, front-edge and corner positions with nobody in the hazard zone.",
            "stages_percent": [25, 50, 100, model.limits.proof_load_factor * 100],
            "acceptance": {
                "visible_crack": False,
                "connector_slip_mm_max": model.limits.max_joint_translation_mm,
                "permanent_deformation_mm_max": 0.5,
                "bolt_looseness": False,
            },
        },
        "local_solid_analysis": local_solid_analysis_unavailable(),
    }
    return report
