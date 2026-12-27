from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[2]
PRESET_ROOT = ROOT / "assets" / "presets"
CATALOG = PRESET_ROOT / "catalog.json"
ID_RE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")
REV_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _split_ref(reference: str) -> tuple[str, str | None]:
    preset_id, marker, revision = reference.partition("@")
    if not ID_RE.fullmatch(preset_id) or (marker and not REV_RE.fullmatch(revision)):
        raise ValueError("preset reference must be <preset-id>[@<semver>]")
    return preset_id, revision if marker else None


def _directories(root: Path = PRESET_ROOT) -> list[Path]:
    return sorted(path.parent for path in root.glob("*/*/*/preset.json"))


def _load(directory: Path) -> dict[str, Any]:
    metadata = json.loads((directory / "preset.json").read_text(encoding="utf-8"))
    return {**metadata, "directory": directory}


def validate(root: Path = PRESET_ROOT) -> dict[str, Any]:
    seen: set[str] = set()
    packages = []
    for directory in _directories(root):
        preset = _load(directory)
        reference = f"{preset['preset_id']}@{preset['revision']}"
        _split_ref(reference)
        if reference in seen:
            raise ValueError(f"duplicate preset revision: {reference}")
        seen.add(reference)
        expected = root / "sindri" / preset["preset_id"].removeprefix("sindri.").replace(".", "-") / preset["revision"]
        if directory.resolve() != expected.resolve():
            raise ValueError(f"preset directory does not match identity: {reference}")
        policy = directory / preset["policy"]
        if not policy.is_file() or Path(preset["policy"]).is_absolute() or ".." in Path(preset["policy"]).parts:
            raise ValueError(f"preset policy is missing or unsafe: {reference}")
        document = yaml.safe_load(policy.read_text(encoding="utf-8"))
        if document.get("kind") != "constrained-product-preset" or document.get("structure", {}).get("hard_constraints", {}).get("require_explicit_members") is not True:
            raise ValueError(f"preset must constrain an Agent-authored explicit assembly: {reference}")
        for record in preset.get("files", []):
            file = directory / record.get("path", "")
            if not file.is_file() or file.stat().st_size != record.get("bytes") or _digest(file) != record.get("sha256"):
                raise ValueError(f"preset file changed: {reference}:{record.get('path')}")
        packages.append(preset)
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    expected_refs = sorted(f"{item['preset_id']}@{item['revision']}" for item in packages)
    actual_refs = sorted(item["ref"] for item in catalog.get("presets", []))
    if expected_refs != actual_refs:
        raise ValueError("preset catalog is missing or stale")
    return {"status": "valid", "presets": len(packages), "catalog_sha256": _digest(root / "catalog.json")}


def show(reference: str, root: Path = PRESET_ROOT) -> dict[str, Any]:
    preset_id, revision = _split_ref(reference)
    matches = [item for item in map(_load, _directories(root)) if item["preset_id"] == preset_id and (revision is None or item["revision"] == revision)]
    if not matches:
        raise ValueError(f"preset not found: {reference}")
    preset = sorted(matches, key=lambda item: tuple(map(int, item["revision"].split("."))), reverse=True)[0]
    policy = yaml.safe_load((preset["directory"] / preset["policy"]).read_text(encoding="utf-8"))
    return {key: value for key, value in preset.items() if key != "directory"} | {"ref": f"{preset['preset_id']}@{preset['revision']}", "policy_document": policy}


def search(requirements: dict[str, Any], root: Path = PRESET_ROOT) -> dict[str, Any]:
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    matches = []
    for preset in catalog.get("presets", []):
        searchable = preset.get("search", {})
        reasons = []
        for key, expected in requirements.items():
            actual = searchable.get(key)
            if isinstance(actual, list):
                if expected not in actual and not (isinstance(expected, list) and set(expected) <= set(actual)):
                    reasons.append(key)
            elif actual != expected:
                reasons.append(key)
        if not reasons:
            matches.append(preset)
    matches.sort(key=lambda item: (item.get("status") != "SOURCE_VERIFIED", item["ref"]))
    return {"status": "matched" if matches else "missing", "selected": matches[0] if matches else None, "matches": matches}
