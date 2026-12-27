from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Metadata(StrictModel):
    name: str
    description: str = ""
    units: Literal["mm-N-MPa"] = "mm-N-MPa"
    intended_use: str
    human_support: bool = False


class Material(StrictModel):
    id: str
    elastic_modulus_mpa: float = Field(gt=0)
    shear_modulus_mpa: float = Field(gt=0)
    poisson_ratio: float = Field(gt=0, lt=0.5)
    unit_weight_n_per_mm3: float = Field(gt=0)
    yield_strength_mpa: float = Field(gt=0)
    source: str
    verified: bool = False


class Section(StrictModel):
    id: str
    area_mm2: float = Field(gt=0)
    iy_mm4: float = Field(gt=0)
    iz_mm4: float = Field(gt=0)
    torsion_j_mm4: float = Field(gt=0)
    extreme_y_mm: float = Field(gt=0)
    extreme_z_mm: float = Field(gt=0)
    source: str
    verified: bool = False


class Support(StrictModel):
    dx: bool = False
    dy: bool = False
    dz: bool = False
    rx: bool = False
    ry: bool = False
    rz: bool = False

    def as_tuple(self) -> tuple[bool, bool, bool, bool, bool, bool]:
        return self.dx, self.dy, self.dz, self.rx, self.ry, self.rz


class Node(StrictModel):
    id: str
    x_mm: float
    y_mm: float
    z_mm: float
    support: Support | None = None


class SixDofValues(StrictModel):
    fx_n: float = Field(gt=0)
    fy_n: float = Field(gt=0)
    fz_n: float = Field(gt=0)
    mx_nmm: float = Field(gt=0)
    my_nmm: float = Field(gt=0)
    mz_nmm: float = Field(gt=0)


class SixDofStiffness(StrictModel):
    kx_n_per_mm: float = Field(gt=0)
    ky_n_per_mm: float = Field(gt=0)
    kz_n_per_mm: float = Field(gt=0)
    krx_nmm_per_rad: float = Field(gt=0)
    kry_nmm_per_rad: float = Field(gt=0)
    krz_nmm_per_rad: float = Field(gt=0)


class Connection(StrictModel):
    id: str
    capacities: SixDofValues
    stiffness: SixDofStiffness
    source: str
    verified: bool = False
    max_joint_translation_mm: float | None = Field(default=None, gt=0)
    max_joint_rotation_deg: float | None = Field(default=None, gt=0)


class Member(StrictModel):
    id: str
    node_i: str
    node_j: str
    material: str
    section: str
    connection_i: str
    connection_j: str


class NodalLoad(StrictModel):
    node: str
    fx_n: float = 0
    fy_n: float = 0
    fz_n: float = 0
    mx_nmm: float = 0
    my_nmm: float = 0
    mz_nmm: float = 0
    source_system: str = "product"


class MemberDistributedLoad(StrictModel):
    member: str
    direction: Literal["Fx", "Fy", "Fz", "FX", "FY", "FZ"]
    start_n_per_mm: float
    end_n_per_mm: float


class LoadCase(StrictModel):
    id: str
    description: str
    include_self_weight: bool = True
    nodal_loads: list[NodalLoad] = Field(default_factory=list)
    member_distributed_loads: list[MemberDistributedLoad] = Field(default_factory=list)


class Limits(StrictModel):
    safety_factor: float = Field(default=3.0, ge=1.0)
    max_deflection_mm: float = Field(default=3.0, gt=0)
    max_joint_translation_mm: float = Field(default=0.25, gt=0)
    max_joint_rotation_deg: float = Field(default=0.5, gt=0)
    proof_load_factor: float = Field(default=1.5, ge=1.0)
    equilibrium_tolerance_n: float = Field(default=0.1, gt=0)


class LocalSolidAnalysis(StrictModel):
    enabled: bool = False
    backend: Literal["gmsh-calculix"] = "gmsh-calculix"


class StructuralModel(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    metadata: Metadata
    materials: list[Material]
    sections: list[Section]
    connections: list[Connection]
    nodes: list[Node]
    members: list[Member]
    load_cases: list[LoadCase]
    limits: Limits = Field(default_factory=Limits)
    local_solid_analysis: LocalSolidAnalysis = Field(default_factory=LocalSolidAnalysis)

    @model_validator(mode="after")
    def validate_references(self) -> "StructuralModel":
        def unique(items: list[object], label: str) -> set[str]:
            ids = [getattr(item, "id") for item in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {label} id")
            return set(ids)

        material_ids = unique(self.materials, "material")
        section_ids = unique(self.sections, "section")
        connection_ids = unique(self.connections, "connection")
        node_ids = unique(self.nodes, "node")
        member_ids = unique(self.members, "member")
        unique(self.load_cases, "load case")

        for member in self.members:
            if member.node_i not in node_ids or member.node_j not in node_ids:
                raise ValueError(f"member {member.id} references unknown node")
            if member.node_i == member.node_j:
                raise ValueError(f"member {member.id} has zero topological length")
            if member.material not in material_ids or member.section not in section_ids:
                raise ValueError(f"member {member.id} references unknown material or section")
            if member.connection_i not in connection_ids or member.connection_j not in connection_ids:
                raise ValueError(f"member {member.id} references unknown connection")
        for case in self.load_cases:
            for load in case.nodal_loads:
                if load.node not in node_ids:
                    raise ValueError(f"load case {case.id} references unknown node {load.node}")
            for load in case.member_distributed_loads:
                if load.member not in member_ids:
                    raise ValueError(f"load case {case.id} references unknown member {load.member}")
        if not any(node.support and any(node.support.as_tuple()) for node in self.nodes):
            raise ValueError("model has no supports")
        return self


def load_model(path: str | Path) -> StructuralModel:
    model_path = Path(path)
    raw = model_path.read_text(encoding="utf-8")
    if model_path.suffix.lower() == ".json":
        data = json.loads(raw)
    elif model_path.suffix.lower() in {".yaml", ".yml"}:
        data = yaml.safe_load(raw)
    else:
        raise ValueError("model must be .json, .yaml or .yml")
    return StructuralModel.model_validate(data)
