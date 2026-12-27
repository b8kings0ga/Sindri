from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[2]


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def file_record(root: Path, path: Path) -> dict[str, object]:
    return {"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size, "sha256": sha256(path)}


def substitute_variables(value, variables: dict[str, object]):
    if isinstance(value, dict):
        if set(value) == {"$var"}:
            name = value["$var"]
            if name not in variables:
                raise ValueError(f"unknown electronics variable: {name}")
            return variables[name]
        return {key: substitute_variables(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute_variables(item, variables) for item in value]
    if isinstance(value, str):
        def replacement(match):
            name = match.group(1)
            if name not in variables:
                raise ValueError(f"unknown electronics variable: {name}")
            return str(variables[name])
        return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", replacement, value)
    return value


def load_specification(path: Path) -> dict:
    path = path.resolve()
    value = json.loads(path.read_text(encoding="utf-8"))
    variables_file = value.get("variables_file")
    if variables_file is not None:
        if not isinstance(variables_file, str) or Path(variables_file).is_absolute():
            raise ValueError("electronics variables_file must be relative")
        variables_path = (path.parent / variables_file).resolve()
        if not variables_path.is_file() or not variables_path.is_relative_to(path.parent.parent):
            raise ValueError("electronics variables_file is missing or unsafe")
        variables = json.loads(variables_path.read_text(encoding="utf-8"))
        if not isinstance(variables, dict):
            raise ValueError("electronics variables must be an object")
        value = substitute_variables(value, variables)
    required = {"schema_version", "design_id", "status", "asset_lock", "viewer", "diagram", "bom", "plan", "validation"}
    missing = sorted(required - value.keys())
    if missing:
        raise ValueError(f"electronics specification is missing: {', '.join(missing)}")
    if value["status"] not in {"DESIGNED_UNVERIFIED", "VERIFIED"}:
        raise ValueError("electronics specification status is invalid")
    return value


def load_asset_lock(specification_path: Path, spec: dict) -> tuple[dict, dict, Path]:
    lock_name = spec["asset_lock"]
    if not isinstance(lock_name, str) or Path(lock_name).is_absolute() or ".." in Path(lock_name).parts:
        raise ValueError("asset_lock must be a safe file beside the electronics specification")
    lock_file = (specification_path.parent / lock_name).resolve()
    if not lock_file.is_file() or not lock_file.is_relative_to(specification_path.parent):
        raise ValueError("electronics asset lock is missing or unsafe")
    lock = json.loads(lock_file.read_text(encoding="utf-8"))
    catalog_name = lock.get("catalog", "assets/electronics/catalog.json")
    if catalog_name != "assets/electronics/catalog.json":
        raise ValueError("asset lock must use the repository central electronics catalog")
    repository = REPOSITORY
    catalog_file = repository / catalog_name
    if not catalog_file.is_file():
        raise ValueError("central electronics catalog is missing")
    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    return lock, catalog, repository


def resolve_asset(reference: str, catalog: dict, repository: Path) -> tuple[dict, Path]:
    entry = next((item for item in catalog.get("components", []) if item.get("ref") == reference), None)
    if entry is None:
        raise ValueError(f"locked electronics asset does not exist: {reference}")
    package = (repository / entry["path"]).resolve()
    if not package.is_dir() or not package.is_relative_to(repository):
        raise ValueError(f"locked electronics asset path is unsafe: {reference}")
    component = json.loads((package / "component.json").read_text(encoding="utf-8"))
    if f"{component.get('asset_id')}@{component.get('revision')}" != reference:
        raise ValueError(f"locked electronics asset identity changed: {reference}")
    for record in component.get("files", []):
        file = (package / record.get("path", "")).resolve()
        if not file.is_file() or not file.is_relative_to(package) or file.stat().st_size != record.get("bytes") or sha256(file) != record.get("sha256"):
            raise ValueError(f"locked electronics asset file changed: {reference}:{record.get('path')}")
    return component, package


def package_output(reference: str) -> str:
    asset_id, revision = reference.split("@", 1)
    return f"component-assets/{asset_id}/{revision}"


def install_locked_assets(staging: Path, specification_path: Path, spec: dict) -> tuple[dict, dict, list[dict], dict, dict]:
    lock, catalog, repository = load_asset_lock(specification_path, spec)
    part_types = lock.get("part_types", {})
    instance_refs = lock.get("instances", {})
    bom_refs = lock.get("bom", {})
    part_ids = {part["id"] for part in spec["diagram"].get("parts", [])}
    unknown_instances = sorted(set(instance_refs) - part_ids)
    if unknown_instances:
        raise ValueError(f"asset lock has unknown diagram instances: {', '.join(unknown_instances)}")
    references = sorted(set(part_types.values()) | set(instance_refs.values()) | set(bom_refs.values()))
    installed = {}
    for reference in references:
        component, package = resolve_asset(reference, catalog, repository)
        destination = staging / package_output(reference)
        shutil.copytree(package, destination)
        installed[reference] = component

    viewer = json.loads(json.dumps(spec["viewer"]))
    boards = viewer.setdefault("viewer", {}).setdefault("boards", {})
    for part_type, reference in part_types.items():
        component = installed[reference]
        boards[part_type] = {
            "assetRef": reference,
            "asset": f"{package_output(reference)}/{component['appearance']}",
            "symbol": f"{package_output(reference)}/{component['symbol']}",
            "geometry": f"{package_output(reference)}/{component['pins']}",
        }
    instances = viewer.setdefault("viewer", {}).setdefault("instances", {})
    for part_id, reference in instance_refs.items():
        component = installed[reference]
        instances[part_id] = {
            "assetRef": reference,
            "asset": f"{package_output(reference)}/{component['appearance']}",
            "symbol": f"{package_output(reference)}/{component['symbol']}",
            "geometry": f"{package_output(reference)}/{component['pins']}",
        }

    enriched_bom = []
    for item in spec["bom"]["components"]:
        reference = bom_refs.get(item["id"])
        if reference:
            component = installed[reference]
            enriched_bom.append({**item, "asset_ref": reference, "asset_status": component["status"],
                                 "manufacturer": component["manufacturer"], "mpn": component["mpn"],
                                 "procurement": component.get("procurement", [])})
        else:
            asset_status = "SPECIFICATION_ONLY" if item.get("status") == "SPECIFICATION_ONLY" else "MISSING_ASSET"
            enriched_bom.append({**item, "asset_ref": None, "asset_status": asset_status,
                                 "manufacturer": None, "mpn": None, "procurement": []})

    lock_output = {"schema_version": "1.0", "design_id": spec["design_id"], "part_types": part_types, "instances": instance_refs, "bom": bom_refs,
                   "assets": [{"ref": reference, "status": installed[reference]["status"], "path": package_output(reference)} for reference in references]}
    catalog_output = {"schema_version": "1.0", "design_id": spec["design_id"], "components": [
        {"ref": reference, "manufacturer": installed[reference]["manufacturer"], "mpn": installed[reference]["mpn"],
         "category": installed[reference]["category"], "status": installed[reference]["status"],
         "package": installed[reference]["package"], "path": package_output(reference),
         "appearance_view": installed[reference].get("appearance_view", "unspecified"),
         "appearance": f"{package_output(reference)}/{installed[reference]['appearance']}",
         "procurement": installed[reference].get("procurement", []),
         "appearance_sha256": next(record["sha256"] for record in installed[reference]["files"] if record["path"] == installed[reference]["appearance"]),
         "used_by_part_types": sorted(key for key, value in part_types.items() if value == reference),
         "used_by_instances": sorted(key for key, value in instance_refs.items() if value == reference),
         "used_by_bom": sorted(key for key, value in bom_refs.items() if value == reference)}
        for reference in references
    ]}
    return viewer, lock_output, enriched_bom, catalog_output, installed


def validate_design(spec: dict) -> dict:
    diagram = spec["diagram"]
    viewer = spec["viewer"]
    bom = spec["bom"]
    rules = spec["validation"]
    parts = diagram.get("parts", [])
    connections = diagram.get("connections", [])
    part_ids = [part["id"] for part in parts]
    references = {reference for connection in connections for reference in connection[:2]}
    actual = {(connection[0], connection[1]) for connection in connections}
    expected = {tuple(pair) for pair in viewer["viewer"]["wiring"].get("expectedConnections", [])}
    unknown = sorted({reference.split(":", 1)[0] for reference in references} - set(part_ids))
    categories = bom.get("categories", [])
    category_ids = {item["id"] for item in categories}
    category_parts = bom.get("category_parts", {})
    checks = {
        "unique_part_ids": len(part_ids) == len(set(part_ids)),
        "all_connections_declared": actual == expected,
        "all_connection_parts_exist": not unknown,
        "bom_categories_represented": set(category_parts) == category_ids and all(set(ids) <= set(part_ids) for ids in category_parts.values()),
        "required_parts_defined": set(rules.get("required_part_ids", [])) <= set(part_ids),
        "required_interfaces_defined": set(rules.get("required_pin_refs", [])) <= references,
    }
    for name in rules.get("unverified_checks", []):
        checks[name] = False
    required_checks = {key: value for key, value in checks.items() if key not in set(rules.get("unverified_checks", []))}
    if not all(required_checks.values()):
        raise ValueError(f"electronics design failed validation: unknown={unknown}, checks={checks}")
    return {
        "schema_version": "1.0",
        "status": spec["status"],
        "generated": True,
        "statistics": {"parts": len(parts), "connections": len(connections), "bom_categories": len(categories), "bom_line_items": len(bom.get("components", []))},
        "checks": checks,
    }


def build(staging: Path, specification_path: Path) -> None:
    spec = load_specification(specification_path)
    validation = validate_design(spec)
    viewer, asset_lock, bom, component_catalog, installed = install_locked_assets(staging, specification_path, spec)
    write_json(staging / "plan.json", {"schema_version": "1.0", "status": spec["status"], **spec["plan"]})
    write_json(staging / "bom.json", {"schema_version": "1.0", "status": spec["status"], "categories": spec["bom"]["categories"], "components": bom})
    write_json(staging / "validation.json", validation)
    write_json(staging / "electronics-viewer.json", viewer)
    write_json(staging / "diagram.json", spec["diagram"])
    write_json(staging / "asset-lock.json", asset_lock)
    write_json(staging / "component-catalog.json", component_catalog)
    procurement = [{"ref": reference, "manufacturer": component["manufacturer"], "mpn": component["mpn"],
                    "status": component["status"], "entries": component.get("procurement", [])}
                   for reference, component in sorted(installed.items())]
    write_json(staging / "procurement.json", {"schema_version": "1.0", "price_and_stock": "not-tracked", "components": procurement})
    files = [file_record(staging, path) for path in sorted(staging.rglob("*")) if path.is_file()]
    write_json(staging / "electronics-kit.json", {"schema_version": "1.0", "design_id": spec["design_id"], "status": spec["status"], "files": files})


def atomic_directory(target: Path, specification_path: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{target.name}-", dir=target.parent))
    backup = target.parent / f".{target.name}.backup"
    try:
        build(temporary, specification_path)
        if backup.exists():
            shutil.rmtree(backup)
        if target.exists():
            os.replace(target, backup)
        os.replace(temporary, target)
        if backup.exists():
            shutil.rmtree(backup)
    except Exception:
        if target.exists() and backup.exists():
            shutil.rmtree(target)
        if backup.exists():
            os.replace(backup, target)
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a validated electronics package from a project-owned specification.")
    parser.add_argument("specification", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    specification = args.specification.resolve()
    atomic_directory(args.out.resolve(), specification)
    spec = load_specification(specification)
    print(json.dumps({"status": spec["status"], "design_id": spec["design_id"], "out": str(args.out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
