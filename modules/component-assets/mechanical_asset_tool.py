from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[2]
ASSET_ROOT = ROOT / "assets" / "mechanical"
ID_RE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")
REV_RE = re.compile(r"^\d+\.\d+\.\d+$")


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def atomic_write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_bytes(value)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def split_ref(value: str) -> tuple[str, str | None]:
    asset_id, marker, revision = value.partition("@")
    if not ID_RE.fullmatch(asset_id) or (marker and not REV_RE.fullmatch(revision)):
        raise ValueError("asset reference must be <asset-id>[@<semver>]")
    return asset_id, revision if marker else None


def asset_directories(root: Path = ASSET_ROOT) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(path.parent for path in root.glob("*/*/*/asset.json"))


def load_packages(root: Path = ASSET_ROOT) -> list[dict[str, Any]]:
    return [{**json.loads((directory / "asset.json").read_text()), "directory": directory} for directory in asset_directories(root)]


def public_asset(asset: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in asset.items() if key != "directory"}


def inspect_asset(reference: str, root: Path = ASSET_ROOT) -> dict[str, Any]:
    """Return the immutable metadata plus the public engineering documents.

    Search results stay deliberately small.  Agent-led research needs the actual
    geometry, engineering, compatibility and provenance documents before it can
    compare or lock a part, so `show` and `compare` use this expanded view.
    """
    asset = find_asset(reference, root)
    directory = asset["directory"]
    return {
        **public_asset(asset),
        "ref": f"{asset['asset_id']}@{asset['revision']}",
        "geometry_document": _document(directory / asset["geometry"]),
        "engineering_document": _document(directory / asset["engineering"]),
        "compatibility_document": _document(directory / asset["compatibility"]),
        "sources_document": _document(directory / asset["sources"]),
    }


def expected_directory(asset: dict[str, Any], root: Path = ASSET_ROOT) -> Path:
    return root / asset["manufacturer_slug"] / asset["model_slug"] / asset["revision"]


def repository_path(path: Path, root: Path = ASSET_ROOT) -> str:
    resolved = path.resolve()
    base = ROOT if resolved.is_relative_to(ROOT) else root.resolve()
    return resolved.relative_to(base).as_posix()


def _document(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    value = json.loads(raw) if path.suffix == ".json" else yaml.safe_load(raw)
    if not isinstance(value, dict):
        raise ValueError(f"mechanical asset document must be an object: {path.name}")
    return value


def validate_package(directory: Path, seen: set[str], root: Path) -> dict[str, Any]:
    asset = json.loads((directory / "asset.json").read_text())
    required = {
        "schema_version", "domain", "asset_id", "revision", "manufacturer", "manufacturer_slug",
        "model", "model_slug", "category", "status", "description", "geometry", "engineering",
        "compatibility", "preview", "model_file", "sources", "files",
    }
    missing = sorted(required - set(asset))
    if missing:
        raise ValueError(f"{directory}: missing mechanical asset fields: {', '.join(missing)}")
    ref = f"{asset['asset_id']}@{asset['revision']}"
    if asset["domain"] != "mechanical" or not ID_RE.fullmatch(asset["asset_id"]) or not REV_RE.fullmatch(asset["revision"]):
        raise ValueError(f"invalid mechanical asset identity: {ref}")
    if ref in seen:
        raise ValueError(f"duplicate asset revision: {ref}")
    seen.add(ref)
    if directory.resolve() != expected_directory(asset, root).resolve():
        raise ValueError(f"asset directory does not match metadata: {ref}")
    if asset["status"] not in {"GENERATED_UNVERIFIED", "SOURCE_VERIFIED", "MISSING_ASSET"}:
        raise ValueError(f"invalid mechanical asset status: {ref}")
    for key in ("geometry", "engineering", "compatibility", "preview", "model_file", "sources"):
        value = asset[key]
        if not isinstance(value, str) or Path(value).is_absolute() or ".." in Path(value).parts or not (directory / value).is_file():
            raise ValueError(f"missing or unsafe {key}: {ref}")
    for record in asset["files"]:
        file = directory / record.get("path", "")
        if not file.is_file() or file.stat().st_size != record.get("bytes") or digest_file(file) != record.get("sha256"):
            raise ValueError(f"asset file hash changed: {ref}:{record.get('path')}")
    geometry = _document(directory / asset["geometry"])
    compatibility = _document(directory / asset["compatibility"])
    for reference in compatibility.get("requires", []) + list(compatibility.get("members", {}).values()):
        split_ref(reference)
    if not geometry.get("kind"):
        raise ValueError(f"mechanical asset geometry has no kind: {ref}")
    return {**asset, "directory": directory}


def catalog_value(root: Path = ASSET_ROOT) -> dict[str, Any]:
    seen: set[str] = set()
    assets = [validate_package(directory, seen, root) for directory in asset_directories(root)]
    assets.sort(key=lambda item: (item["asset_id"], tuple(int(value) for value in item["revision"].split("."))))
    refs = {f"{item['asset_id']}@{item['revision']}" for item in assets}
    for asset in assets:
        compatibility = _document(asset["directory"] / asset["compatibility"])
        for reference in compatibility.get("requires", []) + list(compatibility.get("members", {}).values()):
            if reference not in refs:
                raise ValueError(f"mechanical asset {asset['asset_id']} references missing asset: {reference}")
    return {
        "schema_version": "1.0",
        "domain": "mechanical",
        "assets": [{
            "ref": f"{item['asset_id']}@{item['revision']}",
            "asset_id": item["asset_id"],
            "revision": item["revision"],
            "manufacturer": item["manufacturer"],
            "model": item["model"],
            "category": item["category"],
            "status": item["status"],
            "description": item["description"],
            "path": repository_path(expected_directory(item, root), root),
            "search": item.get("search", {}),
        } for item in assets],
    }


def rebuild_catalog(root: Path = ASSET_ROOT) -> dict[str, Any]:
    value = catalog_value(root)
    atomic_write(root / "catalog.json", json_bytes(value))
    return value


def validate_catalog(root: Path = ASSET_ROOT) -> dict[str, Any]:
    value = catalog_value(root)
    catalog = root / "catalog.json"
    if not catalog.is_file() or json.loads(catalog.read_text()) != value:
        raise ValueError("central mechanical asset catalog is missing or stale")
    return {"status": "valid", "domain": "mechanical", "assets": len(value["assets"]), "catalog_sha256": digest_file(catalog)}


def find_asset(reference: str, root: Path = ASSET_ROOT) -> dict[str, Any]:
    asset_id, revision = split_ref(reference)
    matches = [item for item in load_packages(root) if item["asset_id"] == asset_id and (revision is None or item["revision"] == revision)]
    if not matches:
        raise ValueError(f"asset not found: {reference}")
    return sorted(matches, key=lambda item: tuple(int(value) for value in item["revision"].split(".")), reverse=True)[0]


def search_assets(requirements: dict[str, Any], root: Path = ASSET_ROOT) -> dict[str, Any]:
    matches, rejected = [], []
    for asset in load_packages(root):
        search = asset.get("search", {})
        reasons = []
        for key in ("category", "series", "slot_width_mm", "thread"):
            if key in requirements and (asset.get(key) if key == "category" else search.get(key)) != requirements[key]:
                reasons.append(key)
        compatible = set(requirements.get("compatible_with", []))
        declared = set(_document(asset["directory"] / asset["compatibility"]).get("compatible_with", []))
        if compatible and not compatible <= declared:
            reasons.append("compatible_with")
        envelope = requirements.get("max_envelope_mm")
        actual = search.get("envelope_mm")
        if envelope and (not isinstance(actual, list) or len(actual) != len(envelope) or any(a > b for a, b in zip(actual, envelope))):
            reasons.append("max_envelope_mm")
        record = {"ref": f"{asset['asset_id']}@{asset['revision']}", "category": asset["category"], "status": asset["status"], "description": asset["description"]}
        (rejected if reasons else matches).append({**record, **({"reasons": reasons} if reasons else {})})
    def selection_order(item: dict[str, Any]) -> tuple[Any, ...]:
        asset_id, revision = split_ref(item["ref"])
        newest_first = tuple(-value for value in (int(part) for part in revision.split(".")))
        return item["status"] != "SOURCE_VERIFIED", asset_id, newest_first

    matches.sort(key=selection_order)
    return {"status": "matched" if matches else "acquisition_required", "domain": "mechanical", "selected": matches[0] if matches else None, "matches": matches, "rejected": rejected}


def _safe_local_file(value: str, specification: Path) -> Path:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("mechanical acquisition files must be relative to the source specification")
    resolved = (specification.parent / path).resolve()
    if not resolved.is_file() or not resolved.is_relative_to(specification.parent.resolve()):
        raise ValueError(f"mechanical acquisition file is missing or unsafe: {value}")
    return resolved


def acquire(specification: Path, root: Path = ASSET_ROOT) -> dict[str, Any]:
    spec = json.loads(specification.read_text())
    required = {"asset_id", "revision", "manufacturer", "manufacturer_slug", "model", "model_slug", "category", "description", "files"}
    missing = sorted(required - set(spec))
    if missing:
        raise ValueError(f"mechanical source specification is missing: {', '.join(missing)}")
    split_ref(f"{spec['asset_id']}@{spec['revision']}")
    if not ID_RE.fullmatch(spec["manufacturer_slug"]) or not ID_RE.fullmatch(spec["model_slug"]):
        raise ValueError("mechanical asset manufacturer and model slugs are invalid")
    target = root / spec["manufacturer_slug"] / spec["model_slug"] / spec["revision"]
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("mechanical asset target escapes central library")
    if target.exists():
        raise ValueError(f"asset revision already exists: {spec['asset_id']}@{spec['revision']}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{spec['revision']}-", dir=target.parent))
    installed = False
    try:
        names = {"geometry", "engineering", "compatibility", "preview", "model_file", "sources"}
        if set(spec["files"]) != names:
            raise ValueError("mechanical acquisition must provide geometry, engineering, compatibility, preview, model_file and sources")
        for name, value in spec["files"].items():
            source = _safe_local_file(value, specification)
            destination = {"preview": "preview.glb", "model_file": "model.step"}.get(name, f"{name}.yaml")
            shutil.copy2(source, staging / destination)
        tracked = sorted(staging.iterdir())
        records = [{"path": path.name, "bytes": path.stat().st_size, "sha256": digest_file(path)} for path in tracked]
        asset = {
            "schema_version": "1.0", "domain": "mechanical", "asset_id": spec["asset_id"], "revision": spec["revision"],
            "manufacturer": spec["manufacturer"], "manufacturer_slug": spec["manufacturer_slug"], "model": spec["model"], "model_slug": spec["model_slug"],
            "category": spec["category"], "status": spec.get("status", "GENERATED_UNVERIFIED"), "description": spec["description"],
            "geometry": "geometry.yaml", "engineering": "engineering.yaml", "compatibility": "compatibility.yaml",
            "preview": "preview.glb", "model_file": "model.step", "sources": "sources.yaml", "search": spec.get("search", {}), "files": records,
        }
        atomic_write(staging / "asset.json", json_bytes(asset))
        os.replace(staging, target)
        installed = True
        rebuild_catalog(root)
        return {"status": "acquired", "domain": "mechanical", "ref": f"{spec['asset_id']}@{spec['revision']}", "path": repository_path(target, root)}
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        if installed:
            shutil.rmtree(target, ignore_errors=True)
            if asset_directories(root):
                rebuild_catalog(root)
            else:
                (root / "catalog.json").unlink(missing_ok=True)
        raise


def refresh(reference: str, specification: Path, root: Path = ASSET_ROOT) -> dict[str, Any]:
    existing = find_asset(reference, root)
    spec = json.loads(specification.read_text())
    for key in ("asset_id", "manufacturer", "manufacturer_slug", "model", "model_slug", "category", "description", "status", "search"):
        spec.setdefault(key, existing.get(key))
    if "revision" not in spec:
        major, minor, patch = (int(value) for value in existing["revision"].split("."))
        spec["revision"] = f"{major}.{minor}.{patch + 1}"
    if "files" not in spec:
        spec["files"] = {key: str((existing["directory"] / existing[key]).resolve()) for key in ("geometry", "engineering", "compatibility", "preview", "model_file", "sources")}
        raise ValueError("mechanical refresh requires reviewed local files; existing immutable files are not silently reused")
    temporary = Path(tempfile.mkstemp(suffix=".json", dir=specification.parent)[1])
    try:
        atomic_write(temporary, json_bytes(spec))
        return acquire(temporary, root)
    finally:
        temporary.unlink(missing_ok=True)
