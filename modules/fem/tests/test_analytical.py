from __future__ import annotations

import math

import pytest

from sindri_fem.analysis import _build_solver
from sindri_fem.models import StructuralModel


def base_data() -> dict:
    return {
        "schema_version": "1.0",
        "metadata": {
            "name": "analytical fixture",
            "units": "mm-N-MPa",
            "intended_use": "test",
            "human_support": False,
        },
        "materials": [
            {
                "id": "steel",
                "elastic_modulus_mpa": 200000,
                "shear_modulus_mpa": 76923,
                "poisson_ratio": 0.3,
                "unit_weight_n_per_mm3": 0.000077,
                "yield_strength_mpa": 250,
                "source": "test fixture",
                "verified": True,
            }
        ],
        "sections": [
            {
                "id": "section",
                "area_mm2": 1000,
                "iy_mm4": 2_000_000,
                "iz_mm4": 2_000_000,
                "torsion_j_mm4": 4_000_000,
                "extreme_y_mm": 25,
                "extreme_z_mm": 25,
                "source": "test fixture",
                "verified": True,
            }
        ],
        "connections": [
            {
                "id": "rigid",
                "capacities": {
                    "fx_n": 1e9,
                    "fy_n": 1e9,
                    "fz_n": 1e9,
                    "mx_nmm": 1e12,
                    "my_nmm": 1e12,
                    "mz_nmm": 1e12,
                },
                "stiffness": {
                    "kx_n_per_mm": 1e9,
                    "ky_n_per_mm": 1e9,
                    "kz_n_per_mm": 1e9,
                    "krx_nmm_per_rad": 1e12,
                    "kry_nmm_per_rad": 1e12,
                    "krz_nmm_per_rad": 1e12,
                },
                "source": "test fixture",
                "verified": True,
            }
        ],
        "limits": {"safety_factor": 3, "max_deflection_mm": 100},
    }


def test_simply_supported_uniform_beam_matches_closed_form() -> None:
    length = 1000.0
    load = 2.0
    data = base_data()
    data.update(
        {
            "nodes": [
                {"id": "N1", "x_mm": 0, "y_mm": 0, "z_mm": 0, "support": {"dx": True, "dy": True, "dz": True}},
                {"id": "N2", "x_mm": length, "y_mm": 0, "z_mm": 0, "support": {"dy": True, "dz": True, "rx": True}},
            ],
            "members": [
                {"id": "M1", "node_i": "N1", "node_j": "N2", "material": "steel", "section": "section", "connection_i": "rigid", "connection_j": "rigid"}
            ],
            "load_cases": [
                {
                    "id": "uniform",
                    "description": "uniform load",
                    "include_self_weight": False,
                    "member_distributed_loads": [{"member": "M1", "direction": "FY", "start_n_per_mm": -load, "end_n_per_mm": -load}],
                }
            ],
        }
    )
    model = StructuralModel.model_validate(data)
    solver = _build_solver(model)
    solver.analyze_linear(log=False)
    member = solver.members["M1"]
    expected_moment = load * length**2 / 8
    expected_deflection = 5 * load * length**4 / (384 * 200000 * 2_000_000)
    peak_moment = max(abs(member.max_moment("Mz", "uniform")), abs(member.min_moment("Mz", "uniform")))
    assert peak_moment == pytest.approx(expected_moment, rel=0.01)
    assert abs(member.min_deflection("dy", "uniform")) == pytest.approx(expected_deflection, rel=0.01)
    assert solver.nodes["N1"].RxnFY["uniform"] == pytest.approx(load * length / 2, rel=0.01)
    assert solver.nodes["N2"].RxnFY["uniform"] == pytest.approx(load * length / 2, rel=0.01)


def test_cantilever_tip_load_matches_closed_form() -> None:
    length = 800.0
    force = 500.0
    data = base_data()
    data.update(
        {
            "nodes": [
                {"id": "N1", "x_mm": 0, "y_mm": 0, "z_mm": 0, "support": {"dx": True, "dy": True, "dz": True, "rx": True, "ry": True, "rz": True}},
                {"id": "N2", "x_mm": length, "y_mm": 0, "z_mm": 0},
            ],
            "members": [
                {"id": "M1", "node_i": "N1", "node_j": "N2", "material": "steel", "section": "section", "connection_i": "rigid", "connection_j": "rigid"}
            ],
            "load_cases": [
                {"id": "tip", "description": "tip load", "include_self_weight": False, "nodal_loads": [{"node": "N2", "fy_n": -force}]}
            ],
        }
    )
    model = StructuralModel.model_validate(data)
    solver = _build_solver(model)
    solver.analyze_linear(log=False)
    expected_deflection = force * length**3 / (3 * 200000 * 2_000_000)
    assert abs(solver.nodes["N2"].DY["tip"]) == pytest.approx(expected_deflection, rel=0.01)
    assert abs(solver.nodes["N1"].RxnMZ["tip"]) == pytest.approx(force * length, rel=0.01)


def test_portal_frame_reactions_are_symmetric_and_in_equilibrium() -> None:
    data = base_data()
    data.update(
        {
            "nodes": [
                {"id": "BL", "x_mm": 0, "y_mm": 0, "z_mm": 0, "support": {"dx": True, "dy": True, "dz": True, "rx": True, "ry": True, "rz": True}},
                {"id": "BR", "x_mm": 1000, "y_mm": 0, "z_mm": 0, "support": {"dx": True, "dy": True, "dz": True, "rx": True, "ry": True, "rz": True}},
                {"id": "TL", "x_mm": 0, "y_mm": 700, "z_mm": 0},
                {"id": "TR", "x_mm": 1000, "y_mm": 700, "z_mm": 0},
            ],
            "members": [
                {"id": "L", "node_i": "BL", "node_j": "TL", "material": "steel", "section": "section", "connection_i": "rigid", "connection_j": "rigid"},
                {"id": "R", "node_i": "BR", "node_j": "TR", "material": "steel", "section": "section", "connection_i": "rigid", "connection_j": "rigid"},
                {"id": "T", "node_i": "TL", "node_j": "TR", "material": "steel", "section": "section", "connection_i": "rigid", "connection_j": "rigid"},
            ],
            "load_cases": [
                {"id": "gravity", "description": "symmetric", "include_self_weight": False, "nodal_loads": [{"node": "TL", "fy_n": -500}, {"node": "TR", "fy_n": -500}]}
            ],
        }
    )
    solver = _build_solver(StructuralModel.model_validate(data))
    solver.analyze_linear(log=False)
    left = solver.nodes["BL"].RxnFY["gravity"]
    right = solver.nodes["BR"].RxnFY["gravity"]
    assert left == pytest.approx(right, rel=1e-6)
    assert left + right == pytest.approx(1000, rel=1e-6)
