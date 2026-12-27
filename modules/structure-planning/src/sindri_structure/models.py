from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Metadata(StrictModel):
    name: str = Field(min_length=1)
    intended_use: str = Field(min_length=1)
    human_support: bool


class Envelope(StrictModel):
    width_mm: float = Field(gt=0)
    depth_mm: float = Field(gt=0)
    height_mm: float = Field(gt=0)


class Point(StrictModel):
    id: str = Field(min_length=1)
    x_mm: float
    y_mm: float
    z_mm: float


class PointLoad(Point):
    fx_n: float = 0
    fy_n: float = 0
    fz_n: float = 0
    mx_nmm: float = 0
    my_nmm: float = 0
    mz_nmm: float = 0

    @model_validator(mode="after")
    def require_nonzero_load(self) -> "PointLoad":
        values = (self.fx_n, self.fy_n, self.fz_n, self.mx_nmm, self.my_nmm, self.mz_nmm)
        if not any(abs(value) > 1e-9 for value in values):
            raise ValueError("point load must contain a nonzero force or moment")
        return self


class LoadCase(StrictModel):
    id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    point_loads: list[PointLoad] = Field(min_length=1)


class KeepoutZone(StrictModel):
    id: str = Field(min_length=1)
    min_x_mm: float
    max_x_mm: float
    min_y_mm: float
    max_y_mm: float
    min_z_mm: float
    max_z_mm: float

    @model_validator(mode="after")
    def require_ordered_bounds(self) -> "KeepoutZone":
        if not (self.min_x_mm < self.max_x_mm and self.min_y_mm < self.max_y_mm and self.min_z_mm < self.max_z_mm):
            raise ValueError(f"keepout {self.id} bounds must be strictly increasing")
        return self


class Budget(StrictModel):
    max_cost_cny: float = Field(gt=0)
    max_mass_kg: float = Field(gt=0)


class Limits(StrictModel):
    safety_factor: float = Field(default=3.0, ge=1)
    max_deflection_mm: float = Field(default=3.0, gt=0)
    max_member_utilization: float = Field(default=1.0, gt=0, le=1)
    max_connection_utilization: float = Field(default=1.0, gt=0, le=1)


class OptimizationSettings(StrictModel):
    max_candidates: int = Field(default=5000, ge=1, le=5000)
    top_k: Literal[3] = 3
    allow_diagonal_braces: bool
    allow_printed_connector_requirements: bool


class StructureRequest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    metadata: Metadata
    envelope: Envelope
    supports: list[Point] = Field(min_length=4)
    load_cases: list[LoadCase] = Field(min_length=1)
    mounting_points: list[Point] = Field(min_length=1)
    keepout_zones: list[KeepoutZone]
    access_requirements: list[str] = Field(min_length=1)
    allowed_profile_series: list[Literal["2020", "2040", "3030", "4040"]] = Field(min_length=1)
    budget: Budget
    limits: Limits
    optimization: OptimizationSettings

    @model_validator(mode="after")
    def validate_request_boundary(self) -> "StructureRequest":
        if self.metadata.human_support:
            raise ValueError("human-support structures are prohibited in structure-planning v0.1")

        def unique(items: list[object], label: str) -> None:
            ids = [getattr(item, "id") for item in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {label} id")

        unique(self.supports, "support")
        unique(self.load_cases, "load case")
        unique(self.mounting_points, "mounting point")
        unique(self.keepout_zones, "keepout")
        all_loads = [load for case in self.load_cases for load in case.point_loads]
        unique(all_loads, "point load")
        if len(self.allowed_profile_series) != len(set(self.allowed_profile_series)):
            raise ValueError("duplicate allowed profile series")

        envelope = self.envelope

        def inside(point: Point, *, top_only: bool = False) -> bool:
            tolerance = 1e-6
            in_bounds = (
                -tolerance <= point.x_mm <= envelope.width_mm + tolerance
                and -tolerance <= point.y_mm <= envelope.height_mm + tolerance
                and -tolerance <= point.z_mm <= envelope.depth_mm + tolerance
            )
            return in_bounds and (not top_only or abs(point.y_mm - envelope.height_mm) <= tolerance)

        if any(not inside(point) for point in self.supports):
            raise ValueError("supports must lie inside the envelope")
        if any(not inside(point, top_only=True) for point in self.mounting_points):
            raise ValueError("mounting points must lie on the top plane in v0.1")
        if any(not inside(load, top_only=True) for load in all_loads):
            raise ValueError("point loads must lie on the top plane in v0.1")

        expected_corners = {
            (0.0, 0.0, 0.0),
            (envelope.width_mm, 0.0, 0.0),
            (0.0, 0.0, envelope.depth_mm),
            (envelope.width_mm, 0.0, envelope.depth_mm),
        }
        actual = {(point.x_mm, point.y_mm, point.z_mm) for point in self.supports}
        if not expected_corners.issubset(actual):
            raise ValueError("v0.1 requires supports at all four floor corners")
        return self


class CatalogMetadata(StrictModel):
    name: str = Field(min_length=1)
    currency: Literal["CNY"] = "CNY"
    source: str = Field(min_length=1)
    verified: bool


class Material(StrictModel):
    id: str
    elastic_modulus_mpa: float = Field(gt=0)
    shear_modulus_mpa: float = Field(gt=0)
    poisson_ratio: float = Field(gt=0, lt=0.5)
    unit_weight_n_per_mm3: float = Field(gt=0)
    yield_strength_mpa: float = Field(gt=0)
    source: str = Field(min_length=1)
    verified: bool


class Profile(StrictModel):
    id: str
    series: Literal["2020", "2040", "3030", "4040"]
    width_mm: float = Field(gt=0)
    depth_mm: float = Field(gt=0)
    area_mm2: float = Field(gt=0)
    iy_mm4: float = Field(gt=0)
    iz_mm4: float = Field(gt=0)
    torsion_j_mm4: float = Field(gt=0)
    extreme_y_mm: float = Field(gt=0)
    extreme_z_mm: float = Field(gt=0)
    mass_kg_per_m: float = Field(gt=0)
    cost_cny_per_m: float = Field(gt=0)
    max_stock_length_mm: float = Field(gt=0)
    source: str = Field(min_length=1)
    verified: bool

    @model_validator(mode="after")
    def validate_section_envelope(self) -> "Profile":
        if self.area_mm2 > self.width_mm * self.depth_mm:
            raise ValueError(f"profile {self.id} area exceeds its geometric envelope")
        if self.extreme_y_mm > self.depth_mm / 2 or self.extreme_z_mm > self.width_mm / 2:
            raise ValueError(f"profile {self.id} extreme fiber lies outside its envelope")
        return self


class Connection(StrictModel):
    id: str
    kind: Literal["corner-bracket", "diagonal-brace"]
    compatible_series: list[Literal["2020", "2040", "3030", "4040"]] = Field(min_length=1)
    force_capacity_n: float = Field(gt=0)
    moment_capacity_nmm: float = Field(gt=0)
    translational_stiffness_n_per_mm: float = Field(gt=0)
    rotational_stiffness_nmm_per_rad: float = Field(gt=0)
    unit_cost_cny: float = Field(gt=0)
    unit_mass_kg: float = Field(gt=0)
    fastener_id: str
    fasteners_per_bracket: int = Field(gt=0)
    source: str = Field(min_length=1)
    verified: bool


class Fastener(StrictModel):
    id: str
    description: str = Field(min_length=1)
    unit_cost_cny: float = Field(gt=0)
    unit_mass_kg: float = Field(gt=0)
    source: str = Field(min_length=1)
    verified: bool


class Catalog(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    metadata: CatalogMetadata
    material: Material
    profiles: list[Profile] = Field(min_length=1)
    connections: list[Connection] = Field(min_length=1)
    fasteners: list[Fastener] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_catalog(self) -> "Catalog":
        def unique(items: list[object], label: str) -> set[str]:
            ids = [getattr(item, "id") for item in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {label} id")
            return set(ids)

        unique(self.profiles, "profile")
        unique(self.connections, "connection")
        fastener_ids = unique(self.fasteners, "fastener")
        for connection in self.connections:
            if connection.fastener_id not in fastener_ids:
                raise ValueError(f"connection {connection.id} references unknown fastener")
            if len(connection.compatible_series) != len(set(connection.compatible_series)):
                raise ValueError(f"connection {connection.id} has duplicate compatible series")
        return self

    @property
    def verified(self) -> bool:
        entries = [self.metadata, self.material, *self.profiles, *self.connections, *self.fasteners]
        return all(entry.verified for entry in entries)


def _load(path: str | Path) -> dict:
    source = Path(path)
    raw = source.read_text(encoding="utf-8")
    if source.suffix.lower() == ".json":
        return json.loads(raw)
    if source.suffix.lower() in {".yaml", ".yml"}:
        return yaml.safe_load(raw)
    raise ValueError("input must be .json, .yaml or .yml")


def load_request(path: str | Path) -> StructureRequest:
    return StructureRequest.model_validate(_load(path))


def load_catalog(path: str | Path) -> Catalog:
    return Catalog.model_validate(_load(path))
