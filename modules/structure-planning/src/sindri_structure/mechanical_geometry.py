from __future__ import annotations

import math
from typing import Any

import numpy as np
import trimesh
from build123d import Align, Axis, Box, Compound, Cylinder, RegularPolygon, Shape, Vector, extrude


def _centered_box(extents: tuple[float, float, float], center: tuple[float, float, float] = (0, 0, 0)) -> Shape:
    return Box(*extents, align=(Align.CENTER, Align.CENTER, Align.CENTER)).translate(center)


def _orient_from_z(shape: Shape, axis: int) -> Shape:
    if axis == 0:
        return shape.rotate(Axis.Y, 90)
    if axis == 1:
        return shape.rotate(Axis.X, -90)
    return shape


def _orient_from_z_signed(shape: Shape, axis: int, sign: float = 1) -> Shape:
    if axis == 0:
        return shape.rotate(Axis.Y, 90 if sign > 0 else -90)
    if axis == 1:
        return shape.rotate(Axis.X, -90 if sign > 0 else 90)
    return shape if sign > 0 else shape.rotate(Axis.X, 180)


def _axis_cylinder(radius: float, length: float, axis: int, center: tuple[float, float, float]) -> Shape:
    return _orient_from_z(Cylinder(radius, length, align=(Align.CENTER, Align.CENTER, Align.CENTER)), axis).translate(center)


def bolt_shape(parameters: dict[str, Any], axis: int = 2, sign: float = 1, origin: tuple[float, float, float] = (0, 0, 0)) -> Shape:
    diameter = float(parameters["diameter_mm"])
    length = float(parameters["length_mm"])
    head_diameter = float(parameters["head_diameter_mm"])
    head_height = float(parameters["head_height_mm"])
    socket_width = float(parameters.get("socket_width_mm", diameter * 0.8))
    socket_depth = float(parameters.get("socket_depth_mm", head_height * 0.5))
    shaft = Cylinder(diameter / 2, length, align=(Align.CENTER, Align.CENTER, Align.MAX))
    head = Cylinder(head_diameter / 2, head_height, align=(Align.CENTER, Align.CENTER, Align.MIN))
    socket = extrude(RegularPolygon(socket_width / 2, 6), socket_depth + 0.2).translate((0, 0, head_height - socket_depth))
    head -= socket
    return _orient_from_z_signed(Compound(children=[shaft, head]), axis, sign).translate(origin)


def t_nut_shape(parameters: dict[str, Any]) -> Shape:
    length = float(parameters.get("length_mm", parameters.get("envelope_mm", [16.5, 14, 5.5])[0]))
    width = float(parameters.get("width_mm", parameters.get("envelope_mm", [16.5, 14, 5.5])[1]))
    height = float(parameters.get("height_mm", parameters.get("envelope_mm", [16.5, 14, 5.5])[2]))
    neck_width = float(parameters.get("neck_width_mm", min(width, 7.8)))
    neck_height = float(parameters.get("neck_height_mm", min(2.0, height / 2)))
    thread_diameter = float(parameters.get("thread_diameter_mm", 6))
    base = _centered_box((length, width, height - neck_height), (0, 0, -(height + neck_height) / 2))
    neck = _centered_box((length, neck_width, neck_height), (0, 0, -neck_height / 2))
    nut = base.fuse(neck)
    nut -= Cylinder(thread_diameter / 2, height + 2, align=(Align.CENTER, Align.CENTER, Align.MAX)).translate((0, 0, 1))
    return nut


def profile_shape(parameters: dict[str, Any], length_mm: float, axis: int = 2, center: tuple[float, float, float] = (0, 0, 0)) -> Shape:
    width = float(parameters["width_mm"])
    depth = float(parameters.get("depth_mm", width))
    slot = float(parameters["slot_opening_mm"])
    bore = float(parameters["center_bore_diameter_mm"])
    wall = float(parameters.get("wall_thickness_mm", 1.5))
    web = float(parameters.get("web_thickness_mm", 1.0))
    hub_diameter = float(parameters.get("center_hub_diameter_mm", 10))
    half_width, half_depth = width / 2, depth / 2
    lip_span_x = (width - slot) / 2
    lip_span_y = (depth - slot) / 2
    parts: list[Shape] = []
    for y in (-half_depth + wall / 2, half_depth - wall / 2):
        for x in (-(slot / 2 + lip_span_x / 2), slot / 2 + lip_span_x / 2):
            parts.append(_centered_box((lip_span_x, wall, length_mm), (x, y, 0)))
    side_span = max(lip_span_y - wall, wall)
    for x in (-half_width + wall / 2, half_width - wall / 2):
        for y in (-(slot / 2 + side_span / 2), slot / 2 + side_span / 2):
            parts.append(_centered_box((wall, side_span, length_mm), (x, y, 0)))
    diagonal_length = math.sqrt(2) * (width / 2 + depth / 2) * 0.7333333333
    diagonal_offset = min(width, depth) * 0.1833333333
    for sign_x in (-1, 1):
        for sign_y in (-1, 1):
            angle = 45 if sign_x == sign_y else -45
            parts.append(
                _centered_box((diagonal_length, web, length_mm))
                .rotate(Axis.Z, angle)
                .translate((sign_x * diagonal_offset, sign_y * diagonal_offset, 0))
            )
    hub = Cylinder(hub_diameter / 2, length_mm, align=(Align.CENTER, Align.CENTER, Align.CENTER))
    hub -= Cylinder(bore / 2, length_mm + 2, align=(Align.CENTER, Align.CENTER, Align.CENTER))
    return _orient_from_z(Compound(children=[*parts, hub]), axis).translate(center)


def profile_shape_between(parameters: dict[str, Any], start: tuple[float, float, float], end: tuple[float, float, float]) -> Shape:
    direction = np.asarray(end, dtype=float) - np.asarray(start, dtype=float)
    length = float(np.linalg.norm(direction))
    if length <= 1e-9:
        raise ValueError("profile endpoints must be distinct")
    unit = direction / length
    shape = profile_shape(parameters, length)
    z_axis = np.asarray([0.0, 0.0, 1.0])
    rotation_axis = np.cross(z_axis, unit)
    rotation_norm = float(np.linalg.norm(rotation_axis))
    dot = float(np.clip(np.dot(z_axis, unit), -1.0, 1.0))
    if rotation_norm <= 1e-9:
        if dot < 0:
            shape = shape.rotate(Axis.X, 180)
    else:
        axis = Axis((0, 0, 0), Vector(*(rotation_axis / rotation_norm)))
        shape = shape.rotate(axis, math.degrees(math.acos(dot)))
    center = tuple((np.asarray(start, dtype=float) + np.asarray(end, dtype=float)) / 2)
    return shape.translate(center)


def fixed_asset_shape(kind: str, parameters: dict[str, Any]) -> Shape:
    if kind in {"corner-bracket", "panel-bracket"}:
        leg = float(parameters["leg_length_mm"])
        width = float(parameters["width_mm"])
        thickness = float(parameters["thickness_mm"])
        horizontal = _centered_box((leg, width, thickness), (leg / 2, 0, thickness / 2))
        vertical = _centered_box((thickness, width, leg), (thickness / 2, 0, leg / 2))
        hole = float(parameters.get("hole_diameter_mm", 0))
        if hole:
            offset = float(parameters.get("hole_center_offset_mm", leg / 2))
            horizontal -= Cylinder(hole / 2, thickness + 2, align=(Align.CENTER, Align.CENTER, Align.CENTER)).translate((offset, 0, thickness / 2))
            vertical_cutter = Cylinder(hole / 2, thickness + 2, align=(Align.CENTER, Align.CENTER, Align.CENTER)).rotate(Axis.Y, 90).translate((thickness / 2, 0, offset))
            vertical -= vertical_cutter
        tab_height = float(parameters.get("tab_height_mm", 0))
        tab_width = float(parameters.get("tab_width_mm", 0))
        if tab_height and tab_width:
            offset = float(parameters.get("hole_center_offset_mm", leg / 2))
            horizontal = horizontal.fuse(_centered_box((tab_width, min(width, tab_width), tab_height), (offset, 0, -tab_height / 2)))
            vertical = vertical.fuse(_centered_box((tab_height, min(width, tab_width), tab_width), (-tab_height / 2, 0, offset)))
        return Compound(children=[horizontal, vertical])
    if kind == "t-nut":
        return t_nut_shape(parameters)
    if kind == "bolt":
        return bolt_shape(parameters)
    if kind == "free-angle-bracket":
        plate_width = float(parameters.get("plate_width_mm", 30))
        plate_length = float(parameters.get("plate_length_mm", 38))
        thickness = float(parameters.get("thickness_mm", 5))
        pivot_diameter = float(parameters.get("pivot_diameter_mm", 8))
        first = _centered_box((plate_width, plate_length, thickness), (0, plate_length / 2, 0))
        second = _centered_box((plate_width, plate_length, thickness), (0, plate_length / 2, thickness + 1)).rotate(Axis.Z, float(parameters.get("preview_angle_deg", 25)))
        pivot = Cylinder(pivot_diameter / 2 + 3, thickness * 2 + 2, align=(Align.CENTER, Align.CENTER, Align.CENTER))
        pivot -= Cylinder(pivot_diameter / 2, thickness * 2 + 4, align=(Align.CENTER, Align.CENTER, Align.CENTER))
        return Compound(children=[first, second, pivot])
    if kind in {"leveling-foot", "compression-jack"}:
        stem = float(parameters["stem_diameter_mm"])
        length = float(parameters["adjustment_length_mm"])
        pad = float(parameters["pad_diameter_mm"])
        pad_thickness = float(parameters["pad_thickness_mm"])
        parts: list[Shape] = [
            Cylinder(stem / 2, length, align=(Align.CENTER, Align.CENTER, Align.MIN)),
            Cylinder(pad / 2, pad_thickness, align=(Align.CENTER, Align.CENTER, Align.MAX)),
        ]
        rubber_thickness = float(parameters.get("rubber_thickness_mm", 0))
        if rubber_thickness:
            rubber_diameter = float(parameters.get("rubber_diameter_mm", pad - 4))
            parts.append(
                Cylinder(rubber_diameter / 2, rubber_thickness, align=(Align.CENTER, Align.CENTER, Align.MAX))
                .translate((0, 0, -pad_thickness + rubber_thickness))
            )
        nut_height = float(parameters.get("nut_height_mm", 0))
        nut_across_flats = float(parameters.get("nut_across_flats_mm", 0))
        if nut_height and nut_across_flats:
            nut_radius = nut_across_flats / math.sqrt(3)
            nut = extrude(RegularPolygon(nut_radius, 6), nut_height)
            nut -= Cylinder(stem / 2, nut_height + 2, align=(Align.CENTER, Align.CENTER, Align.MIN)).translate((0, 0, -1))
            parts.append(nut.translate((0, 0, float(parameters.get("nut_position_mm", length - nut_height)))))
        return Compound(children=parts)
    if kind in {"wall-anchor-plate", "splice-plate"}:
        envelope = tuple(float(value) for value in parameters["envelope_mm"])
        lateral_offset = float(parameters.get("lateral_offset_mm", 0))
        plate_center = (0, lateral_offset, 0)
        plate_style = parameters.get("plate_style", "rectangular")
        if plate_style == "round-pad":
            plate = Cylinder(envelope[0] / 2, envelope[2], align=(Align.CENTER, Align.CENTER, Align.CENTER)).translate(plate_center)
        else:
            plate = _centered_box(envelope, plate_center)
        hole = float(parameters.get("hole_diameter_mm", 0))
        if hole:
            hole_spacing = float(parameters.get("hole_spacing_mm", envelope[0] * 0.625))
            for offset in (-hole_spacing / 2, hole_spacing / 2):
                plate -= _axis_cylinder(hole / 2, envelope[2] + 2, 2, (offset, lateral_offset, 0))
        parts: list[Shape] = [plate]
        standoff_length = float(parameters.get("standoff_length_mm", 0))
        if standoff_length:
            standoff_diameter = float(parameters.get("standoff_diameter_mm", max(hole + 4, 12)))
            standoff_offsets = parameters.get("standoff_offsets_mm")
            if standoff_offsets is None:
                hole_spacing = float(parameters.get("hole_spacing_mm", envelope[0] * 0.625))
                standoff_offsets = (-hole_spacing / 2, hole_spacing / 2)
            for offset in (float(value) for value in standoff_offsets):
                spacer = Cylinder(standoff_diameter / 2, standoff_length, align=(Align.CENTER, Align.CENTER, Align.MAX))
                if hole:
                    spacer -= Cylinder(hole / 2, standoff_length + 2, align=(Align.CENTER, Align.CENTER, Align.MAX)).translate((0, 0, 1))
                parts.append(spacer.translate((offset, lateral_offset, -envelope[2] / 2)))
        profile_plate_envelope = parameters.get("profile_plate_envelope_mm")
        if profile_plate_envelope:
            profile_plate_extents = tuple(float(value) for value in profile_plate_envelope)
            profile_plate_center_z = -envelope[2] / 2 - standoff_length - profile_plate_extents[2] / 2
            profile_plate = _centered_box(profile_plate_extents, (0, lateral_offset, profile_plate_center_z))
            profile_hole = float(parameters.get("profile_hole_diameter_mm", 0))
            profile_hole_spacing = float(parameters.get("profile_hole_spacing_mm", profile_plate_extents[0] * 0.375))
            if profile_hole:
                for offset in (-profile_hole_spacing / 2, profile_hole_spacing / 2):
                    profile_plate -= _axis_cylinder(profile_hole / 2, profile_plate_extents[2] + 2, 2, (offset, lateral_offset, profile_plate_center_z))
            parts.append(profile_plate)
            fastener_head_diameter = float(parameters.get("profile_fastener_head_diameter_mm", 0))
            fastener_head_height = float(parameters.get("profile_fastener_head_height_mm", 0))
            if fastener_head_diameter and fastener_head_height:
                fastener_face_z = profile_plate_center_z + profile_plate_extents[2] / 2
                for offset in (-profile_hole_spacing / 2, profile_hole_spacing / 2):
                    head = Cylinder(fastener_head_diameter / 2, fastener_head_height, align=(Align.CENTER, Align.CENTER, Align.MIN))
                    socket_width = float(parameters.get("profile_fastener_socket_width_mm", 5))
                    socket_depth = min(float(parameters.get("profile_fastener_socket_depth_mm", 3)), fastener_head_height)
                    socket = extrude(RegularPolygon(socket_width / 2, 6), socket_depth + 0.2).translate((0, 0, fastener_head_height - socket_depth))
                    parts.append((head - socket).translate((offset, lateral_offset, fastener_face_z)))
            side_ear_depth = float(parameters.get("profile_side_ear_depth_mm", 0))
            side_ear_thickness = float(parameters.get("profile_side_ear_thickness_mm", 0))
            if side_ear_depth and side_ear_thickness:
                profile_width = float(parameters.get("profile_width_mm", 30))
                ear_height = float(parameters.get("profile_side_ear_height_mm", profile_plate_extents[0]))
                ear_center_z = profile_plate_center_z - profile_plate_extents[2] / 2 - side_ear_depth / 2
                ear_center_y = profile_width / 2 + side_ear_thickness / 2
                side_fastener = parameters.get("profile_side_fastener")
                for sign in (-1, 1):
                    ear = _centered_box((ear_height, side_ear_thickness, side_ear_depth), (0, lateral_offset + sign * ear_center_y, ear_center_z))
                    if side_fastener:
                        ear -= _axis_cylinder(
                            float(side_fastener["diameter_mm"]) / 2,
                            side_ear_thickness + 2,
                            1,
                            (0, lateral_offset + sign * ear_center_y, ear_center_z),
                        )
                    parts.append(ear)
                    if side_fastener:
                        outer_face_y = lateral_offset + sign * (profile_width / 2 + side_ear_thickness)
                        parts.append(
                            bolt_shape(
                                side_fastener,
                                axis=1,
                                sign=sign,
                                origin=(0, outer_face_y, ear_center_z),
                            )
                        )
        if lateral_offset:
            bridge_width = float(parameters.get("bridge_width_mm", 30))
            bridge_thickness = float(parameters.get("bridge_thickness_mm", 3))
            profile_flange_width = float(parameters.get("profile_flange_width_mm", 30))
            profile_face_z = -envelope[2] / 2 - standoff_length
            direction = 1 if lateral_offset > 0 else -1
            bridge_length = abs(lateral_offset)
            bridge_center_y = lateral_offset / 2
            bridge_center_z = profile_face_z + bridge_thickness / 2
            parts.append(_centered_box((bridge_width, bridge_length, bridge_thickness), (0, bridge_center_y, bridge_center_z)))
            parts.append(_centered_box((bridge_width, profile_flange_width, bridge_thickness), (0, 0, bridge_center_z)))
            return_depth = max(-envelope[2] / 2 - (profile_face_z + bridge_thickness), bridge_thickness)
            parts.append(_centered_box((bridge_width, bridge_thickness, return_depth), (0, lateral_offset - direction * bridge_thickness / 2, -envelope[2] / 2 - return_depth / 2)))
        return Compound(children=parts)
    if kind == "panel-stock":
        return _centered_box(tuple(float(value) for value in parameters["preview_envelope_mm"]))
    if kind == "frame-system":
        profile = parameters["profile_preview"]
        post = profile_shape(profile, 180, 1, (0, 90, 0))
        rail = profile_shape(profile, 180, 0, (90, 30, 0))
        bracket = fixed_asset_shape("corner-bracket", parameters["bracket_preview"]).translate((0, 30, 0))
        return Compound(children=[post, rail, bracket])
    raise ValueError(f"unsupported mechanical geometry kind: {kind}")


def placed_asset_shape(kind: str, parameters: dict[str, Any], position_mm: list[float] | tuple[float, float, float], rotation_deg_xyz: list[float] | tuple[float, float, float]) -> Shape:
    shape = fixed_asset_shape(kind, parameters)
    rotation = tuple(float(value) for value in rotation_deg_xyz)
    for axis, angle in zip((Axis.X, Axis.Y, Axis.Z), rotation):
        if not math.isclose(angle, 0, abs_tol=1e-9):
            shape = shape.rotate(axis, angle)
    return shape.translate(tuple(float(value) for value in position_mm))


def _axis_vector(axis: int, sign: float = 1) -> np.ndarray:
    value = np.zeros(3)
    value[axis] = sign
    return value


def joint_shape(joint: dict[str, Any], parameters: dict[str, Any]) -> Shape:
    position = np.asarray(joint["position_mm"], dtype=float)
    rail_axis = int(joint["rail_axis"])
    support_axis = int(joint["support_axis"])
    normal_axis = int(joint["normal_axis"])
    rail_direction = _axis_vector(rail_axis, float(joint["rail_sign"]))
    support_direction = _axis_vector(support_axis, float(joint["support_sign"]))
    normal_direction = _axis_vector(normal_axis, float(joint["normal_sign"]))
    leg = float(parameters["leg_length_mm"])
    width = float(parameters["width_mm"])
    thickness = float(parameters["thickness_mm"])
    hole = float(parameters.get("hole_diameter_mm", 0))
    hole_offset = float(parameters.get("hole_center_offset_mm", leg / 2))

    def box_for(directions: list[tuple[np.ndarray, float]], center: np.ndarray) -> Shape:
        extents = np.zeros(3)
        for direction, size in directions:
            extents[int(np.argmax(np.abs(direction)))] = size
        return _centered_box(tuple(extents), tuple(center))

    profile_half = float(joint.get("profile_width_mm", 30)) / 2
    offset = normal_direction * 0
    first_center = position + rail_direction * (profile_half + leg / 2) + support_direction * (profile_half + thickness / 2) + offset
    second_center = position + support_direction * (profile_half + leg / 2) + rail_direction * (profile_half + thickness / 2) + offset
    first = box_for([(rail_direction, leg), (normal_direction, width), (support_direction, thickness)], first_center)
    second = box_for([(support_direction, leg), (normal_direction, width), (rail_direction, thickness)], second_center)
    if hole:
        first_hole_center = position + rail_direction * (profile_half + hole_offset) + support_direction * (profile_half + thickness / 2)
        second_hole_center = position + support_direction * (profile_half + hole_offset) + rail_direction * (profile_half + thickness / 2)
        first -= _axis_cylinder(hole / 2, thickness + 2, support_axis, tuple(first_hole_center))
        second -= _axis_cylinder(hole / 2, thickness + 2, rail_axis, tuple(second_hole_center))
    tab_height = float(parameters.get("tab_height_mm", 0))
    tab_width = float(parameters.get("tab_width_mm", 0))
    if tab_height and tab_width:
        first_tab_center = position + rail_direction * (profile_half + hole_offset) + support_direction * (profile_half - tab_height / 2)
        second_tab_center = position + support_direction * (profile_half + hole_offset) + rail_direction * (profile_half - tab_height / 2)
        first = first.fuse(box_for([(rail_direction, tab_width), (normal_direction, tab_width), (support_direction, tab_height)], first_tab_center))
        second = second.fuse(box_for([(support_direction, tab_width), (normal_direction, tab_width), (rail_direction, tab_height)], second_tab_center))
    return Compound(children=[first, second])


def joint_hardware_shapes(joint: dict[str, Any], corner_parameters: dict[str, Any], bolt_parameters: dict[str, Any], t_nut_parameters: dict[str, Any]) -> dict[str, list[Shape]]:
    position = np.asarray(joint["position_mm"], dtype=float)
    rail_axis = int(joint["rail_axis"])
    support_axis = int(joint["support_axis"])
    normal_axis = int(joint["normal_axis"])
    rail_direction = _axis_vector(rail_axis, float(joint["rail_sign"]))
    support_direction = _axis_vector(support_axis, float(joint["support_sign"]))
    normal_direction = _axis_vector(normal_axis, float(joint["normal_sign"]))
    profile_half = float(joint.get("profile_width_mm", 30)) / 2
    hole_offset = float(corner_parameters.get("hole_center_offset_mm", float(corner_parameters["leg_length_mm"]) / 2))
    thickness = float(corner_parameters["thickness_mm"])
    head_height = float(bolt_parameters["head_height_mm"])
    nut_height = float(t_nut_parameters.get("height_mm", t_nut_parameters.get("envelope_mm", [16.5, 14, 5.5])[2]))
    nut_length = float(t_nut_parameters.get("length_mm", t_nut_parameters.get("envelope_mm", [16.5, 14, 5.5])[0]))
    nut_width = float(t_nut_parameters.get("width_mm", t_nut_parameters.get("envelope_mm", [16.5, 14, 5.5])[1]))

    first_origin = position + rail_direction * (profile_half + hole_offset) + support_direction * (profile_half + thickness)
    second_origin = position + support_direction * (profile_half + hole_offset) + rail_direction * (profile_half + thickness)
    bolts = [
        bolt_shape(bolt_parameters, support_axis, float(joint["support_sign"]), tuple(first_origin)),
        bolt_shape(bolt_parameters, rail_axis, float(joint["rail_sign"]), tuple(second_origin)),
    ]

    def nut_for(member_axis: int, across_axis: int, bolt_axis: int, center: np.ndarray) -> Shape:
        extents = np.zeros(3)
        extents[member_axis] = nut_length
        extents[across_axis] = nut_width
        extents[bolt_axis] = nut_height
        body = _centered_box(tuple(extents), tuple(center))
        body -= _axis_cylinder(float(t_nut_parameters.get("thread_diameter_mm", 6)) / 2, nut_height + 2, bolt_axis, tuple(center))
        return body

    first_nut_center = position + rail_direction * (profile_half + hole_offset) + support_direction * (profile_half - nut_height / 2)
    second_nut_center = position + support_direction * (profile_half + hole_offset) + rail_direction * (profile_half - nut_height / 2)
    nuts = [
        nut_for(rail_axis, normal_axis, support_axis, first_nut_center),
        nut_for(support_axis, normal_axis, rail_axis, second_nut_center),
    ]
    return {"brackets": [joint_shape(joint, corner_parameters)], "bolts": bolts, "t_nuts": nuts}


def shape_to_mesh(shape: Shape, color: list[int], linear_tolerance_mm: float = 0.15, angular_tolerance_degrees: float = 3.0) -> trimesh.Trimesh:
    vertices, triangles = shape.tessellate(linear_tolerance_mm, math.radians(angular_tolerance_degrees))
    mesh = trimesh.Trimesh(
        vertices=np.asarray([[point.X, point.Y, point.Z] for point in vertices]),
        faces=np.asarray(triangles),
        process=False,
    )
    mesh.visual.face_colors = np.tile(color, (len(mesh.faces), 1))
    return mesh
