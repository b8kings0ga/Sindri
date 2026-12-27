from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_ASSET_ROOT = REPOSITORY_ROOT / "assets" / "mechanical"
DEFAULT_FRAME_SYSTEM = "sindri-reference.euro30-frame-system@1.1.0"
DEFAULT_PANEL = "sindri-reference.birch-marine-plywood-18@1.0.0"


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _document(path: Path) -> dict[str, Any]:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"mechanical asset document must be an object: {path}")
    return value


class MechanicalLibrary:
    def __init__(self, root: Path = DEFAULT_ASSET_ROOT):
        self.root = root.resolve()
        catalog_file = self.root / "catalog.json"
        if not catalog_file.is_file():
            raise ValueError("central mechanical asset catalog is missing")
        self.catalog_file = catalog_file
        catalog = json.loads(catalog_file.read_text())
        self.entries = {entry["ref"]: entry for entry in catalog.get("assets", [])}

    def load(self, reference: str) -> dict[str, Any]:
        if "@" not in reference or reference not in self.entries:
            raise ValueError(f"mechanical asset must use an available exact revision: {reference}")
        entry = self.entries[reference]
        entry_path = Path(entry["path"])
        directory = ((REPOSITORY_ROOT if entry_path.parts[:2] == ("assets", "mechanical") else self.root) / entry_path).resolve()
        if not directory.is_relative_to(self.root):
            raise ValueError(f"mechanical asset path escapes central library: {reference}")
        metadata = json.loads((directory / "asset.json").read_text())
        if f"{metadata.get('asset_id')}@{metadata.get('revision')}" != reference:
            raise ValueError(f"mechanical asset identity changed: {reference}")
        files = {}
        for record in metadata.get("files", []):
            file = (directory / record["path"]).resolve()
            if not file.is_relative_to(directory) or not file.is_file() or file.stat().st_size != record["bytes"] or _digest(file) != record["sha256"]:
                raise ValueError(f"mechanical asset file changed: {reference}:{record['path']}")
            files[record["path"]] = record
        result = {**metadata, "ref": reference, "directory": directory, "files_by_path": files}
        for key in ("geometry", "engineering", "compatibility", "sources"):
            result[f"{key}_document"] = _document(directory / metadata[key])
        return result

    def resolve_frame_system(self, frame_system_ref: str, panel_ref: str, overrides: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
        system = self.load(frame_system_ref)
        if system["category"] != "frame-system":
            raise ValueError("frame_system_asset must reference a frame-system Asset")
        members = dict(system["compatibility_document"].get("members", {}))
        members["panel"] = panel_ref
        unknown = sorted(set(overrides) - set(members))
        if unknown:
            raise ValueError(f"unknown frame Asset override roles: {', '.join(unknown)}")
        members.update(overrides)
        assets = {role: self.load(reference) for role, reference in members.items()}
        expected_categories = {
            "profile": "extrusion-profile", "corner_bracket": "corner-bracket", "t_nut": "t-nut", "bolt": "bolt",
            "panel_fastener": "panel-bracket", "leveling_foot": "leveling-foot", "compression_jack": "compression-jack",
            "wall_anchor": "wall-anchor-plate", "splice_plate": "splice-plate", "panel": "panel-stock",
        }
        for role, expected in expected_categories.items():
            if assets.get(role, {}).get("category") != expected:
                raise ValueError(f"frame-system role {role} must reference a {expected} Asset")
        profile = assets.get("profile")
        if not profile or profile["category"] != "extrusion-profile":
            raise ValueError("frame-system has no extrusion profile Asset")
        slot = profile["compatibility_document"].get("slot_width_mm")
        for role, asset in assets.items():
            compatible = asset["compatibility_document"]
            if compatible.get("slot_width_mm") not in (None, slot):
                raise ValueError(f"mechanical Asset {asset['ref']} is incompatible with profile slot width")
            if compatible.get("profile_series") not in (None, profile["compatibility_document"].get("profile_series")):
                raise ValueError(f"mechanical Asset {asset['ref']} is incompatible with profile series")
        joint_threads = {
            role: assets[role]["compatibility_document"].get("thread")
            for role in ("corner_bracket", "t_nut", "bolt")
            if assets[role]["compatibility_document"].get("thread") is not None
        }
        if len(set(joint_threads.values())) > 1:
            values = ", ".join(f"{role}={thread}" for role, thread in sorted(joint_threads.items()))
            raise ValueError(f"frame-system joint hardware threads are incompatible: {values}")
        lock_assets = []
        for role, asset in sorted(assets.items()):
            lock_assets.append({
                "role": role, "ref": asset["ref"], "status": asset["status"], "path": asset["directory"].relative_to(REPOSITORY_ROOT).as_posix(),
                "files": [{"path": item["path"], "bytes": item["bytes"], "sha256": item["sha256"]} for item in asset["files"]],
                "source": "override" if role in overrides else "frame-system" if role != "panel" else "request-default",
            })
        lock = {
            "schema_version": "1.0", "domain": "mechanical", "frame_system": frame_system_ref,
            "catalog": "assets/mechanical/catalog.json", "catalog_sha256": _digest(self.catalog_file), "assets": lock_assets,
        }
        return assets, lock
