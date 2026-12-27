from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Literal

import numpy as np
import trimesh
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .artifacts import atomic_directory, write_json
from .mechanical_assets import DEFAULT_FRAME_SYSTEM, DEFAULT_PANEL, MechanicalLibrary
from .mechanical_geometry import joint_hardware_shapes, joint_shape, placed_asset_shape, profile_shape, profile_shape_between, shape_to_mesh


LEGACY_CORNER_GEOMETRY = {"leg_length_mm": 30, "width_mm": 28, "thickness_mm": 3, "hole_diameter_mm": 6.5, "hole_center_offset_mm": 15}
LEGACY_BOLT_GEOMETRY = {"diameter_mm": 8, "length_mm": 16, "head_diameter_mm": 13, "head_height_mm": 8, "socket_width_mm": 6, "socket_depth_mm": 4}
LEGACY_T_NUT_GEOMETRY = {"length_mm": 16, "width_mm": 14, "height_mm": 6, "neck_width_mm": 7.8, "neck_height_mm": 2, "thread_diameter_mm": 8}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FrameMetadata(StrictModel):
    name: str = Field(min_length=1)
    intended_use: str = Field(min_length=1)
    human_support: bool = False


class FrameEnvelope(StrictModel):
    width_mm: float = Field(gt=0)
    depth_mm: float = Field(gt=0)
    height_mm: float = Field(gt=0)


class Layout(StrictModel):
    bay_count: int = Field(default=1, ge=1, le=12)
    shelf_heights_mm: list[float] = Field(default_factory=list)
    back_panel: bool = True
    shelf_panels: bool = True
    side_panels: bool = False
    doors: bool = False


class MaterialSystem(StrictModel):
    frame_system_asset: str = DEFAULT_FRAME_SYSTEM
    panel_asset: str = DEFAULT_PANEL
    asset_overrides: dict[str, str] = Field(default_factory=dict)
    profile_id: str | None = None
    panel_id: str | None = None
    finish: str = "natural"


class Installation(StrictModel):
    adjustable_feet: bool = True
    ceiling_mount: bool = False
    ceiling_type: Literal["none", "concrete-slab", "suspended", "gypsum", "unknown"] = "none"
    wall_anchors: bool = True
    wall_plane: Literal["depth-min", "depth-max", "width-min", "width-max"] | None = None
    accessible_fastener_sides: list[Literal["front", "back", "left", "right", "top", "bottom"]] = Field(default_factory=lambda: ["front", "left", "right"])

    @model_validator(mode="after")
    def validate_ceiling(self) -> "Installation":
        if self.ceiling_mount and self.ceiling_type == "none":
            raise ValueError("ceiling_mount requires an explicit ceiling_type")
        return self


class Manufacturing(StrictModel):
    extrusion_stock_length_mm: float = Field(default=6000, gt=0)
    saw_kerf_mm: float = Field(default=3, ge=0)
    end_trim_mm: float = Field(default=1, ge=0)
    max_transport_length_mm: float = Field(default=2400, gt=0)
    sheet_width_mm: float = Field(default=1220, gt=0)
    sheet_length_mm: float = Field(default=2440, gt=0)


class MountingPoint(StrictModel):
    id: str
    position_mm: tuple[float, float, float]
    interface: str = "unspecified"


class Keepout(StrictModel):
    id: str
    center_mm: tuple[float, float, float]
    extents_mm: tuple[float, float, float]


class ExternalComponent(StrictModel):
    id: str
    kind: str
    quantity: int = Field(default=1, ge=1)
    envelope_mm: tuple[float, float, float]
    center_mm: tuple[float, float, float]
    mass_kg: float = Field(default=0, ge=0)
    purchasing_ref: str | None = None
    mounting_points: list[MountingPoint] = Field(default_factory=list)
    keepout_mm: tuple[float, float, float] | None = None


class FrameLoad(StrictModel):
    id: str
    position_mm: tuple[float, float, float]
    force_n: tuple[float, float, float]
    description: str = "declared service load"


class FrameRequest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    metadata: FrameMetadata
    envelope: FrameEnvelope
    layout: Layout = Field(default_factory=Layout)
    material_system: MaterialSystem = Field(default_factory=MaterialSystem)
    installation: Installation = Field(default_factory=Installation)
    manufacturing: Manufacturing = Field(default_factory=Manufacturing)
    external_components: list[ExternalComponent] = Field(default_factory=list)
    mounting_points: list[MountingPoint] = Field(default_factory=list)
    keepout_zones: list[Keepout] = Field(default_factory=list)
    loads: list[FrameLoad] = Field(default_factory=list)
    site_file: str | None = None

    @model_validator(mode="after")
    def validate_request(self) -> "FrameRequest":
        if self.metadata.human_support:
            raise ValueError("frame generation refuses human-support structures")
        if any(not 0 < value < self.envelope.height_mm for value in self.layout.shelf_heights_mm):
            raise ValueError("shelf heights must lie strictly inside the frame envelope")
        if len(set(self.layout.shelf_heights_mm)) != len(self.layout.shelf_heights_mm):
            raise ValueError("shelf heights must be unique")
        if "front" not in self.installation.accessible_fastener_sides:
            raise ValueError("v1 frame assembly requires front fastener access")
        return self


class ExplicitMember(StrictModel):
    id: str = Field(min_length=1)
    role: str = Field(min_length=1)
    asset_ref: str = Field(min_length=1)
    start_mm: tuple[float, float, float]
    end_mm: tuple[float, float, float]
    start_inset_mm: float = Field(default=0, ge=0)
    end_inset_mm: float = Field(default=0, ge=0)


class ExplicitPanel(StrictModel):
    id: str = Field(min_length=1)
    role: Literal["back-panel", "shelf-panel", "side-panel", "door-panel"]
    asset_ref: str = Field(min_length=1)
    center_mm: tuple[float, float, float]
    extents_mm: tuple[float, float, float]
    grain_direction: Literal["fixed", "free"] = "fixed"


class ExplicitJoint(StrictModel):
    id: str = Field(min_length=1)
    asset_ref: str = Field(min_length=1)
    member_ids: tuple[str, str]
    position_mm: tuple[float, float, float]
    rail_axis: int = Field(ge=0, le=2)
    support_axis: int = Field(ge=0, le=2)
    normal_axis: int = Field(ge=0, le=2)
    rail_sign: Literal[-1, 1]
    support_sign: Literal[-1, 1]
    normal_sign: Literal[-1, 1]
    accessible_side: Literal["front", "back", "left", "right", "top", "bottom"]
    bolt_asset_ref: str = Field(min_length=1)
    t_nut_asset_ref: str = Field(min_length=1)
    fastener_quantity: int = Field(ge=1)
    t_nut_quantity: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_axes(self) -> "ExplicitJoint":
        if len({self.rail_axis, self.support_axis, self.normal_axis}) != 3:
            raise ValueError("joint rail, support and normal axes must be distinct")
        return self


class ExplicitHardware(StrictModel):
    asset_ref: str = Field(min_length=1)
    quantity: int = Field(ge=1)
    reason: str = Field(min_length=1)


class ExplicitHardwareInstance(StrictModel):
    id: str = Field(min_length=1)
    asset_ref: str = Field(min_length=1)
    role: Literal["leveling-foot", "compression-jack", "wall-anchor", "brace-connector"]
    position_mm: tuple[float, float, float]
    rotation_deg_xyz: tuple[float, float, float] = (0, 0, 0)


class ExplicitAssemblyStep(StrictModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    depends_on: list[str] = Field(default_factory=list)
    member_ids: list[str] = Field(default_factory=list)
    joint_ids: list[str] = Field(default_factory=list)
    hardware_instance_ids: list[str] = Field(default_factory=list)


class ExplicitAssemblyRequest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    kind: Literal["explicit-asset-assembly"] = "explicit-asset-assembly"
    preset_ref: str = Field(min_length=1)
    metadata: FrameMetadata
    envelope: FrameEnvelope
    material_system: MaterialSystem = Field(default_factory=MaterialSystem)
    installation: Installation = Field(default_factory=Installation)
    manufacturing: Manufacturing = Field(default_factory=Manufacturing)
    members: list[ExplicitMember] = Field(min_length=1)
    panels: list[ExplicitPanel] = Field(default_factory=list)
    joints: list[ExplicitJoint] = Field(min_length=1)
    hardware: list[ExplicitHardware] = Field(default_factory=list)
    hardware_instances: list[ExplicitHardwareInstance] = Field(default_factory=list)
    external_components: list[ExternalComponent] = Field(default_factory=list)
    mounting_points: list[MountingPoint] = Field(default_factory=list)
    keepout_zones: list[Keepout] = Field(default_factory=list)
    loads: list[FrameLoad] = Field(default_factory=list)
    assembly_steps: list[ExplicitAssemblyStep] = Field(min_length=1)
    engineering_notes: list[str] = Field(default_factory=list)
    site_file: str | None = None

    @model_validator(mode="after")
    def validate_explicit_assembly(self) -> "ExplicitAssemblyRequest":
        if self.metadata.human_support:
            raise ValueError("explicit assembly refuses human-support structures")
        ids = [item.id for item in [*self.members, *self.panels]]
        if len(ids) != len(set(ids)):
            raise ValueError("member and panel ids must be unique")
        joint_ids = [item.id for item in self.joints]
        if len(joint_ids) != len(set(joint_ids)):
            raise ValueError("joint ids must be unique")
        member_ids = {item.id for item in self.members}
        hardware_refs = [item.asset_ref for item in self.hardware]
        if len(hardware_refs) != len(set(hardware_refs)):
            raise ValueError("explicit hardware must aggregate each exact Asset revision once")
        hardware_instance_ids = [item.id for item in self.hardware_instances]
        if len(hardware_instance_ids) != len(set(hardware_instance_ids)):
            raise ValueError("hardware instance ids must be unique")
        if set(hardware_instance_ids) & set(ids):
            raise ValueError("hardware instance ids must be distinct from member and panel ids")
        for joint in self.joints:
            if not set(joint.member_ids) <= member_ids:
                raise ValueError(f"joint {joint.id} references an unknown extrusion member")
        step_ids = {item.id for item in self.assembly_steps}
        for step in self.assembly_steps:
            if not set(step.depends_on) <= step_ids or step.id in step.depends_on:
                raise ValueError(f"assembly step {step.id} has an invalid dependency")
            if not set(step.member_ids) <= set(ids) or not set(step.joint_ids) <= set(joint_ids) or not set(step.hardware_instance_ids) <= set(hardware_instance_ids):
                raise ValueError(f"assembly step {step.id} references an unknown component")
        return self

    def frame_request(self) -> FrameRequest:
        return FrameRequest(
            metadata=self.metadata,
            envelope=self.envelope,
            layout=Layout(back_panel=any(item.role == "back-panel" for item in self.panels), shelf_panels=any(item.role == "shelf-panel" for item in self.panels)),
            material_system=self.material_system,
            installation=self.installation,
            manufacturing=self.manufacturing,
            external_components=self.external_components,
            mounting_points=self.mounting_points,
            keepout_zones=self.keepout_zones,
            loads=self.loads,
            site_file=self.site_file,
        )


class CatalogMetadata(StrictModel):
    name: str
    source: str
    verified: bool = False
    currency: str = "CNY"


class FrameMaterial(StrictModel):
    id: str
    elastic_modulus_mpa: float = Field(gt=0)
    shear_modulus_mpa: float = Field(gt=0)
    poisson_ratio: float = Field(gt=0, lt=0.5)
    unit_weight_n_per_mm3: float = Field(gt=0)
    yield_strength_mpa: float = Field(gt=0)
    source: str
    verified: bool = False


class FrameProfile(StrictModel):
    id: str
    standard_family: str
    series: str
    slot_width_mm: float = Field(gt=0)
    width_mm: float = Field(gt=0)
    depth_mm: float = Field(gt=0)
    area_mm2: float = Field(gt=0)
    iy_mm4: float = Field(gt=0)
    iz_mm4: float = Field(gt=0)
    torsion_j_mm4: float = Field(gt=0)
    mass_kg_per_m: float = Field(gt=0)
    cost_cny_per_m: float = Field(ge=0)
    stock_lengths_mm: list[float] = Field(min_length=1)
    material_id: str
    source: str
    verified: bool = False
    asset_ref: str | None = None
    geometry: dict[str, Any] = Field(default_factory=dict)


class PanelMaterial(StrictModel):
    id: str
    description: str
    thickness_mm: float = Field(gt=0)
    density_kg_per_m3: float = Field(gt=0)
    elastic_modulus_mpa: float = Field(gt=0)
    shear_modulus_mpa: float = Field(gt=0)
    poisson_ratio: float = Field(gt=0, lt=0.5)
    allowable_strength_mpa: float = Field(gt=0)
    cost_cny_per_sheet: float = Field(ge=0)
    sheet_sizes_mm: list[tuple[float, float]] = Field(min_length=1)
    structural_shear: bool = True
    source: str
    verified: bool = False
    asset_ref: str | None = None
    geometry: dict[str, Any] = Field(default_factory=dict)


class Hardware(StrictModel):
    id: str
    kind: Literal["corner-bracket", "t-nut-bolt", "t-nut", "bolt", "panel-fastener", "leveling-foot", "compression-jack", "wall-anchor", "splice-plate", "brace-connector"]
    description: str
    compatible_profile_ids: list[str] = Field(default_factory=list)
    compatible_slot_width_mm: float | None = Field(default=None, gt=0)
    unit_cost_cny: float = Field(ge=0)
    unit_mass_kg: float = Field(ge=0)
    source: str
    verified: bool = False
    asset_ref: str | None = None
    geometry: dict[str, Any] = Field(default_factory=dict)
    required_asset_refs: list[str] = Field(default_factory=list)


class FrameCatalog(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    metadata: CatalogMetadata
    materials: list[FrameMaterial]
    profiles: list[FrameProfile]
    panels: list[PanelMaterial]
    hardware: list[Hardware]

    @model_validator(mode="after")
    def validate_links(self) -> "FrameCatalog":
        material_ids = {item.id for item in self.materials}
        profile_ids = {item.id for item in self.profiles}
        if len(profile_ids) != len(self.profiles):
            raise ValueError("duplicate frame profile id")
        for profile in self.profiles:
            if profile.material_id not in material_ids:
                raise ValueError(f"profile {profile.id} references unknown material")
        for item in self.hardware:
            if not set(item.compatible_profile_ids) <= profile_ids:
                raise ValueError(f"hardware {item.id} references unknown profile")
        return self


def _read_document(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    return json.loads(raw) if path.suffix.lower() == ".json" else yaml.safe_load(raw)


def load_frame_request(path: Path) -> FrameRequest:
    return FrameRequest.model_validate(_read_document(path))


def load_explicit_assembly(path: Path) -> ExplicitAssemblyRequest:
    return ExplicitAssemblyRequest.model_validate(_read_document(path))


EXACT_ASSET_REF = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*@\d+\.\d+\.\d+$")


def _require_exact_ref(reference: str, label: str) -> None:
    if not EXACT_ASSET_REF.fullmatch(reference):
        raise ValueError(f"{label} must lock an exact immutable asset revision")


def _load_preset_lock(reference: str) -> tuple[dict[str, Any], dict[str, Any]]:
    _require_exact_ref(reference, "preset_ref")
    preset_id, revision = reference.rsplit("@", 1)
    relative = preset_id.removeprefix("sindri.").replace(".", "-")
    directory = Path(__file__).resolve().parents[4] / "assets" / "presets" / "sindri" / relative / revision
    metadata_path = directory / "preset.json"
    if not metadata_path.is_file():
        raise ValueError(f"preset is not available locally: {reference}")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if f"{metadata.get('preset_id')}@{metadata.get('revision')}" != reference:
        raise ValueError(f"preset identity mismatch: {reference}")
    policy_path = directory / metadata["policy"]
    policy = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    expected = next((item for item in metadata.get("files", []) if item.get("path") == metadata["policy"]), None)
    actual_hash = hashlib.sha256(policy_path.read_bytes()).hexdigest()
    if not expected or expected.get("bytes") != policy_path.stat().st_size or expected.get("sha256") != actual_hash:
        raise ValueError(f"preset policy hash changed: {reference}")
    return policy, {
        "schema_version": "1.0", "preset_ref": reference, "status": metadata["status"],
        "policy": f"assets/presets/sindri/{relative}/{revision}/{metadata['policy']}",
        "policy_bytes": policy_path.stat().st_size, "policy_sha256": actual_hash,
    }


def load_frame_catalog(path: Path) -> FrameCatalog:
    return FrameCatalog.model_validate(_read_document(path))


def _catalog_from_assets(request: FrameRequest, asset_root: Path | None = None) -> tuple[FrameCatalog, dict[str, Any], dict[str, dict[str, Any]]]:
    library = MechanicalLibrary(asset_root) if asset_root else MechanicalLibrary()
    assets, lock = library.resolve_frame_system(
        request.material_system.frame_system_asset,
        request.material_system.panel_asset,
        request.material_system.asset_overrides,
    )
    profile_asset = assets["profile"]
    profile_engineering = profile_asset["engineering_document"]
    profile_geometry = profile_asset["geometry_document"]["parameters"]
    profile_compatibility = profile_asset["compatibility_document"]
    material_id = f"{profile_asset['ref']}:material"
    material = FrameMaterial(
        id=material_id,
        elastic_modulus_mpa=profile_engineering["elastic_modulus_mpa"],
        shear_modulus_mpa=profile_engineering["shear_modulus_mpa"],
        poisson_ratio=profile_engineering["poisson_ratio"],
        unit_weight_n_per_mm3=0.0000265,
        yield_strength_mpa=profile_engineering["yield_strength_mpa"],
        source=profile_engineering["source"],
        verified=bool(profile_engineering.get("verified")),
    )
    profile = FrameProfile(
        id=profile_asset["ref"], standard_family=profile_compatibility["standard_family"], series=str(profile_compatibility["profile_series"]),
        slot_width_mm=profile_compatibility["slot_width_mm"], width_mm=profile_geometry["width_mm"], depth_mm=profile_geometry["depth_mm"],
        area_mm2=profile_engineering["area_mm2"], iy_mm4=profile_engineering["iy_mm4"], iz_mm4=profile_engineering["iz_mm4"], torsion_j_mm4=profile_engineering["torsion_j_mm4"],
        mass_kg_per_m=profile_engineering["mass_kg_per_m"], cost_cny_per_m=profile_engineering["cost_cny_per_m"], stock_lengths_mm=profile_engineering["stock_lengths_mm"],
        material_id=material_id, source=profile_engineering["source"], verified=bool(profile_engineering.get("verified")), asset_ref=profile_asset["ref"], geometry=profile_geometry,
    )
    panel_asset = assets["panel"]
    panel_engineering = panel_asset["engineering_document"]
    panel_geometry = panel_asset["geometry_document"]["parameters"]
    panel = PanelMaterial(
        id=panel_asset["ref"], description=panel_asset["description"], thickness_mm=panel_geometry["thickness_mm"], density_kg_per_m3=panel_engineering["density_kg_per_m3"],
        elastic_modulus_mpa=panel_engineering["elastic_modulus_mpa"], shear_modulus_mpa=panel_engineering["shear_modulus_mpa"], poisson_ratio=panel_engineering["poisson_ratio"],
        allowable_strength_mpa=panel_engineering["allowable_strength_mpa"], cost_cny_per_sheet=panel_engineering["cost_cny_per_sheet"], sheet_sizes_mm=panel_geometry["sheet_sizes_mm"],
        structural_shear=panel_engineering["structural_shear"], source=panel_engineering["source"], verified=bool(panel_engineering.get("verified")), asset_ref=panel_asset["ref"], geometry=panel_geometry,
    )
    kind_by_role = {
        "corner_bracket": "corner-bracket", "t_nut": "t-nut", "bolt": "bolt", "panel_fastener": "panel-fastener",
        "leveling_foot": "leveling-foot", "compression_jack": "compression-jack", "wall_anchor": "wall-anchor", "splice_plate": "splice-plate",
    }
    hardware = []
    for role, kind in kind_by_role.items():
        asset = assets[role]
        engineering = asset["engineering_document"]
        compatibility = asset["compatibility_document"]
        hardware.append(Hardware(
            id=asset["ref"], kind=kind, description=asset["description"], compatible_profile_ids=[profile.id],
            compatible_slot_width_mm=compatibility.get("slot_width_mm"), unit_cost_cny=engineering.get("unit_cost_cny", 0), unit_mass_kg=engineering.get("unit_mass_kg", 0),
            source=engineering["source"], verified=bool(engineering.get("verified")), asset_ref=asset["ref"], geometry=asset["geometry_document"]["parameters"],
            required_asset_refs=compatibility.get("requires", []),
        ))
    catalog = FrameCatalog(
        metadata=CatalogMetadata(name="Locked Sindri mechanical frame Assets", source="assets/mechanical/catalog.json", verified=all(item["status"] == "SOURCE_VERIFIED" for item in assets.values())),
        materials=[material], profiles=[profile], panels=[panel], hardware=hardware,
    )
    return catalog, lock, assets


def _hardware(catalog: FrameCatalog, kind: str, profile: FrameProfile) -> Hardware:
    matches = [item for item in catalog.hardware if item.kind == kind and profile.id in item.compatible_profile_ids]
    if not matches:
        raise ValueError(f"catalog has no {kind} compatible with {profile.id}")
    item = matches[0]
    if item.compatible_slot_width_mm is not None and not math.isclose(item.compatible_slot_width_mm, profile.slot_width_mm):
        raise ValueError(f"hardware {item.id} slot is incompatible with profile {profile.id}")
    return item


def _member(
    identifier: str,
    role: str,
    profile: FrameProfile,
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    start_inset_mm: float = 0,
    end_inset_mm: float = 0,
) -> dict[str, Any]:
    delta = [abs(b - a) for a, b in zip(start, end)]
    axis = delta.index(max(delta))
    node_span = math.dist(start, end)
    if start_inset_mm + end_inset_mm >= node_span:
        raise ValueError(f"member {identifier} end insets consume its node span")
    direction = [(b - a) / node_span for a, b in zip(start, end)]
    cut_start = tuple(start[index] + direction[index] * start_inset_mm for index in range(3))
    cut_end = tuple(end[index] - direction[index] * end_inset_mm for index in range(3))
    cut_length = math.dist(cut_start, cut_end)
    center = [(a + b) / 2 for a, b in zip(cut_start, cut_end)]
    axis_aligned = sum(not math.isclose(value, 0, abs_tol=1e-9) for value in direction) == 1
    if axis_aligned:
        extents = [profile.width_mm, profile.width_mm, profile.depth_mm]
        extents[axis] = cut_length
    else:
        bounds = profile_shape_between(profile.geometry, cut_start, cut_end).bounding_box()
        extents = [bounds.max.X - bounds.min.X, bounds.max.Y - bounds.min.Y, bounds.max.Z - bounds.min.Z]
    return {
        "id": identifier,
        "role": role,
        "profile_id": profile.id,
        "asset_ref": profile.asset_ref,
        "profile_series": profile.series,
        "length_mm": round(cut_length, 3),
        "cut_length_mm": round(cut_length, 3),
        "node_span_mm": round(node_span, 3),
        "end_insets_mm": [round(start_inset_mm, 3), round(end_inset_mm, 3)],
        "start": list(start),
        "end": list(end),
        "cut_start_mm": list(cut_start),
        "cut_end_mm": list(cut_end),
        "connection_mode": "between-faces" if start_inset_mm or end_inset_mm else "continuous-axis",
        "geometry": {"primitive": "asset-profile" if profile.asset_ref else "box", "center_mm": center, "extents_mm": extents, "axis": axis, "parameters": profile.geometry, "cut_start_mm": list(cut_start), "cut_end_mm": list(cut_end), "axis_aligned": axis_aligned},
    }


def _split_member(
    identifier: str,
    role: str,
    profile: FrameProfile,
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    maximum: float,
    start_inset_mm: float = 0,
    end_inset_mm: float = 0,
) -> tuple[list[dict[str, Any]], int]:
    length = math.dist(start, end)
    pieces = max(1, math.ceil(length / maximum))
    result = []
    for index in range(pieces):
        a = tuple(start[axis] + (end[axis] - start[axis]) * index / pieces for axis in range(3))
        b = tuple(start[axis] + (end[axis] - start[axis]) * (index + 1) / pieces for axis in range(3))
        suffix = f"-{index + 1}" if pieces > 1 else ""
        result.append(_member(
            f"{identifier}{suffix}", role, profile, a, b,
            start_inset_mm if index == 0 else 0,
            end_inset_mm if index == pieces - 1 else 0,
        ))
    return result, pieces - 1


def _panel(identifier: str, role: str, panel: PanelMaterial, center: tuple[float, float, float], extents: tuple[float, float, float], grain: Literal["fixed", "free"] = "fixed") -> dict[str, Any]:
    bounds = [[round(center[axis] - extents[axis] / 2, 3), round(center[axis] + extents[axis] / 2, 3)] for axis in range(3)]
    thickness_axis = min(range(3), key=lambda axis: extents[axis])
    return {
        "id": identifier,
        "role": role,
        "profile_id": panel.id,
        "asset_ref": panel.asset_ref,
        "profile_series": "birch-panel",
        "length_mm": round(max(extents), 3),
        "grain_direction": grain,
        "geometry": {"primitive": "box", "center_mm": list(center), "extents_mm": list(extents)},
        "bounds_mm": bounds,
        "reference_plane": {"axis": thickness_axis, "position_mm": round(center[thickness_axis], 3)},
        "cut_width_mm": round(extents[0] if role != "side-panel" else extents[2], 3),
        "cut_length_mm": round(extents[1] if role in {"back-panel", "side-panel", "door-panel"} else extents[2], 3),
        "thickness_mm": panel.thickness_mm,
    }


def _external_member(component: ExternalComponent) -> dict[str, Any]:
    role = "drive" if component.kind in {"motor", "actuator", "linear-actuator", "telescoping-member"} else "external-component"
    return {
        "id": component.id,
        "role": role,
        "profile_id": component.purchasing_ref or component.kind,
        "profile_series": "external",
        "length_mm": round(max(component.envelope_mm), 3),
        "geometry": {"primitive": "box", "center_mm": list(component.center_mm), "extents_mm": list(component.envelope_mm)},
        "mass_kg": component.mass_kg,
        "mounting_points": [item.model_dump() for item in component.mounting_points],
    }


def _vertical_rail_levels(height: float, shelf_heights: list[float], maximum_panel_length: float, profile_size: float) -> list[float]:
    lower, upper = profile_size / 2, height - profile_size / 2
    if upper <= lower:
        raise ValueError("frame height is smaller than the selected profile")
    boundaries = [lower, *sorted(shelf_heights), upper]
    levels = [lower]
    for start, end in zip(boundaries, boundaries[1:]):
        clear_span = end - start - profile_size
        if clear_span <= 0:
            raise ValueError("adjacent horizontal rails leave no clear panel opening")
        pieces = max(1, math.ceil(clear_span / maximum_panel_length))
        levels.extend(start + (end - start) * index / pieces for index in range(1, pieces))
        levels.append(end)
    return levels


def _vertical_panel_spans(height: float, shelf_heights: list[float], maximum_panel_length: float) -> list[tuple[float, float]]:
    """Compatibility helper for callers that need stock-limited vertical spans.

    Physical panel clearances are applied later from rail faces; this helper only
    partitions the nominal height at shelf levels and deterministic seam levels.
    """
    boundaries = [0.0, *sorted(value for value in shelf_heights if 0 < value < height), height]
    levels = [boundaries[0]]
    for start, end in zip(boundaries, boundaries[1:]):
        pieces = max(1, math.ceil((end - start) / maximum_panel_length))
        levels.extend(start + (end - start) * index / pieces for index in range(1, pieces + 1))
    return [(start, end) for start, end in zip(levels, levels[1:])]


def _build_components(request: FrameRequest, profile: FrameProfile, panel: PanelMaterial) -> tuple[list[dict[str, Any]], int]:
    width, depth, height = request.envelope.width_mm, request.envelope.depth_mm, request.envelope.height_mm
    if width <= 2 * profile.width_mm or depth <= 2 * profile.depth_mm or height <= profile.width_mm:
        raise ValueError("frame envelope is too small for the selected profile and face-to-face joints")
    half_width, half_depth = profile.width_mm / 2, profile.depth_mm / 2
    xs = [half_width + (width - profile.width_mm) * index / request.layout.bay_count for index in range(request.layout.bay_count + 1)]
    members: list[dict[str, Any]] = []
    splice_count = 0

    def add_split(identifier: str, role: str, start: tuple[float, float, float], end: tuple[float, float, float], start_inset: float = 0, end_inset: float = 0) -> None:
        nonlocal splice_count
        generated, splices = _split_member(identifier, role, profile, start, end, request.manufacturing.max_transport_length_mm, start_inset, end_inset)
        members.extend(generated)
        splice_count += splices

    for index, x in enumerate(xs):
        for z, side in ((half_depth, "front"), (depth - half_depth, "back")):
            add_split(f"upright-{side}-{index + 1}", "upright", (x, 0, z), (x, height, z))
    for level, y in (("bottom", half_width), ("top", height - half_width)):
        for bay, (x0, x1) in enumerate(zip(xs, xs[1:]), start=1):
            add_split(f"{level}-front-{bay}", "extrusion", (x0, y, half_depth), (x1, y, half_depth), half_width, half_width)
            add_split(f"{level}-back-{bay}", "extrusion", (x0, y, depth - half_depth), (x1, y, depth - half_depth), half_width, half_width)
        for index, x in enumerate(xs, start=1):
            add_split(f"{level}-depth-{index}", "extrusion", (x, y, half_depth), (x, y, depth - half_depth), half_depth, half_depth)
    all_vertical_levels = _vertical_rail_levels(height, request.layout.shelf_heights_mm, request.manufacturing.sheet_length_mm, profile.width_mm)
    panel_spans = list(zip(all_vertical_levels, all_vertical_levels[1:]))
    rail_levels = all_vertical_levels[1:-1]
    for level_index, y in enumerate(rail_levels, start=1):
        level_role = "extrusion" if y in request.layout.shelf_heights_mm else "panel-seam-rail"
        level_prefix = "shelf" if y in request.layout.shelf_heights_mm else "panel-seam"
        for bay, (x0, x1) in enumerate(zip(xs, xs[1:]), start=1):
            add_split(f"{level_prefix}-{level_index}-front-{bay}", level_role, (x0, y, half_depth), (x1, y, half_depth), half_width, half_width)
            add_split(f"{level_prefix}-{level_index}-back-{bay}", level_role, (x0, y, depth - half_depth), (x1, y, depth - half_depth), half_width, half_width)
        for index, x in enumerate(xs, start=1):
            add_split(f"{level_prefix}-{level_index}-depth-{index}", level_role, (x, y, half_depth), (x, y, depth - half_depth), half_depth, half_depth)

    opening_front = profile.depth_mm + (panel.thickness_mm if request.layout.doors else 0)
    opening_back = depth - profile.depth_mm - (panel.thickness_mm if request.layout.back_panel else 0)
    clear_depth = max(opening_back - opening_front, 1)
    for bay, (x0, x1) in enumerate(zip(xs, xs[1:]), start=1):
        opening_left = x0 + half_width + (panel.thickness_mm if request.layout.side_panels and bay == 1 else 0)
        opening_right = x1 - half_width - (panel.thickness_mm if request.layout.side_panels and bay == request.layout.bay_count else 0)
        clear_width = max(opening_right - opening_left, 1)
        cx = (opening_left + opening_right) / 2
        if request.layout.back_panel:
            for segment, (y0, y1) in enumerate(panel_spans, start=1):
                suffix = f"-{segment}" if len(panel_spans) > 1 else ""
                clear_height = y1 - y0 - profile.width_mm
                members.append(_panel(f"back-panel-{bay}{suffix}", "back-panel", panel, (cx, (y0 + y1) / 2, depth - profile.depth_mm - panel.thickness_mm / 2), (clear_width, clear_height, panel.thickness_mm)))
        if request.layout.doors:
            for segment, (y0, y1) in enumerate(panel_spans, start=1):
                suffix = f"-{segment}" if len(panel_spans) > 1 else ""
                clear_height = y1 - y0 - profile.width_mm
                members.append(_panel(f"door-panel-{bay}{suffix}", "door-panel", panel, (cx, (y0 + y1) / 2, profile.depth_mm + panel.thickness_mm / 2), (clear_width, clear_height, panel.thickness_mm)))
        if request.layout.shelf_panels:
            for level_index, y in enumerate(sorted(request.layout.shelf_heights_mm), start=1):
                members.append(_panel(f"shelf-panel-{level_index}-{bay}", "shelf-panel", panel, (cx, y + half_width + panel.thickness_mm / 2, (opening_front + opening_back) / 2), (clear_width, panel.thickness_mm, clear_depth), "free"))
    if request.layout.side_panels:
        for segment, (y0, y1) in enumerate(panel_spans, start=1):
            suffix = f"-{segment}" if len(panel_spans) > 1 else ""
            clear_height = y1 - y0 - profile.width_mm
            members.append(_panel(f"side-panel-left{suffix}", "side-panel", panel, (profile.width_mm + panel.thickness_mm / 2, (y0 + y1) / 2, (opening_front + opening_back) / 2), (panel.thickness_mm, clear_height, clear_depth)))
            members.append(_panel(f"side-panel-right{suffix}", "side-panel", panel, (width - profile.width_mm - panel.thickness_mm / 2, (y0 + y1) / 2, (opening_front + opening_back) / 2), (panel.thickness_mm, clear_height, clear_depth)))
    members.extend(_external_member(item) for item in request.external_components)
    return members, splice_count


def _member_axis(member: dict[str, Any]) -> int:
    delta = [abs(b - a) for a, b in zip(member["start"], member["end"])]
    return delta.index(max(delta))


def _component_bounds(member: dict[str, Any]) -> tuple[list[float], list[float]]:
    center = member["geometry"]["center_mm"]
    extents = member["geometry"]["extents_mm"]
    return (
        [center[axis] - extents[axis] / 2 for axis in range(3)],
        [center[axis] + extents[axis] / 2 for axis in range(3)],
    )


def _geometry_validation(
    members: list[dict[str, Any]],
    envelope: FrameEnvelope,
    placed_components: list[dict[str, Any]] | None = None,
    tolerance_mm: float = 0.01,
) -> dict[str, Any]:
    structural = [item for item in members if item["role"] not in {"drive", "external-component"}]
    bounds_by_id = {item["id"]: _component_bounds(item) for item in structural}
    placed_bounds: dict[str, tuple[list[float], list[float]]] = {}
    for item in placed_components or []:
        geometry = item["geometry"]
        bounds = placed_asset_shape(
            geometry["kind"], geometry["parameters"], geometry["position_mm"], geometry["rotation_deg_xyz"]
        ).bounding_box()
        placed_bounds[f"support:{item['id']}"] = (
            [bounds.min.X, bounds.min.Y, bounds.min.Z],
            [bounds.max.X, bounds.max.Y, bounds.max.Z],
        )
    all_bounds = {**bounds_by_id, **placed_bounds}
    envelope_minimum = [0.0, 0.0, 0.0]
    envelope_maximum = [envelope.width_mm, envelope.height_mm, envelope.depth_mm]
    overflow = []
    for component_id, (minimum, maximum) in all_bounds.items():
        exceeded = [
            max(envelope_minimum[axis] - minimum[axis], maximum[axis] - envelope_maximum[axis], 0)
            for axis in range(3)
        ]
        if any(value > tolerance_mm for value in exceeded):
            overflow.append({"component_id": component_id, "overflow_mm": [round(value, 3) for value in exceeded], "bounds_mm": [minimum, maximum]})
    overlaps = []
    for index, first in enumerate(structural):
        first_minimum, first_maximum = bounds_by_id[first["id"]]
        for second in structural[index + 1:]:
            second_minimum, second_maximum = bounds_by_id[second["id"]]
            overlap = [
                min(first_maximum[axis], second_maximum[axis]) - max(first_minimum[axis], second_minimum[axis])
                for axis in range(3)
            ]
            if "diagonal-brace" in {first["role"], second["role"]}:
                continue
            if all(value > tolerance_mm for value in overlap):
                overlaps.append({
                    "component_ids": [first["id"], second["id"]],
                    "overlap_extents_mm": [round(value, 3) for value in overlap],
                    "overlap_volume_mm3": round(math.prod(overlap), 3),
                })
    if all_bounds:
        actual_minimum = [min(bounds[0][axis] for bounds in all_bounds.values()) for axis in range(3)]
        actual_maximum = [max(bounds[1][axis] for bounds in all_bounds.values()) for axis in range(3)]
    else:
        actual_minimum = actual_maximum = [0.0, 0.0, 0.0]
    return {
        "schema_version": "1.0",
        "status": "PASS" if not overflow and not overlaps else "FAIL",
        "tolerance_mm": tolerance_mm,
        "declared_envelope_mm": {"minimum": envelope_minimum, "maximum": envelope_maximum},
        "actual_bounds_mm": {"minimum": [round(value, 3) for value in actual_minimum], "maximum": [round(value, 3) for value in actual_maximum]},
        "overflow": overflow,
        "overlaps": overlaps,
    }


def _dimension_lines(request: FrameRequest, members: list[dict[str, Any]], joints: list[dict[str, Any]], corner: Hardware, bolt: Hardware) -> dict[str, Any]:
    width, depth, height = request.envelope.width_mm, request.envelope.depth_mm, request.envelope.height_mm
    offset = max(90.0, min(width, depth, height) * 0.18)
    overall = [
        {"id": "overall-width", "kind": "overall", "axis": 0, "value_mm": width, "start_mm": [0, height + offset, 0], "end_mm": [width, height + offset, 0], "extension_lines": [[[0, height, 0], [0, height + offset, 0]], [[width, height, 0], [width, height + offset, 0]]]},
        {"id": "overall-height", "kind": "overall", "axis": 1, "value_mm": height, "start_mm": [-offset, 0, 0], "end_mm": [-offset, height, 0], "extension_lines": [[[0, 0, 0], [-offset, 0, 0]], [[0, height, 0], [-offset, height, 0]]]},
        {"id": "overall-depth", "kind": "overall", "axis": 2, "value_mm": depth, "start_mm": [-offset, height, 0], "end_mm": [-offset, height, depth], "extension_lines": [[[0, height, 0], [-offset, height, 0]], [[0, height, depth], [-offset, height, depth]]]},
    ]
    member_dimensions = [{
        "id": item["id"],
        "kind": "member-cut",
        "axis": item["geometry"]["axis"],
        "node_span_mm": item["node_span_mm"],
        "cut_length_mm": item["cut_length_mm"],
        "end_insets_mm": item["end_insets_mm"],
        "node_start_mm": item["start"],
        "node_end_mm": item["end"],
        "cut_start_mm": item["cut_start_mm"],
        "cut_end_mm": item["cut_end_mm"],
    } for item in members if item["geometry"]["primitive"] == "asset-profile"]
    hole_offset = float((corner.geometry or LEGACY_CORNER_GEOMETRY).get("hole_center_offset_mm", 15))
    bracket_thickness = float((corner.geometry or LEGACY_CORNER_GEOMETRY).get("thickness_mm", 3))
    head_height = float((bolt.geometry or LEGACY_BOLT_GEOMETRY)["head_height_mm"])
    shaft_length = float((bolt.geometry or LEGACY_BOLT_GEOMETRY)["length_mm"])
    joint_extensions = []
    for joint in joints:
        position = np.asarray(joint["position_mm"], dtype=float)
        rail_axis, support_axis = int(joint["rail_axis"]), int(joint["support_axis"])
        rail_direction = np.zeros(3); rail_direction[rail_axis] = float(joint["rail_sign"])
        support_direction = np.zeros(3); support_direction[support_axis] = float(joint["support_sign"])
        profile_half = float(joint["profile_width_mm"]) / 2
        first_origin = position + rail_direction * (profile_half + hole_offset) + support_direction * (profile_half + bracket_thickness)
        second_origin = position + support_direction * (profile_half + hole_offset) + rail_direction * (profile_half + bracket_thickness)
        joint_extensions.extend([
            {"id": f"{joint['id']}:bolt-axis-1", "kind": "joint-axis", "joint_id": joint["id"], "asset_ref": bolt.asset_ref, "start_mm": list(first_origin - support_direction * shaft_length), "end_mm": list(first_origin + support_direction * (head_height + 12))},
            {"id": f"{joint['id']}:bolt-axis-2", "kind": "joint-axis", "joint_id": joint["id"], "asset_ref": bolt.asset_ref, "start_mm": list(second_origin - rail_direction * shaft_length), "end_mm": list(second_origin + rail_direction * (head_height + 12))},
        ])
    panel_dimensions = [{
        "id": item["id"], "kind": "panel-cut", "cut_width_mm": item["cut_width_mm"], "cut_length_mm": item["cut_length_mm"],
        "thickness_mm": item["thickness_mm"], "bounds_mm": item["bounds_mm"], "reference_plane": item["reference_plane"],
    } for item in members if item["role"] in {"back-panel", "shelf-panel", "side-panel", "door-panel"}]
    return {"schema_version": "1.0", "units": "mm", "overall": overall, "members": member_dimensions, "panels": panel_dimensions, "joint_extensions": joint_extensions}


def _point_on_member(point: tuple[float, float, float], member: dict[str, Any], tolerance: float = 1e-6) -> bool:
    start, end = member["start"], member["end"]
    return all(min(a, b) - tolerance <= value <= max(a, b) + tolerance for value, a, b in zip(point, start, end)) and all(
        abs(value - a) <= tolerance for axis, (value, a, b) in enumerate(zip(point, start, end)) if axis != _member_axis(member)
    )


def _derive_joints(extrusions: list[dict[str, Any]], obstacles: list[dict[str, Any]], keepouts: list[Keepout], corner: Hardware, accessible_sides: list[str], profile: FrameProfile) -> tuple[list[dict[str, Any]], list[str]]:
    side_options = {0: [(-1, "left"), (1, "right")], 1: [(-1, "bottom"), (1, "top")], 2: [(-1, "front"), (1, "back")]}
    joints: list[dict[str, Any]] = []
    blockers: list[str] = []
    for rail in sorted((item for item in extrusions if item["role"] != "upright"), key=lambda item: item["id"]):
        rail_axis = _member_axis(rail)
        for endpoint_index, endpoint in enumerate((tuple(rail["start"]), tuple(rail["end"]))):
            candidates = [
                item for item in extrusions
                if item["id"] != rail["id"] and _member_axis(item) != rail_axis and _point_on_member(endpoint, item)
            ]
            candidates.sort(key=lambda item: (item["role"] != "upright", item["id"]))
            if not candidates:
                blockers.append(f"Extrusion endpoint {rail['id']}:{endpoint_index} has no perpendicular supporting member for a metal bracket.")
                continue
            support = candidates[0]
            support_axis = _member_axis(support)
            normal_axis = next(axis for axis in range(3) if axis not in {rail_axis, support_axis})
            normals = [(sign, side) for sign, side in side_options[normal_axis] if side in accessible_sides]
            if not normals:
                blockers.append(f"Extrusion endpoint {rail['id']}:{endpoint_index} has no declared accessible bracket face.")
                continue
            other = tuple(rail["end"] if endpoint_index == 0 else rail["start"])
            rail_sign = 1 if other[rail_axis] > endpoint[rail_axis] else -1
            support_center = (support["start"][support_axis] + support["end"][support_axis]) / 2
            support_sign = 1 if support_center >= endpoint[support_axis] else -1
            identifier = f"joint-{len(joints) + 1:03d}"
            selected = None
            for normal in normals:
                for candidate_support_sign in (support_sign, -support_sign):
                    candidate = {
                        "id": identifier, "connection_id": corner.id, "asset_ref": corner.asset_ref, "hardware_id": corner.id,
                        "position_mm": list(endpoint), "member_ids": [rail["id"], support["id"]],
                        "orientation": {"accessible_side": normal[1], "rail_axis": rail_axis, "support_axis": support_axis, "normal_axis": normal_axis},
                        "rail_axis": rail_axis, "support_axis": support_axis, "normal_axis": normal_axis, "rail_sign": rail_sign, "support_sign": candidate_support_sign, "normal_sign": normal[0],
                        "profile_width_mm": profile.width_mm,
                        "fastener_quantity": 2, "t_nut_quantity": 2, "accessibility": "ACCESSIBLE",
                        "standard_bracket_quantity": 1, "brace_bracket_quantity": 0, "brace_connection_id": None, "requires_printed_connector": False,
                    }
                    bounds = joint_shape(candidate, corner.geometry or LEGACY_CORNER_GEOMETRY).bounding_box()
                    minimum = [bounds.min.X, bounds.min.Y, bounds.min.Z]
                    maximum = [bounds.max.X, bounds.max.Y, bounds.max.Z]
                    obstacle_bounds = []
                    for obstacle in obstacles:
                        center, extents = obstacle["geometry"]["center_mm"], obstacle["geometry"]["extents_mm"]
                        obstacle_bounds.append(([center[axis] - extents[axis] / 2 for axis in range(3)], [center[axis] + extents[axis] / 2 for axis in range(3)]))
                    for keepout in keepouts:
                        obstacle_bounds.append(([keepout.center_mm[axis] - keepout.extents_mm[axis] / 2 for axis in range(3)], [keepout.center_mm[axis] + keepout.extents_mm[axis] / 2 for axis in range(3)]))
                    collides = any(all(maximum[axis] > low[axis] + 1e-6 and minimum[axis] < high[axis] - 1e-6 for axis in range(3)) for low, high in obstacle_bounds)
                    if not collides:
                        selected = candidate
                        break
                if selected:
                    break
            if selected is None:
                blockers.append(f"Extrusion endpoint {rail['id']}:{endpoint_index} has no bracket orientation clear of panels and keepout zones.")
            else:
                joints.append(selected)
    return joints, blockers


def _pack_bars(lengths: list[tuple[str, float]], stock: float, kerf: float, trim: float) -> dict[str, Any]:
    usable = stock - 2 * trim
    if usable <= 0:
        raise ValueError("extrusion stock length is consumed by end trims")
    bars: list[dict[str, Any]] = []
    for identifier, length in sorted(lengths, key=lambda item: (-item[1], item[0])):
        required = length + kerf
        if required > usable + 1e-6:
            raise ValueError(f"extrusion member {identifier} exceeds stock length")
        target = next((bar for bar in bars if bar["remaining_mm"] + 1e-6 >= required), None)
        if target is None:
            target = {"id": f"bar-{len(bars) + 1:03d}", "stock_length_mm": stock, "cuts": [], "remaining_mm": usable}
            bars.append(target)
        target["cuts"].append({"member_id": identifier, "length_mm": length, "kerf_mm": kerf})
        target["remaining_mm"] = round(target["remaining_mm"] - required, 3)
    for bar in bars:
        bar["used_mm"] = round(usable - bar["remaining_mm"], 3)
        bar["waste_mm"] = bar.pop("remaining_mm")
    total_usable = usable * len(bars)
    total_waste = sum(item["waste_mm"] for item in bars)
    return {"schema_version": "1.0", "stock_length_mm": stock, "kerf_mm": kerf, "end_trim_mm": trim, "bars": bars, "bar_count": len(bars), "utilization": round(1 - total_waste / total_usable, 6) if bars else 0}


def _pack_panels(panels: list[dict[str, Any]], sheet_width: float, sheet_length: float, kerf: float) -> dict[str, Any]:
    sheets: list[dict[str, Any]] = []
    ordered = sorted(panels, key=lambda item: (-item["cut_length_mm"] * item["cut_width_mm"], item["id"]))
    for panel in ordered:
        options = [(panel["cut_width_mm"], panel["cut_length_mm"], False)]
        if panel["grain_direction"] == "free" and not math.isclose(panel["cut_width_mm"], panel["cut_length_mm"]):
            options.append((panel["cut_length_mm"], panel["cut_width_mm"], True))
        placed = False
        for sheet in sheets:
            for width, length, rotated in options:
                for shelf in sheet["shelves"]:
                    if length <= shelf["height_mm"] + 1e-6 and shelf["cursor_x_mm"] + width <= sheet_width + 1e-6:
                        sheet["placements"].append({"panel_id": panel["id"], "x_mm": shelf["cursor_x_mm"], "y_mm": shelf["y_mm"], "width_mm": width, "length_mm": length, "rotated": rotated})
                        shelf["cursor_x_mm"] = round(shelf["cursor_x_mm"] + width + kerf, 3)
                        placed = True
                        break
                if placed:
                    break
                used_y = max((item["y_mm"] + item["height_mm"] + kerf for item in sheet["shelves"]), default=0)
                if width <= sheet_width + 1e-6 and used_y + length <= sheet_length + 1e-6:
                    shelf = {"y_mm": used_y, "height_mm": length, "cursor_x_mm": width + kerf}
                    sheet["shelves"].append(shelf)
                    sheet["placements"].append({"panel_id": panel["id"], "x_mm": 0, "y_mm": used_y, "width_mm": width, "length_mm": length, "rotated": rotated})
                    placed = True
                    break
            if placed:
                break
        if not placed:
            fit = next(((width, length, rotated) for width, length, rotated in options if width <= sheet_width + 1e-6 and length <= sheet_length + 1e-6), None)
            if fit is None:
                raise ValueError(f"panel {panel['id']} exceeds the configured sheet size")
            width, length, rotated = fit
            sheets.append({"id": f"sheet-{len(sheets) + 1:03d}", "width_mm": sheet_width, "length_mm": sheet_length, "shelves": [{"y_mm": 0, "height_mm": length, "cursor_x_mm": width + kerf}], "placements": [{"panel_id": panel["id"], "x_mm": 0, "y_mm": 0, "width_mm": width, "length_mm": length, "rotated": rotated}]})
    total_area = sheet_width * sheet_length * len(sheets)
    used_area = sum(item["width_mm"] * item["length_mm"] for sheet in sheets for item in sheet["placements"])
    for sheet in sheets:
        sheet.pop("shelves")
    return {"schema_version": "1.0", "sheet_size_mm": [sheet_width, sheet_length], "kerf_mm": kerf, "sheet_count": len(sheets), "utilization": round(used_area / total_area, 6) if sheets else 0, "sheets": sheets}


def _panel_svg(layout: dict[str, Any]) -> str:
    width, length = layout["sheet_size_mm"]
    scale = 700 / max(width, length)
    gap = 28
    canvas_width = int(width * scale + 2 * gap)
    canvas_height = int(len(layout["sheets"]) * (length * scale + gap) + gap)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{canvas_width}" height="{canvas_height}" viewBox="0 0 {canvas_width} {canvas_height}">', '<rect width="100%" height="100%" fill="#0e120f"/>']
    for index, sheet in enumerate(layout["sheets"]):
        ox, oy = gap, gap + index * (length * scale + gap)
        parts.append(f'<rect x="{ox}" y="{oy}" width="{width * scale:.2f}" height="{length * scale:.2f}" fill="#20251f" stroke="#b7ff63"/>')
        for item in sheet["placements"]:
            x, y = ox + item["x_mm"] * scale, oy + item["y_mm"] * scale
            w, h = item["width_mm"] * scale, item["length_mm"] * scale
            parts.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="#9a6f4a" stroke="#eee"/>')
            parts.append(f'<text x="{x + 4:.2f}" y="{y + 14:.2f}" fill="#fff" font-size="10">{item["panel_id"]}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _placed_hardware_geometry_kind(hardware: Hardware) -> str:
    return {"wall-anchor": "wall-anchor-plate", "brace-connector": "free-angle-bracket"}.get(hardware.kind, hardware.kind)


def _hardware_instance(item: ExplicitHardwareInstance, hardware: Hardware) -> dict[str, Any]:
    return {
        "id": item.id,
        "role": item.role,
        "kind": "hardware-instance",
        "asset_ref": item.asset_ref,
        "profile_series": "hardware",
        "position_mm": list(item.position_mm),
        "rotation_deg_xyz": list(item.rotation_deg_xyz),
        "geometry": {
            "primitive": "asset-fixed",
            "kind": _placed_hardware_geometry_kind(hardware),
            "parameters": hardware.geometry,
            "position_mm": list(item.position_mm),
            "rotation_deg_xyz": list(item.rotation_deg_xyz),
        },
    }


def _rotate_vector_xyz(vector: tuple[float, float, float], rotation_deg_xyz: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = vector
    for axis, angle_deg in enumerate(rotation_deg_xyz):
        angle = math.radians(angle_deg)
        cosine, sine = math.cos(angle), math.sin(angle)
        if axis == 0:
            y, z = y * cosine - z * sine, y * sine + z * cosine
        elif axis == 1:
            x, z = x * cosine + z * sine, -x * sine + z * cosine
        else:
            x, y = x * cosine - y * sine, x * sine + y * cosine
    return x, y, z


def _validate_wall_anchor_instance(request: FrameRequest, item: ExplicitHardwareInstance, hardware: Hardware) -> None:
    plane = request.installation.wall_plane
    if item.role != "wall-anchor" or plane is None:
        return
    axis, boundary, inward = {
        "depth-min": (2, 0.0, (0.0, 0.0, 1.0)),
        "depth-max": (2, request.envelope.depth_mm, (0.0, 0.0, -1.0)),
        "width-min": (0, 0.0, (1.0, 0.0, 0.0)),
        "width-max": (0, request.envelope.width_mm, (-1.0, 0.0, 0.0)),
    }[plane]
    envelope = tuple(float(value) for value in (hardware.geometry or {}).get("envelope_mm", ()))
    if len(envelope) != 3:
        raise ValueError(f"wall anchor {item.id} has no plate envelope for wall-plane validation")
    target = boundary + inward[axis] * envelope[2] / 2
    if not math.isclose(item.position_mm[axis], target, abs_tol=0.01):
        raise ValueError(f"wall anchor {item.id} is not placed on declared wall plane {plane}")
    standoff_direction = _rotate_vector_xyz((0.0, 0.0, -1.0), item.rotation_deg_xyz)
    if sum(standoff_direction[index] * inward[index] for index in range(3)) < 0.999:
        raise ValueError(f"wall anchor {item.id} standoff points away from declared wall plane {plane}")


def _scene(members: list[dict[str, Any]], joints: list[dict[str, Any]], hardware_instances: list[dict[str, Any]], corner: Hardware, bolt: Hardware, t_nut: Hardware) -> trimesh.Scene:
    colors = {"extrusion": [178, 182, 185, 255], "panel": [167, 119, 74, 235], "drive": [217, 151, 67, 255], "external": [72, 181, 198, 255]}
    scene = trimesh.Scene()
    for member in members:
        geometry = member["geometry"]
        if geometry["primitive"] == "asset-profile":
            shape = (
                profile_shape(geometry["parameters"], member["length_mm"], geometry["axis"], tuple(geometry["center_mm"]))
                if geometry.get("axis_aligned", True)
                else profile_shape_between(geometry["parameters"], tuple(geometry["cut_start_mm"]), tuple(geometry["cut_end_mm"]))
            )
            mesh = shape_to_mesh(shape, colors["extrusion"])
        else:
            mesh = trimesh.creation.box(extents=geometry["extents_mm"])
            mesh.apply_translation(geometry["center_mm"])
        if member["role"] in {"back-panel", "shelf-panel", "side-panel", "door-panel"}:
            color = colors["panel"]
        elif member["role"] == "drive":
            color = colors["drive"]
        elif member["profile_series"] == "external":
            color = colors["external"]
        else:
            color = colors["extrusion"]
        mesh.visual.face_colors = np.tile(color, (len(mesh.faces), 1))
        scene.add_geometry(mesh, node_name=f"member:{member['id']}", geom_name=f"member:{member['id']}")
    for joint in joints:
        shapes = joint_hardware_shapes(joint, corner.geometry or LEGACY_CORNER_GEOMETRY, bolt.geometry or LEGACY_BOLT_GEOMETRY, t_nut.geometry or LEGACY_T_NUT_GEOMETRY)
        mesh = shape_to_mesh(shapes["brackets"][0], [116, 120, 123, 255])
        scene.add_geometry(mesh, node_name=f"joint:{joint['id']}", geom_name=f"joint:{joint['id']}")
        for index, shape in enumerate(shapes["bolts"], start=1):
            mesh = shape_to_mesh(shape, [57, 61, 65, 255])
            scene.add_geometry(mesh, node_name=f"joint:{joint['id']}:bolt-{index}", geom_name=f"joint:{joint['id']}:bolt-{index}")
        for index, shape in enumerate(shapes["t_nuts"], start=1):
            mesh = shape_to_mesh(shape, [76, 80, 84, 255])
            scene.add_geometry(mesh, node_name=f"joint:{joint['id']}:t-nut-{index}", geom_name=f"joint:{joint['id']}:t-nut-{index}")
    for item in hardware_instances:
        geometry = item["geometry"]
        shape = placed_asset_shape(geometry["kind"], geometry["parameters"], geometry["position_mm"], geometry["rotation_deg_xyz"])
        color = [168, 174, 178, 255] if item["role"] == "wall-anchor" else [116, 122, 126, 255] if item["role"] == "brace-connector" else [92, 98, 102, 255]
        mesh = shape_to_mesh(shape, color)
        scene.add_geometry(mesh, node_name=f"support:{item['id']}", geom_name=f"support:{item['id']}")
    return scene


def _write_step(members: list[dict[str, Any]], joints: list[dict[str, Any]], hardware_instances: list[dict[str, Any]], corner: Hardware, bolt: Hardware, t_nut: Hardware, target: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "sindri_structure.step_export", str(target)],
        input=json.dumps({"members": members, "joints": joints, "hardware_instances": hardware_instances, "corner_parameters": corner.geometry or LEGACY_CORNER_GEOMETRY, "bolt_parameters": bolt.geometry or LEGACY_BOLT_GEOMETRY, "t_nut_parameters": t_nut.geometry or LEGACY_T_NUT_GEOMETRY}, ensure_ascii=False),
        text=True,
        check=True,
    )


def _fem_input(
    request: FrameRequest,
    catalog: FrameCatalog,
    profile: FrameProfile,
    panel: PanelMaterial,
    members: list[dict[str, Any]],
    joints: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    material = next(item for item in catalog.materials if item.id == profile.material_id)
    structural = [item for item in members if item["profile_id"] == profile.id]
    coordinates: dict[tuple[float, float, float], str] = {}
    for member in structural:
        for point in (tuple(member["start"]), tuple(member["end"])):
            if point not in coordinates:
                coordinates[point] = f"N{len(coordinates) + 1:04d}"

    def point_on_structure(point: tuple[float, float, float]) -> bool:
        for member in structural:
            start, end = tuple(member["start"]), tuple(member["end"])
            vector = tuple(end[index] - start[index] for index in range(3))
            length_squared = sum(value * value for value in vector)
            if length_squared <= 1e-9:
                continue
            offset = tuple(point[index] - start[index] for index in range(3))
            parameter = sum(offset[index] * vector[index] for index in range(3)) / length_squared
            projection = tuple(start[index] + parameter * vector[index] for index in range(3))
            if -1e-9 <= parameter <= 1 + 1e-9 and math.dist(point, projection) <= 1e-6:
                return True
        return False

    for load in request.loads:
        point = tuple(load.position_mm)
        if point_on_structure(point) and point not in coordinates:
            coordinates[point] = f"N{len(coordinates) + 1:04d}"
    declared_supports: dict[tuple[float, float, float], dict[str, bool]] = {}
    for mounting_point in request.mounting_points:
        support = {
            "wall-anchor-fixed": {axis: True for axis in ("dx", "dy", "dz", "rx", "ry", "rz")},
            "wall-anchor-translation": {"dx": True, "dy": True, "dz": True, "rx": False, "ry": False, "rz": False},
            "leveling-foot-translation": {"dx": True, "dy": True, "dz": True, "rx": False, "ry": False, "rz": False},
            "compression-jack-vertical": {"dx": False, "dy": True, "dz": False, "rx": False, "ry": False, "rz": False},
        }.get(mounting_point.interface)
        if support is None:
            continue
        point = tuple(mounting_point.position_mm)
        if not point_on_structure(point):
            raise ValueError(f"support {mounting_point.id} is not located on an extrusion centerline")
        if point not in coordinates:
            coordinates[point] = f"N{len(coordinates) + 1:04d}"
        declared_supports[point] = support
    nodes = []
    for point, identifier in coordinates.items():
        support = None
        if math.isclose(point[1], 0, abs_tol=1e-9):
            support = {axis: True for axis in ("dx", "dy", "dz", "rx", "ry", "rz")}
        elif point in declared_supports:
            support = declared_supports[point]
        nodes.append({"id": identifier, "x_mm": point[0], "y_mm": point[1], "z_mm": point[2], **({"support": support} if support else {})})
    joint_multiplicity: Counter[tuple[str, tuple[float, float, float]]] = Counter()
    for joint in joints or []:
        point = tuple(joint["position_mm"])
        for member_id in joint["member_ids"]:
            joint_multiplicity[(member_id, point)] += 1

    fem_members = []
    used_corner_multiplicities: set[int] = set()
    all_points = list(coordinates)
    for item in structural:
        start, end = tuple(item["start"]), tuple(item["end"])
        vector = tuple(end[index] - start[index] for index in range(3))
        length_squared = sum(value * value for value in vector)
        points = []
        for point in all_points:
            offset = tuple(point[index] - start[index] for index in range(3))
            parameter = sum(offset[index] * vector[index] for index in range(3)) / length_squared
            projection = tuple(start[index] + parameter * vector[index] for index in range(3))
            if -1e-9 <= parameter <= 1 + 1e-9 and math.dist(point, projection) <= 1e-6:
                points.append((parameter, point))
        points.sort()
        for index, ((_, point_i), (_, point_j)) in enumerate(zip(points, points[1:]), start=1):
            if math.dist(point_i, point_j) <= 1e-6:
                continue
            identifier = item["id"] if len(points) == 2 else f"{item['id']}-fem-{index}"
            def endpoint_connection(point: tuple[float, float, float]) -> str:
                if point not in {start, end}:
                    return "continuous-extrusion"
                if item["role"] == "diagonal-brace":
                    return "free-angle-bracket"
                multiplier = max(1, joint_multiplicity[(item["id"], point)])
                used_corner_multiplicities.add(multiplier)
                return f"catalogued-corner-x{multiplier}"

            connection_i = endpoint_connection(point_i)
            connection_j = endpoint_connection(point_j)
            fem_members.append({"id": identifier, "node_i": coordinates[point_i], "node_j": coordinates[point_j], "material": material.id, "section": profile.id, "connection_i": connection_i, "connection_j": connection_j})
    panel_material_id = f"{panel.id}-equivalent"
    panel_section_id = f"{panel.id}-shear-strip"
    if panel.structural_shear:
        back_panels = [item for item in members if item["role"] == "back-panel"]
        for item in back_panels:
            center = item["geometry"]["center_mm"]
            width, height, _ = item["geometry"]["extents_mm"]
            z = request.envelope.depth_mm
            start = (center[0] - width / 2, center[1] - height / 2, z)
            end = (center[0] + width / 2, center[1] + height / 2, z)
            resolved = []
            for point in (start, end):
                nearest = min(coordinates, key=lambda candidate: math.dist(candidate, point))
                if math.dist(nearest, point) > profile.width_mm:
                    raise ValueError(f"back panel {item['id']} has no compatible frame corner for FEM coupling")
                resolved.append(nearest)
            fem_members.append({"id": f"shear-{item['id']}", "node_i": coordinates[resolved[0]], "node_j": coordinates[resolved[1]], "material": panel_material_id, "section": panel_section_id, "connection_i": "panel-fastener-envelope", "connection_j": "panel-fastener-envelope"})
    nodal_loads = []
    for load in request.loads:
        nearest = min(coordinates, key=lambda point: math.dist(point, load.position_mm))
        nodal_loads.append({"node": coordinates[nearest], "fx_n": load.force_n[0], "fy_n": load.force_n[1], "fz_n": load.force_n[2], "source_system": load.id})
    loads = [{"id": "declared-loads", "description": "Loads declared by the normalized frame request", "include_self_weight": True, "nodal_loads": nodal_loads}]
    if not request.loads:
        top_node = coordinates[min(coordinates, key=lambda point: abs(point[1] - request.envelope.height_mm))]
        loads = [{"id": "self-weight", "description": "Self weight only; service loads were not supplied", "include_self_weight": True, "nodal_loads": [{"node": top_node, "fy_n": -0.001, "source_system": "minimum-nonzero-placeholder"}]}]
    corner_connections = [
        {
            "id": f"catalogued-corner-x{multiplier}",
            "capacities": {
                axis: multiplier * (3000 if axis.startswith("f") else 150000)
                for axis in ("fx_n", "fy_n", "fz_n", "mx_nmm", "my_nmm", "mz_nmm")
            },
            "stiffness": {
                "kx_n_per_mm": multiplier * 20000,
                "ky_n_per_mm": multiplier * 20000,
                "kz_n_per_mm": multiplier * 20000,
                "krx_nmm_per_rad": multiplier * 500000,
                "kry_nmm_per_rad": multiplier * 500000,
                "krz_nmm_per_rad": multiplier * 500000,
            },
            "source": f"{multiplier} parallel locked corner-bracket Asset instance(s); supplier-neutral stiffness envelope, verify physically.",
            "verified": False,
        }
        for multiplier in sorted(used_corner_multiplicities)
    ]
    free_angle_connections = [{"id": "free-angle-bracket", "capacities": {axis: 500 if axis.startswith("f") else 20000 for axis in ("fx_n", "fy_n", "fz_n", "mx_nmm", "my_nmm", "mz_nmm")}, "stiffness": {"kx_n_per_mm": 3000, "ky_n_per_mm": 3000, "kz_n_per_mm": 3000, "krx_nmm_per_rad": 30000, "kry_nmm_per_rad": 30000, "krz_nmm_per_rad": 30000}, "max_joint_rotation_deg": 10, "source": "Conservative generated envelope for the source-backed free-angle bracket geometry; its larger service rotation is intentional and must be proof-load verified.", "verified": False}] if any(item.get("role") == "diagonal-brace" for item in members) else []
    return {
        "schema_version": "1.0",
        "metadata": {"name": request.metadata.name, "description": request.metadata.intended_use, "units": "mm-N-MPa", "intended_use": request.metadata.intended_use, "human_support": False},
        "materials": [material.model_dump(), {"id": panel_material_id, "elastic_modulus_mpa": panel.elastic_modulus_mpa, "shear_modulus_mpa": panel.shear_modulus_mpa, "poisson_ratio": panel.poisson_ratio, "unit_weight_n_per_mm3": panel.density_kg_per_m3 * 9.81e-9, "yield_strength_mpa": panel.allowable_strength_mpa, "source": f"Equivalent in-plane model from {panel.source}", "verified": panel.verified}],
        "sections": [{"id": profile.id, "area_mm2": profile.area_mm2, "iy_mm4": profile.iy_mm4, "iz_mm4": profile.iz_mm4, "torsion_j_mm4": profile.torsion_j_mm4, "extreme_y_mm": profile.depth_mm / 2, "extreme_z_mm": profile.width_mm / 2, "source": profile.source, "verified": profile.verified}, {"id": panel_section_id, "area_mm2": panel.thickness_mm * 100, "iy_mm4": 100 * panel.thickness_mm**3 / 12, "iz_mm4": panel.thickness_mm * 100**3 / 12, "torsion_j_mm4": 100 * panel.thickness_mm**3 / 3, "extreme_y_mm": panel.thickness_mm / 2, "extreme_z_mm": 50, "source": "100 mm equivalent diagonal shear strip; not a shell model.", "verified": False}],
        "connections": [*corner_connections, {"id": "continuous-extrusion", "capacities": {axis: 1000000000 for axis in ("fx_n", "fy_n", "fz_n", "mx_nmm", "my_nmm", "mz_nmm")}, "stiffness": {"kx_n_per_mm": 1000000000, "ky_n_per_mm": 1000000000, "kz_n_per_mm": 1000000000, "krx_nmm_per_rad": 1000000000, "kry_nmm_per_rad": 1000000000, "krz_nmm_per_rad": 1000000000}, "source": "Internal analysis subdivision of one continuous locked extrusion member; not a physical joint.", "verified": profile.verified}, *free_angle_connections, {"id": "panel-fastener-envelope", "capacities": {axis: 1000 if axis.startswith("f") else 25000 for axis in ("fx_n", "fy_n", "fz_n", "mx_nmm", "my_nmm", "mz_nmm")}, "stiffness": {"kx_n_per_mm": 5000, "ky_n_per_mm": 5000, "kz_n_per_mm": 5000, "krx_nmm_per_rad": 75000, "kry_nmm_per_rad": 75000, "krz_nmm_per_rad": 75000}, "source": "Unverified equivalent panel-fastener envelope.", "verified": False}],
        "nodes": nodes,
        "members": fem_members,
        "load_cases": loads,
        "limits": {"safety_factor": 3, "max_deflection_mm": 5, "max_joint_translation_mm": 0.5, "max_joint_rotation_deg": 1, "proof_load_factor": 1.5, "equilibrium_tolerance_n": 0.1},
        "local_solid_analysis": {"enabled": False, "backend": "gmsh-calculix"},
    }


def _supplier_map(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {"verified": False, "items": {}}
    document = _read_document(path.resolve())
    if document.get("schema_version") != "1.0" or not isinstance(document.get("items"), dict):
        raise ValueError("supplier map must declare schema_version 1.0 and an items object")
    return document


def _validate_site_context(specification_path: Path, request: FrameRequest) -> dict[str, Any]:
    if not request.site_file:
        return {"present": False, "manufacturing_status": "NOT_SITE_BOUND", "checks": {}, "blockers": []}
    relative = Path(request.site_file)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("site_file must be a safe path beside the structure specification")
    site_path = (specification_path.resolve().parent / relative).resolve()
    if not site_path.is_relative_to(specification_path.resolve().parent):
        raise ValueError("site_file escapes the generated structure inputs")
    site = _read_document(site_path)
    if site.get("schema_version") != "1.0" or site.get("units") != "mm" or site.get("coordinate_system") != "right-handed-y-up":
        raise ValueError("site_file must be Sindri space schema 1.0, millimeters, right-handed Y-up")
    confirmations = {item.get("id"): item for item in site.get("required_confirmations", [])}
    required = ("wall_width", "maximum_depth", "ceiling_height", "baseboard_height", "fixed_obstacles", "fixing_surface")
    confirmed = site.get("status") == "MEASURED_CONFIRMED" and all(confirmations.get(key, {}).get("confirmed") is True for key in required)
    checks = {
        "site_measurements_confirmed": confirmed,
        "site_width_fits": float(confirmations.get("wall_width", {}).get("value_mm", 0)) + 1e-6 >= request.envelope.width_mm,
        "site_depth_fits": float(confirmations.get("maximum_depth", {}).get("value_mm", 0)) + 1e-6 >= request.envelope.depth_mm,
        "site_height_fits": float(confirmations.get("ceiling_height", {}).get("value_mm", 0)) + 1e-6 >= request.envelope.height_mm,
        "site_obstacles_clear": True,
    }
    collision_ids: list[str] = []
    for obstacle in site.get("obstacles", []):
        if obstacle.get("confirmed") is not True:
            continue
        center = obstacle.get("origin_mm", [0, 0, 0]); size = obstacle.get("size_mm", [0, 0, 0])
        if len(center) != 3 or len(size) != 3:
            raise ValueError(f"site obstacle {obstacle.get('id', '<unknown>')} needs origin_mm and size_mm vectors")
        minimum = [float(center[index]) - float(size[index]) / 2 for index in range(3)]
        maximum = [float(center[index]) + float(size[index]) / 2 for index in range(3)]
        envelope_maximum = [request.envelope.width_mm, request.envelope.height_mm, request.envelope.depth_mm]
        if all(maximum[index] > 0 and minimum[index] < envelope_maximum[index] for index in range(3)):
            collision_ids.append(str(obstacle.get("id", "unknown")))
    checks["site_obstacles_clear"] = not collision_ids
    blockers: list[str] = []
    if not confirmed:
        blockers.append("Site dimensions, baseboard, obstacles and fixing surface are not all human-confirmed; UNVERIFIED_DO_NOT_ORDER.")
    if not checks["site_width_fits"]: blockers.append("Structure envelope exceeds the confirmed site wall width.")
    if not checks["site_depth_fits"]: blockers.append("Structure envelope exceeds the confirmed site maximum depth.")
    if not checks["site_height_fits"]: blockers.append("Structure envelope exceeds the confirmed site ceiling height.")
    if collision_ids: blockers.append(f"Structure envelope intersects confirmed site obstacles: {', '.join(collision_ids)}.")
    return {
        "present": True, "capture_id": site.get("capture_id"), "site_status": site.get("status"),
        "manufacturing_status": "READY_FOR_SITE_VALIDATION" if not blockers else "UNVERIFIED_DO_NOT_ORDER",
        "checks": checks, "collision_ids": collision_ids, "blockers": blockers,
    }


def generate_frame(specification_path: Path, catalog_path: Path | None, target: Path, supplier_map_path: Path | None = None, asset_root: Path | None = None) -> dict[str, Any]:
    raw_specification = _read_document(specification_path.resolve())
    explicit_spec = ExplicitAssemblyRequest.model_validate(raw_specification) if raw_specification.get("kind") == "explicit-asset-assembly" else None
    request = explicit_spec.frame_request() if explicit_spec else FrameRequest.model_validate(raw_specification)
    site_validation = _validate_site_context(specification_path, request)
    preset_policy: dict[str, Any] | None = None
    preset_lock: dict[str, Any] | None = None
    if explicit_spec:
        preset_policy, preset_lock = _load_preset_lock(explicit_spec.preset_ref)
        structure_policy = preset_policy.get("structure", {})
        if request.material_system.frame_system_asset != structure_policy.get("frame_system_asset"):
            raise ValueError("explicit assembly frame system does not match its locked preset")
        if request.material_system.panel_asset != structure_policy.get("panel_asset"):
            raise ValueError("explicit assembly panel asset does not match its locked preset")
        for label, reference in (
            ("frame_system_asset", request.material_system.frame_system_asset),
            ("panel_asset", request.material_system.panel_asset),
            *((f"member {item.id}", item.asset_ref) for item in explicit_spec.members),
            *((f"panel {item.id}", item.asset_ref) for item in explicit_spec.panels),
            *((f"joint {item.id}", item.asset_ref) for item in explicit_spec.joints),
            *((f"joint bolt {item.id}", item.bolt_asset_ref) for item in explicit_spec.joints),
            *((f"joint T-nut {item.id}", item.t_nut_asset_ref) for item in explicit_spec.joints),
            *((f"hardware {item.reason}", item.asset_ref) for item in explicit_spec.hardware),
            *((f"hardware instance {item.id}", item.asset_ref) for item in explicit_spec.hardware_instances),
        ):
            _require_exact_ref(reference, label)
    if catalog_path is None:
        catalog, asset_lock, _locked_assets = _catalog_from_assets(request, asset_root)
    else:
        catalog = load_frame_catalog(catalog_path.resolve())
        asset_lock = {"schema_version": "1.0", "domain": "mechanical", "frame_system": None, "catalog": str(catalog_path), "assets": [], "legacy_catalog": True}
    profiles = {item.id: item for item in catalog.profiles}
    panels = {item.id: item for item in catalog.panels}
    profile = profiles.get(request.material_system.profile_id) if catalog_path is not None and request.material_system.profile_id else next(iter(profiles.values()), None)
    panel = panels.get(request.material_system.panel_id) if catalog_path is not None and request.material_system.panel_id else next(iter(panels.values()), None)
    if profile is None or panel is None:
        raise ValueError("requested profile or panel material is absent from the catalog")
    if request.manufacturing.extrusion_stock_length_mm not in profile.stock_lengths_mm:
        raise ValueError("requested extrusion stock length is not catalogued for the selected profile")
    requested_sheet = (request.manufacturing.sheet_width_mm, request.manufacturing.sheet_length_mm)
    if requested_sheet not in panel.sheet_sizes_mm:
        raise ValueError("requested panel sheet size is not catalogued for the selected panel")
    corner = _hardware(catalog, "corner-bracket", profile)
    t_nut = _hardware(catalog, "t-nut", profile) if any(item.kind == "t-nut" for item in catalog.hardware) else _hardware(catalog, "t-nut-bolt", profile)
    bolt = _hardware(catalog, "bolt", profile) if any(item.kind == "bolt" for item in catalog.hardware) else t_nut
    panel_fastener = _hardware(catalog, "panel-fastener", profile)
    feet = _hardware(catalog, "leveling-foot", profile) if request.installation.adjustable_feet else None
    wall_anchor = _hardware(catalog, "wall-anchor", profile) if request.installation.wall_anchors else None
    jack = _hardware(catalog, "compression-jack", profile) if request.installation.ceiling_mount else None
    splice = _hardware(catalog, "splice-plate", profile)
    if explicit_spec:
        known_hardware_refs = {item.asset_ref for item in catalog.hardware}
        library = MechanicalLibrary(asset_root) if asset_root else MechanicalLibrary()
        for declared in explicit_spec.hardware:
            if declared.asset_ref in known_hardware_refs:
                continue
            asset = library.load(declared.asset_ref)
            if asset["category"] != "free-angle-bracket":
                raise ValueError(f"auxiliary mechanical Asset must be a free-angle-bracket: {declared.asset_ref}")
            engineering = asset["engineering_document"]
            compatibility = asset["compatibility_document"]
            catalog.hardware.append(Hardware(
                id=asset["ref"], kind="brace-connector", description=asset["description"], compatible_profile_ids=[profile.id],
                compatible_slot_width_mm=compatibility.get("slot_width_mm"), unit_cost_cny=engineering.get("unit_cost_cny", 0),
                unit_mass_kg=engineering.get("unit_mass_kg", 0), source=engineering["source"], verified=bool(engineering.get("verified")),
                asset_ref=asset["ref"], geometry=asset["geometry_document"]["parameters"], required_asset_refs=compatibility.get("requires", []),
            ))
            asset_lock["assets"].append({
                "role": "auxiliary_brace_connector", "ref": asset["ref"], "status": asset["status"],
                "path": asset["directory"].relative_to(Path(__file__).resolve().parents[4]).as_posix(),
                "files": [{"path": item["path"], "bytes": item["bytes"], "sha256": item["sha256"]} for item in asset["files"]],
                "source": "explicit-hardware",
            })
            known_hardware_refs.add(asset["ref"])
    if explicit_spec:
        if any(item.asset_ref != profile.asset_ref for item in explicit_spec.members):
            raise ValueError("every explicit extrusion member must use the profile locked by the frame-system Asset")
        if any(item.asset_ref != panel.asset_ref for item in explicit_spec.panels):
            raise ValueError("every explicit panel must use the panel Asset locked by the preset")
        members = [
            _member(item.id, item.role, profile, item.start_mm, item.end_mm, item.start_inset_mm, item.end_inset_mm)
            for item in explicit_spec.members
        ] + [
            _panel(item.id, item.role, panel, item.center_mm, item.extents_mm, item.grain_direction)
            for item in explicit_spec.panels
        ] + [_external_member(item) for item in explicit_spec.external_components]
        splice_count = 0
    else:
        members, splice_count = _build_components(request, profile, panel)
    extrusions = [item for item in members if item["profile_id"] == profile.id]
    panel_members = [item for item in members if item["profile_id"] == panel.id]
    nesting = _pack_bars([(item["id"], item["length_mm"]) for item in extrusions], request.manufacturing.extrusion_stock_length_mm, request.manufacturing.saw_kerf_mm, request.manufacturing.end_trim_mm)
    panel_layout = _pack_panels(panel_members, request.manufacturing.sheet_width_mm, request.manufacturing.sheet_length_mm, request.manufacturing.saw_kerf_mm)
    post_count = request.layout.bay_count + 1
    if explicit_spec:
        joint_blockers = []
        joints = []
        extrusion_by_id = {item["id"]: item for item in extrusions}
        for item in explicit_spec.joints:
            rail, support = (extrusion_by_id[identifier] for identifier in item.member_ids)
            if item.asset_ref != corner.asset_ref or item.bolt_asset_ref != bolt.asset_ref or item.t_nut_asset_ref != t_nut.asset_ref:
                raise ValueError(f"joint {item.id} uses hardware outside the locked frame system")
            if _member_axis(rail) != item.rail_axis or _member_axis(support) != item.support_axis:
                raise ValueError(f"joint {item.id} axes do not match its referenced members")
            if not _point_on_member(item.position_mm, rail) or not _point_on_member(item.position_mm, support):
                raise ValueError(f"joint {item.id} position is not on both referenced members")
            if item.accessible_side not in request.installation.accessible_fastener_sides:
                raise ValueError(f"joint {item.id} uses an undeclared accessible side")
            joints.append({
                "id": item.id, "connection_id": corner.id, "asset_ref": corner.asset_ref, "hardware_id": corner.id,
                "position_mm": list(item.position_mm), "member_ids": list(item.member_ids),
                "orientation": {"accessible_side": item.accessible_side, "rail_axis": item.rail_axis, "support_axis": item.support_axis, "normal_axis": item.normal_axis},
                "rail_axis": item.rail_axis, "support_axis": item.support_axis, "normal_axis": item.normal_axis,
                "rail_sign": item.rail_sign, "support_sign": item.support_sign, "normal_sign": item.normal_sign,
                "profile_width_mm": profile.width_mm, "fastener_quantity": item.fastener_quantity, "t_nut_quantity": item.t_nut_quantity,
                "accessibility": "ACCESSIBLE", "standard_bracket_quantity": 1, "brace_bracket_quantity": 0,
                "brace_connection_id": None, "requires_printed_connector": False,
                "bolt_asset_ref": bolt.asset_ref, "t_nut_asset_ref": t_nut.asset_ref,
            })
    else:
        joints, joint_blockers = _derive_joints(extrusions, panel_members, request.keepout_zones, corner, request.installation.accessible_fastener_sides, profile)
    for joint in joints:
        joint["bolt_asset_ref"] = bolt.asset_ref
        joint["t_nut_asset_ref"] = t_nut.asset_ref
        joint["hardware_instances"] = [
            {"id": f"{joint['id']}:bolt-{index}", "asset_ref": bolt.asset_ref} for index in (1, 2)
        ] + [
            {"id": f"{joint['id']}:t-nut-{index}", "asset_ref": t_nut.asset_ref} for index in (1, 2)
        ]
    dimensions = _dimension_lines(request, members, joints, corner, bolt)
    bracket_count = len(joints)
    if explicit_spec:
        hardware_counts = Counter({item.asset_ref: item.quantity for item in explicit_spec.hardware})
        expected_joint_counts = {corner.id: bracket_count, bolt.id: sum(item.fastener_quantity for item in explicit_spec.joints), t_nut.id: sum(item.t_nut_quantity for item in explicit_spec.joints)}
        for asset_ref, expected_quantity in expected_joint_counts.items():
            if hardware_counts.get(asset_ref) != expected_quantity:
                raise ValueError(f"explicit hardware quantity for {asset_ref} must equal joint instances ({expected_quantity})")
    else:
        panel_fastener_count = len(panel_members) * 4
        hardware_counts = Counter({corner.id: bracket_count, t_nut.id: bracket_count * 2, bolt.id: bracket_count * 2, panel_fastener.id: panel_fastener_count, splice.id: splice_count * 2})
        if feet:
            hardware_counts[feet.id] = post_count * 2
        if jack:
            hardware_counts[jack.id] = post_count * 2
        if wall_anchor:
            hardware_counts[wall_anchor.id] = max(2, request.layout.bay_count * 2)
    hardware_by_id = {item.id: item for item in catalog.hardware}
    hardware_instances: list[dict[str, Any]] = []
    if explicit_spec:
        instance_counts = Counter(item.asset_ref for item in explicit_spec.hardware_instances)
        for item in explicit_spec.hardware_instances:
            hardware = hardware_by_id.get(item.asset_ref)
            if hardware is None:
                raise ValueError(f"hardware instance {item.id} references an Asset outside the locked frame system")
            if hardware.kind != item.role:
                raise ValueError(f"hardware instance {item.id} role {item.role} does not match Asset kind {hardware.kind}")
            _validate_wall_anchor_instance(request, item, hardware)
            hardware_instances.append(_hardware_instance(item, hardware))
        for asset_ref, quantity in instance_counts.items():
            if hardware_counts.get(asset_ref) != quantity:
                raise ValueError(f"placed hardware quantity for {asset_ref} must equal its BOM quantity ({hardware_counts.get(asset_ref, 0)})")
    geometry_validation = _geometry_validation(members, request.envelope, hardware_instances)
    blockers = [*joint_blockers, *site_validation["blockers"]]
    if geometry_validation["overflow"]:
        blockers.append(f"Generated structure exceeds the declared finished envelope at {len(geometry_validation['overflow'])} component(s).")
    if geometry_validation["overlaps"]:
        blockers.append(f"Generated primary solids contain {len(geometry_validation['overlaps'])} unintended overlap(s).")
    if request.installation.ceiling_mount and request.installation.ceiling_type != "concrete-slab":
        blockers.append("Ceiling compression is permitted only against a declared concrete slab; use wall anchors instead.")
    if request.envelope.height_mm >= 1800 and not request.installation.wall_anchors:
        blockers.append("Tall frame has no declared wall anti-tip anchors.")
    selected_hardware = [hardware_by_id[item_id] for item_id, quantity in hardware_counts.items() if quantity]
    material = next(item for item in catalog.materials if item.id == profile.material_id)
    if not catalog.metadata.verified or not material.verified or not profile.verified or not panel.verified or not all(item.verified for item in selected_hardware):
        blockers.append("Frame catalog contains supplier-neutral or unverified material data.")
    if panel.structural_shear and request.layout.back_panel:
        blockers.append("Birch shear panels use an unverified equivalent diagonal FEM model; shell behavior and fastener slip require physical evidence.")
    supplier = _supplier_map(supplier_map_path)
    required_procurement_ids = {profile.id, panel.id, *(item_id for item_id, quantity in hardware_counts.items() if quantity), *((item.purchasing_ref or item.id) for item in request.external_components)}
    supplier_complete = supplier.get("verified") is True and required_procurement_ids <= set(supplier["items"])
    if not supplier_complete:
        blockers.append("Supplier map is absent, unverified, or incomplete; procurement remains specification-only.")
    status = "GENERATED" if not blockers else "GENERATED_UNVERIFIED"
    extrusion_mass = sum(item["length_mm"] for item in extrusions) / 1000 * profile.mass_kg_per_m
    panel_area_m2 = sum(item["cut_width_mm"] * item["cut_length_mm"] for item in panel_members) / 1_000_000
    panel_mass = panel_area_m2 * panel.thickness_mm / 1000 * panel.density_kg_per_m3
    external_mass = sum(item.mass_kg * item.quantity for item in request.external_components)
    hardware_mass = sum(hardware_by_id[item_id].unit_mass_kg * quantity for item_id, quantity in hardware_counts.items())
    cost = nesting["bar_count"] * request.manufacturing.extrusion_stock_length_mm / 1000 * profile.cost_cny_per_m + panel_layout["sheet_count"] * panel.cost_cny_per_sheet + sum(hardware_by_id[item_id].unit_cost_cny * quantity for item_id, quantity in hardware_counts.items())
    request_document = explicit_spec.model_dump() if explicit_spec else request.model_dump()
    candidate_core = {"request": request_document, "members": members, "joints": joints, "hardware_instances": hardware_instances, "hardware": dict(hardware_counts)}
    candidate_id = f"candidate-{hashlib.sha256(json.dumps(candidate_core, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:12]}"
    candidate = {
        "id": candidate_id, "key": "default-frame-system", "status": status, "profile_id": profile.id, "profile_series": profile.series,
        "frame_system_asset": request.material_system.frame_system_asset, "mechanical_asset_status": "GENERATED_UNVERIFIED" if asset_lock.get("assets") else "LEGACY_CATALOG",
        "estimated_cost_cny": round(cost, 2), "estimated_mass_kg": round(extrusion_mass + panel_mass + external_mass + hardware_mass, 3), "part_count": len(members) + sum(hardware_counts.values()),
        "members": members, "joints": joints, "supports": hardware_instances, "dimensions": dimensions, "geometry_validation": geometry_validation, "screening": {"failures": [], "blockers": blockers, "extrusion_utilization": nesting["utilization"], "panel_utilization": panel_layout["utilization"]},
        "printed_connector_requirements": [], "blockers": blockers, "preview_path": "candidates/default-frame-system/preview.glb",
    }
    design_basis = "Exact Agent-authored members, panels, joints and hardware validated and manufactured by deterministic tools." if explicit_spec else "Legacy deterministic cabinet layout generated from the normalized frame specification."
    optimization = {"schema_version": "1.0", "status": status, "request": request_document, "recommended_candidate_id": candidate_id, "candidates": [candidate], "objective_order": ["estimated_cost_cny", "part_count", "estimated_mass_kg"], "examined_candidates": 1, "rejected_reasons": {}, "design_basis": design_basis}
    plan = {"schema_version": "1.0", "status": status, "candidate_id": candidate_id, "design_authority": "agent-explicit" if explicit_spec else "legacy-layout-generator", "components": [*members, *hardware_instances], "joints": joints, "supports": hardware_instances, "dimensions": dimensions, "geometry_validation": geometry_validation, "asset_lock": "mechanical-asset-lock.json", "preset_lock": "preset-lock.json" if explicit_spec else None, "mounting_points": [item.model_dump() for item in request.mounting_points], "keepout_zones": [item.model_dump() for item in request.keepout_zones], "external_components": [item.model_dump() for item in request.external_components], "engineering_notes": [*(explicit_spec.engineering_notes if explicit_spec else []), *blockers]}
    hardware_items = [{"kind": "hardware", "item_id": item_id, "asset_ref": hardware_by_id[item_id].asset_ref, "description": hardware_by_id[item_id].description, "quantity": quantity, "unit_cost_cny": hardware_by_id[item_id].unit_cost_cny, "source": hardware_by_id[item_id].source, "verified": hardware_by_id[item_id].verified} for item_id, quantity in sorted(hardware_counts.items()) if quantity]
    bom = {"schema_version": "1.0", "status": status, "candidate_id": candidate_id, "items": [{"kind": "extrusion-stock", "item_id": profile.id, "asset_ref": profile.asset_ref, "description": f"{profile.standard_family} {profile.series} slot {profile.slot_width_mm:g}", "quantity": nesting["bar_count"], "stock_length_mm": request.manufacturing.extrusion_stock_length_mm}, {"kind": "panel-sheet", "item_id": panel.id, "asset_ref": panel.asset_ref, "description": panel.description, "quantity": panel_layout["sheet_count"], "sheet_size_mm": [request.manufacturing.sheet_width_mm, request.manufacturing.sheet_length_mm]}, *hardware_items, *[{"kind": "external-component", "item_id": item.purchasing_ref or item.id, "component_id": item.id, "description": item.kind, "quantity": item.quantity, "purchasing_ref": item.purchasing_ref, "status": "SPECIFIED" if item.purchasing_ref else "MISSING_ASSET"} for item in request.external_components]]}
    procurement_items = []
    for item in bom["items"]:
        mapped = supplier["items"].get(item["item_id"], {})
        procurement_items.append({**item, "supplier": mapped.get("supplier"), "sku": mapped.get("sku"), "url": mapped.get("url"), "pack_quantity": mapped.get("pack_quantity", 1), "procurement_status": "MAPPED" if mapped else "SPECIFICATION_ONLY"})
    procurement = {"schema_version": "1.0", "status": "UNVERIFIED_DO_NOT_ORDER" if site_validation["manufacturing_status"] == "UNVERIFIED_DO_NOT_ORDER" else "MAPPED" if all(item["procurement_status"] == "MAPPED" for item in procurement_items) else "SPECIFICATION_ONLY", "site_validation": site_validation, "items": procurement_items}
    default_steps = [
        {"id": "verify-cuts", "title": "Verify extrusion and panel cuts; deburr every extrusion end", "depends_on": [], "member_ids": [item["id"] for item in extrusions + panel_members]},
        {"id": "assemble-base", "title": "Assemble and square the base frame", "depends_on": ["verify-cuts"], "member_ids": [item["id"] for item in extrusions if item["id"].startswith("bottom-")], "joint_ids": [item["id"] for item in joints if any(member.startswith("bottom-") for member in item["member_ids"])]},
        {"id": "install-uprights", "title": "Install uprights and metal splice plates", "depends_on": ["assemble-base"], "member_ids": [item["id"] for item in extrusions if item["role"] == "upright"], "joint_ids": []},
        {"id": "install-rails", "title": "Install shelf and top rails", "depends_on": ["install-uprights"], "member_ids": [item["id"] for item in extrusions if item["role"] != "upright" and not item["id"].startswith("bottom-")], "joint_ids": [item["id"] for item in joints if not any(member.startswith("bottom-") for member in item["member_ids"])]},
        {"id": "install-panels", "title": "Install birch panels and square the shear back", "depends_on": ["install-rails"], "member_ids": [item["id"] for item in panel_members]},
        {"id": "install-external", "title": "Install declared external motion and mechanical components", "depends_on": ["install-panels"], "member_ids": [item.id for item in request.external_components]},
        {"id": "anchor-and-level", "title": "Level the frame, install wall anchors, then apply approved ceiling compression if declared", "depends_on": ["install-external"], "member_ids": []},
    ]
    steps = [item.model_dump() for item in explicit_spec.assembly_steps] if explicit_spec else default_steps
    assembly = {"schema_version": "1.0", "status": status, "candidate_id": candidate_id, "steps": steps, "disassembly": list(reversed([{**step, "depends_on": []} for step in steps])), "engineering_notes": blockers}
    screening = {"schema_version": "1.0", "status": status, "manufacturing_status": site_validation["manufacturing_status"], "site_validation": site_validation, "candidate_id": candidate_id, "blockers": blockers, "checks": {"human_support_refused": True, "front_fastener_access": True, "ceiling_compression_valid": not request.installation.ceiling_mount or request.installation.ceiling_type == "concrete-slab", "anti_tip_anchor_declared": request.installation.wall_anchors, "profile_hardware_compatible": True, "finished_envelope_respected": not geometry_validation["overflow"], "primary_solids_non_overlapping": not geometry_validation["overlaps"], **site_validation["checks"]}, "geometry_validation": geometry_validation, "extrusion_utilization": nesting["utilization"], "panel_utilization": panel_layout["utilization"]}
    fem = _fem_input(request, catalog, profile, panel, members, joints)
    scene = _scene(members, joints, hardware_instances, corner, bolt, t_nut)
    asset_coverage = {
        "schema_version": "1.0", "status": "complete", "scope": "structure",
        "preset_ref": explicit_spec.preset_ref if explicit_spec else None,
        "present": sorted({item["ref"] for item in asset_lock.get("assets", [])}),
        "missing": [], "generation_network_access": False,
        "notes": ["Electronics preferences such as ESP32 are researched only when the product declares an electronics requirement."],
    }

    def build(staging: Path) -> None:
        candidate_dir = staging / "candidates" / "default-frame-system"
        candidate_dir.mkdir(parents=True)
        glb = trimesh.exchange.gltf.export_glb(scene)
        candidate_dir.joinpath("preview.glb").write_bytes(glb)
        staging.joinpath("preview.glb").write_bytes(glb)
        _write_step(members, joints, hardware_instances, corner, bolt, t_nut, staging / "assembly.step")
        _write_step(panel_members, [], [], corner, bolt, t_nut, staging / "panel-parts.step")
        write_json(optimization, staging / "optimization.json")
        write_json(plan, staging / "plan.json")
        write_json(bom, staging / "bom.json")
        write_json(procurement, staging / "procurement.json")
        write_json(nesting, staging / "extrusion-nesting.json")
        write_json(panel_layout, staging / "panel-layout.json")
        staging.joinpath("panel-layout.svg").write_text(_panel_svg(panel_layout), encoding="utf-8")
        write_json(assembly, staging / "assembly.json")
        write_json(screening, staging / "screening.json")
        write_json(dimensions, staging / "dimensions.json")
        write_json(asset_lock, staging / "mechanical-asset-lock.json")
        if preset_lock:
            write_json(preset_lock, staging / "preset-lock.json")
        write_json(asset_coverage, staging / "asset-coverage.json")
        staging.joinpath("fem-input.yaml").write_text(yaml.safe_dump(fem, sort_keys=False, allow_unicode=True), encoding="utf-8")
        with staging.joinpath("extrusion-cut-list.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["member_id", "profile_id", "asset_ref", "length_mm", "quantity"])
            writer.writeheader()
            writer.writerows({"member_id": item["id"], "profile_id": profile.id, "asset_ref": profile.asset_ref, "length_mm": item["length_mm"], "quantity": 1} for item in extrusions)
        with staging.joinpath("panel-cut-list.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["panel_id", "material_id", "width_mm", "length_mm", "thickness_mm", "grain_direction", "quantity"])
            writer.writeheader()
            writer.writerows({"panel_id": item["id"], "material_id": panel.id, "width_mm": item["cut_width_mm"], "length_mm": item["cut_length_mm"], "thickness_mm": panel.thickness_mm, "grain_direction": item["grain_direction"], "quantity": 1} for item in panel_members)
        with staging.joinpath("cut-list.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["kind", "item_id", "material_id", "width_mm", "length_mm", "thickness_mm", "quantity"])
            writer.writeheader()
            writer.writerows({"kind": "extrusion", "item_id": item["id"], "material_id": profile.id, "width_mm": profile.width_mm, "length_mm": item["length_mm"], "thickness_mm": "", "quantity": 1} for item in extrusions)
            writer.writerows({"kind": "panel", "item_id": item["id"], "material_id": panel.id, "width_mm": item["cut_width_mm"], "length_mm": item["cut_length_mm"], "thickness_mm": panel.thickness_mm, "quantity": 1} for item in panel_members)

    atomic_directory(target, build, replace=True)
    artifacts = ["optimization.json", "plan.json", "screening.json", "dimensions.json", "bom.json", "procurement.json", "mechanical-asset-lock.json", "asset-coverage.json", "cut-list.csv", "extrusion-cut-list.csv", "extrusion-nesting.json", "panel-cut-list.csv", "panel-layout.json", "panel-layout.svg", "assembly.json", "preview.glb", "assembly.step", "panel-parts.step", "fem-input.yaml"]
    if preset_lock:
        artifacts.append("preset-lock.json")
    return {"status": status, "candidate_id": candidate_id, "mode": "explicit-asset-assembly" if explicit_spec else "legacy-generated-layout", "out": str(target), "artifacts": artifacts}
