from __future__ import annotations

import pytest

from sindri_structure.mechanical_assets import DEFAULT_FRAME_SYSTEM, DEFAULT_PANEL, MechanicalLibrary
from sindri_structure.mechanical_geometry import joint_hardware_shapes


def test_misumi_joint_has_two_bolts_and_two_t_nuts() -> None:
    library = MechanicalLibrary()
    assets, _ = library.resolve_frame_system(DEFAULT_FRAME_SYSTEM, DEFAULT_PANEL, {})
    joint = {
        "position_mm": [0, 0, 0],
        "rail_axis": 0,
        "support_axis": 1,
        "normal_axis": 2,
        "rail_sign": 1,
        "support_sign": 1,
        "normal_sign": 1,
        "profile_width_mm": 30,
    }
    shapes = joint_hardware_shapes(
        joint,
        assets["corner_bracket"]["geometry_document"]["parameters"],
        assets["bolt"]["geometry_document"]["parameters"],
        assets["t_nut"]["geometry_document"]["parameters"],
    )
    assert assets["corner_bracket"]["ref"] == "misumi.hblfsn6@1.0.0"
    assert assets["bolt"]["ref"] == "misumi.cbm6-12@1.0.0"
    assert assets["t_nut"]["ref"] == "misumi.hntt6-6@1.0.0"
    assert {name: len(items) for name, items in shapes.items()} == {"brackets": 1, "bolts": 2, "t_nuts": 2}
    assert all(shape.volume > 0 for items in shapes.values() for shape in items)


def test_mixed_m6_and_m8_joint_assets_are_rejected() -> None:
    with pytest.raises(ValueError, match="joint hardware threads are incompatible"):
        MechanicalLibrary().resolve_frame_system(
            DEFAULT_FRAME_SYSTEM,
            DEFAULT_PANEL,
            {"bolt": "sindri-reference.m8x16-bracket-bolt@1.0.0"},
        )
