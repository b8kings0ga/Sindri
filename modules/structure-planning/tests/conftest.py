from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).parents[1]


@pytest.fixture
def request_data() -> dict:
    return yaml.safe_load((ROOT / "examples/equipment-stand.yaml").read_text(encoding="utf-8"))


@pytest.fixture
def catalog_data() -> dict:
    return yaml.safe_load((ROOT / "catalog/common-t-slot-demo.yaml").read_text(encoding="utf-8"))


@pytest.fixture
def mutable_request(request_data: dict) -> dict:
    return copy.deepcopy(request_data)


@pytest.fixture
def mutable_catalog(catalog_data: dict) -> dict:
    return copy.deepcopy(catalog_data)
