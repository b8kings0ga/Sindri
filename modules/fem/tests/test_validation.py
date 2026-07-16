from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from sindri_fem.models import StructuralModel, load_model


DEMO = Path(__file__).parents[1] / "examples" / "3030-workbench.yaml"


def test_unknown_node_reference_is_invalid() -> None:
    data = load_model(DEMO).model_dump()
    data["members"][0]["node_j"] = "missing"
    with pytest.raises(ValidationError, match="unknown node"):
        StructuralModel.model_validate(data)


def test_duplicate_ids_are_invalid() -> None:
    data = load_model(DEMO).model_dump()
    data["nodes"][1]["id"] = data["nodes"][0]["id"]
    with pytest.raises(ValidationError, match="duplicate node id"):
        StructuralModel.model_validate(data)


def test_units_are_fixed() -> None:
    data = load_model(DEMO).model_dump()
    data["metadata"]["units"] = "m-kN-Pa"
    with pytest.raises(ValidationError):
        StructuralModel.model_validate(data)
