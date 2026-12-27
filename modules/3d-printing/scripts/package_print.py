from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


MODULE_DIR = Path(__file__).resolve().parents[1]
ROOT = MODULE_DIR.parents[1]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def repo_path(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def resolve_repo_path(value: str | Path, *, base: Path, label: str) -> Path:
    candidate = Path(value)
    resolved = candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()
    try:
        resolved.relative_to(ROOT)
    except ValueError as exc:
        raise ValueError(f"{label} must stay inside the Sindri repository") from exc
    return resolved


def read_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is missing or invalid: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def artifact_path(record: object, *, label: str) -> Path:
    if not isinstance(record, dict):
        raise ValueError(f"CAD manifest is missing {label}")
    path = resolve_repo_path(record.get("path") or "", base=ROOT, label=label)
    if not path.is_file():
        raise ValueError(f"{label} does not exist: {path}")
    actual_size = path.stat().st_size
    actual_hash = sha256_file(path)
    if int(record.get("bytes") or -1) != actual_size or record.get("sha256") != actual_hash:
        raise ValueError(f"{label} hash or size does not match the CAD manifest")
    return path


def bbox_size(value: object) -> list[float]:
    if not isinstance(value, dict):
        raise ValueError("CAD part is missing a bounding box")
    minimum = value.get("min")
    maximum = value.get("max")
    if not (
        isinstance(minimum, list)
        and isinstance(maximum, list)
        and len(minimum) == 3
        and len(maximum) == 3
    ):
        raise ValueError("CAD part bounding box must contain min/max triplets")
    result = [float(maximum[index]) - float(minimum[index]) for index in range(3)]
    if any(size <= 0 for size in result):
        raise ValueError("CAD part bounding box must describe non-empty geometry")
    return result


def bambu_runtime() -> tuple[Path, Path, Path, Path]:
    studio = Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")
    machine = Path("/Applications/BambuStudio.app/Contents/Resources/profiles/BBL/machine/Bambu Lab A1 mini 0.4 nozzle.json")
    process = MODULE_DIR / "config/bambu/a1mini-pla-efficient-support.json"
    filament = MODULE_DIR / "config/bambu/a1mini-generic-pla.json"
    return studio, machine, process, filament


def xml_metadata(element: ET.Element) -> dict[str, str]:
    return {
        str(item.get("key")): str(item.get("value") or "")
        for item in element.findall("metadata")
        if item.get("key")
    }


def numeric(value: object) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def plate_index(value: object, fallback: int) -> int:
    number = numeric(value)
    return int(number) if number is not None and number > 0 else fallback


def instance_part_id(name: str) -> str:
    stem = Path(name).name
    if stem.lower().endswith(".stl"):
        stem = stem[:-4]
    base, separator, ordinal = stem.rpartition("-")
    return base if separator and base and ordinal.isdigit() else stem


def grouped_instances(names: list[str]) -> list[dict[str, Any]]:
    grouped: dict[str, list[str]] = {}
    for name in names:
        grouped.setdefault(instance_part_id(name), []).append(name)
    return [
        {"id": part_id, "quantity": len(instances), "instances": instances}
        for part_id, instances in grouped.items()
    ]


def bambu_project_summary(path: Path, result_plates: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(path) as archive:
            model = ET.fromstring(archive.read("3D/3dmodel.model"))
            try:
                model_settings = ET.fromstring(archive.read("Metadata/model_settings.config"))
            except (KeyError, ET.ParseError):
                model_settings = None
            try:
                slice_info = ET.fromstring(archive.read("Metadata/slice_info.config"))
            except (KeyError, ET.ParseError):
                slice_info = None
    except (KeyError, OSError, ET.ParseError, zipfile.BadZipFile) as exc:
        raise ValueError(f"Bambu project does not contain a readable 3MF build: {path}") from exc

    build = model.find("{*}build")
    build_object_ids = [str(item.get("objectid") or "") for item in build.findall("{*}item")] if build is not None else []

    object_names: dict[str, str] = {}
    model_plates: dict[int, list[str]] = {}
    assigned_object_ids: list[str] = []
    if model_settings is not None:
        for item in model_settings.findall("object"):
            object_id = str(item.get("id") or "")
            metadata = xml_metadata(item)
            part = item.find("part")
            part_metadata = xml_metadata(part) if part is not None else {}
            name = metadata.get("name") or part_metadata.get("name") or f"object-{object_id}"
            object_names[object_id] = Path(name).name
        for fallback, item in enumerate(model_settings.findall("plate"), 1):
            index = plate_index(xml_metadata(item).get("plater_id"), fallback)
            names: list[str] = []
            for instance in item.findall("model_instance"):
                object_id = xml_metadata(instance).get("object_id", "")
                assigned_object_ids.append(object_id)
                names.append(object_names.get(object_id, f"object-{object_id}"))
            model_plates[index] = names

    sliced_plates: dict[int, dict[str, Any]] = {}
    if slice_info is not None:
        for fallback, item in enumerate(slice_info.findall("plate"), 1):
            metadata = xml_metadata(item)
            index = plate_index(metadata.get("index"), fallback)
            names = [
                Path(str(obj.get("name"))).name
                for obj in item.findall("object")
                if obj.get("name") and str(obj.get("skipped") or "false").lower() != "true"
            ]
            filament_values = [numeric(filament.get("used_g")) for filament in item.findall("filament")]
            filament_grams = sum(value for value in filament_values if value is not None)
            sliced_plates[index] = {
                "instanceNames": names,
                "estimatedTimeSeconds": numeric(metadata.get("prediction")),
                "estimatedFilamentGrams": filament_grams if any(value is not None for value in filament_values) else numeric(metadata.get("weight")),
            }

    result_summaries: dict[int, dict[str, Any]] = {}
    for fallback, item in enumerate(result_plates or [], 1):
        index = plate_index(
            item.get("plate_index") or item.get("plateIndex") or item.get("plate_id") or item.get("index"),
            fallback,
        )
        names = [
            Path(str(obj.get("name"))).name
            for obj in item.get("objects") or []
            if isinstance(obj, dict) and obj.get("name")
        ]
        filament_values = [
            numeric(filament.get("total_used_g"))
            for filament in item.get("filaments") or []
            if isinstance(filament, dict)
        ]
        result_summaries[index] = {
            "instanceNames": names,
            "estimatedTimeSeconds": numeric(item.get("total_predication")),
            "estimatedFilamentGrams": sum(value for value in filament_values if value is not None)
            if any(value is not None for value in filament_values)
            else None,
        }

    indices = sorted(set(model_plates) | set(sliced_plates) | set(result_summaries))
    plates: list[dict[str, Any]] = []
    for index in indices:
        sliced = sliced_plates.get(index) or result_summaries.get(index) or {}
        fallback = result_summaries.get(index) or {}
        instance_names = model_plates.get(index) or sliced.get("instanceNames") or fallback.get("instanceNames") or []
        sliced_names = sliced.get("instanceNames") or fallback.get("instanceNames") or []
        time_seconds = sliced.get("estimatedTimeSeconds")
        if time_seconds is None:
            time_seconds = fallback.get("estimatedTimeSeconds")
        filament_grams = sliced.get("estimatedFilamentGrams")
        if filament_grams is None:
            filament_grams = fallback.get("estimatedFilamentGrams")
        plates.append(
            {
                "index": index,
                "objectCount": len(instance_names),
                "slicedObjectCount": len(sliced_names),
                "instanceNames": instance_names,
                "parts": grouped_instances(instance_names),
                "estimatedTimeSeconds": round(time_seconds) if time_seconds is not None else None,
                "estimatedFilamentGrams": round(filament_grams, 3) if filament_grams is not None else None,
            }
        )

    assigned_object_count = sum(len(names) for names in model_plates.values()) if model_plates else sum(
        plate["objectCount"] for plate in plates
    )
    sliced_object_count = sum(plate["slicedObjectCount"] for plate in plates)
    if model_settings is not None:
        assigned_counts = Counter(assigned_object_ids)
        unassigned_instances: list[str] = []
        for object_id in build_object_ids:
            if assigned_counts[object_id] > 0:
                assigned_counts[object_id] -= 1
            else:
                unassigned_instances.append(object_names.get(object_id, f"object-{object_id}"))
    else:
        unassigned_instances = [
            f"unresolved-build-instance-{index:03d}"
            for index in range(1, max(0, len(build_object_ids) - assigned_object_count) + 1)
        ]

    return {
        "objectCount": len(build_object_ids),
        "assignedObjectCount": assigned_object_count,
        "slicedObjectCount": sliced_object_count,
        "unassignedObjectCount": len(unassigned_instances),
        "unassignedInstances": unassigned_instances,
        "plates": plates,
    }


def bambu_project_object_count(path: Path) -> int:
    return int(bambu_project_summary(path)["objectCount"])


def build_bambu_project(parts: list[dict[str, Any]], target: Path) -> dict[str, Any]:
    studio, machine, process, filament = bambu_runtime()
    missing = [str(path) for path in (studio, machine, process, filament) if not path.is_file()]
    if missing:
        return {
            "valid": False,
            "status": "UNAVAILABLE",
            "slicer": "Bambu Studio 2.7.1.62",
            "reason": f"Real slicing prerequisites are missing: {', '.join(missing)}",
        }
    with tempfile.TemporaryDirectory(prefix="sindri-slice-validation-") as temporary_name:
        temporary = Path(temporary_name)
        inputs = temporary / "inputs"
        inputs.mkdir()
        sources: list[Path] = []
        for part in parts:
            for index in range(1, int(part["quantity"]) + 1):
                instance = inputs / f"{part['id']}-{index:03d}.stl"
                shutil.copyfile(part["stl"], instance)
                sources.append(instance)
        export_name = "print-kit.3mf"
        result = subprocess.run(
            [
                str(studio),
                "--debug=2",
                "--load-settings", f"{machine};{process}",
                "--load-filaments", str(filament),
                "--orient=0",
                "--arrange=1",
                "--ensure-on-bed",
                "--slice=0",
                "--export-3mf", export_name,
                "--outputdir", str(temporary),
                *[str(source) for source in sources],
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=300,
            check=False,
        )
        result_file = temporary / "result.json"
        payload = read_object(result_file, "Bambu Studio result") if result_file.is_file() else {}
        plates = [plate for plate in payload.get("sliced_plates") or [] if isinstance(plate, dict)]
        warnings = [str(plate.get("warning_message") or "").strip() for plate in plates]
        warnings = [warning for warning in warnings if warning]
        exported = temporary / export_name
        expected_object_count = len(sources)
        project_summary = bambu_project_summary(exported, plates) if exported.is_file() else {
            "objectCount": 0,
            "assignedObjectCount": 0,
            "slicedObjectCount": 0,
            "unassignedObjectCount": 0,
            "unassignedInstances": [],
            "plates": [],
        }
        project_object_count = int(project_summary["objectCount"])
        assigned_object_count = int(project_summary["assignedObjectCount"])
        sliced_object_count = int(project_summary["slicedObjectCount"])
        unassigned_instances = list(project_summary["unassignedInstances"])
        plate_summaries = list(project_summary["plates"])
        valid = (
            result.returncode == 0
            and payload.get("return_code") == 0
            and bool(plate_summaries)
            and not warnings
            and exported.is_file()
            and exported.stat().st_size > 0
            and project_object_count == expected_object_count
            and assigned_object_count == project_object_count
            and sliced_object_count == assigned_object_count
        )
        reason = None
        if not valid:
            if exported.is_file() and project_object_count != expected_object_count:
                reason = (
                    "Bambu project object count does not match the declared quantity: "
                    f"expected={expected_object_count}, project={project_object_count}"
                )
            elif unassigned_instances:
                reason = (
                    "Bambu project contains build instances that were not assigned to a plate: "
                    f"count={len(unassigned_instances)}, instances={', '.join(unassigned_instances)}"
                )
            elif sliced_object_count != assigned_object_count:
                reason = (
                    "Bambu sliced object count does not match the plate assignments: "
                    f"assigned={assigned_object_count}, sliced={sliced_object_count}"
                )
            else:
                reason = payload.get("error_string")
            if not reason and warnings:
                reason = "; ".join(warnings)
            if not reason:
                reason = (result.stderr or result.stdout).strip()[-1200:]
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(exported, target)
        validation_warnings = list(warnings)
        if reason and reason not in validation_warnings:
            validation_warnings.append(reason)
        time_values = [plate["estimatedTimeSeconds"] for plate in plate_summaries if plate["estimatedTimeSeconds"] is not None]
        filament_values = [plate["estimatedFilamentGrams"] for plate in plate_summaries if plate["estimatedFilamentGrams"] is not None]
        return {
            "valid": valid,
            "status": "PASSED" if valid else "FAILED",
            "slicer": "Bambu Studio 2.7.1.62",
            "returnCode": payload.get("return_code", result.returncode),
            "reason": reason,
            "plateCount": len(plate_summaries),
            "objectCount": project_object_count,
            "expectedObjectCount": expected_object_count,
            "assignedObjectCount": assigned_object_count,
            "slicedObjectCount": sliced_object_count,
            "unassignedObjectCount": len(unassigned_instances),
            "unassignedInstances": unassigned_instances,
            "plates": plate_summaries,
            "estimatedTimeSeconds": round(sum(time_values)) if time_values else None,
            "estimatedFilamentGrams": round(sum(filament_values), 3) if filament_values else None,
            "warnings": validation_warnings,
        }


def nested_file_record(path: Path, package_root: Path) -> dict[str, Any]:
    return {
        "path": path.resolve().relative_to(package_root.resolve()).as_posix(),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def package(printing_path: Path, cad_manifest_path: Path, output_dir: Path) -> dict[str, Any]:
    printing_path = resolve_repo_path(printing_path, base=Path.cwd(), label="printing specification")
    cad_manifest_path = resolve_repo_path(cad_manifest_path, base=Path.cwd(), label="CAD manifest")
    output_dir = resolve_repo_path(output_dir, base=Path.cwd(), label="printing output")
    printing = read_object(printing_path, "printing specification")
    manifest = read_object(cad_manifest_path, "CAD manifest")

    if printing.get("schema_version") != "2.0":
        raise ValueError("printing specification must use schema_version 2.0")
    if manifest.get("schemaVersion") != 1 or manifest.get("status") != "GENERATED_UNVERIFIED":
        raise ValueError("CAD manifest must be engineering.cad schema 1 GENERATED_UNVERIFIED")
    if manifest.get("validation", {}).get("partLabelsMatched") is not True:
        raise ValueError("CAD manifest did not pass the part-label gate")

    declared = printing.get("parts")
    generated = manifest.get("parts")
    if not isinstance(declared, list) or not declared or not isinstance(generated, list):
        raise ValueError("printing specification and CAD manifest must declare parts")
    declared_parts = {str(item.get("id")): item for item in declared if isinstance(item, dict)}
    generated_parts = {str(item.get("id")): item for item in generated if isinstance(item, dict)}
    if len(declared_parts) != len(declared) or len(generated_parts) != len(generated):
        raise ValueError("duplicate or invalid part IDs block print package generation")
    if set(declared_parts) != set(generated_parts):
        raise ValueError(
            "CAD and printing part IDs differ: "
            f"declared={sorted(declared_parts)}, generated={sorted(generated_parts)}"
        )
    for part_id, descriptor in declared_parts.items():
        if int(descriptor.get("quantity") or 0) != int(generated_parts[part_id].get("quantity") or 0):
            raise ValueError(f"CAD quantity does not match printing specification for {part_id}")

    envelope = printing.get("printer_envelope_mm")
    if not isinstance(envelope, list) or len(envelope) != 3:
        raise ValueError("printer_envelope_mm must contain three dimensions")
    envelope = [float(value) for value in envelope]
    checks = []
    for part_id in sorted(generated_parts):
        dimensions = bbox_size(generated_parts[part_id].get("bbox"))
        fits = all(dimensions[index] <= envelope[index] + 1e-6 for index in range(3))
        checks.append(
            {
                "partId": part_id,
                "quantity": int(generated_parts[part_id]["quantity"]),
                "dimensionsMm": [round(value, 6) for value in dimensions],
                "fitsPrinterEnvelope": fits,
            }
        )

    artifacts = manifest.get("artifacts") or {}
    three_mf = artifact_path(artifacts.get("threeMf"), label="CAD 3MF")
    glb = artifact_path(artifacts.get("glb"), label="CAD GLB")
    artifact_path(artifacts.get("step"), label="CAD STEP")
    artifact_path(artifacts.get("stl"), label="CAD STL")
    artifact_path(artifacts.get("topologyGlb"), label="CAD topology GLB")
    cad_manifest_hash = sha256_file(cad_manifest_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    print_kit = output_dir / "print-kit.3mf"
    preview = output_dir / "preview.glb"
    # Keep a standards-compliant package available when the local slicer runtime
    # is unavailable; a successful Bambu export below atomically replaces it.
    shutil.copyfile(three_mf, print_kit)
    shutil.copyfile(glb, preview)

    packaged_parts: list[dict[str, Any]] = []
    slicer_parts: list[dict[str, Any]] = []
    for part_id in sorted(declared_parts):
        generated_part = generated_parts[part_id]
        part_artifacts = generated_part.get("artifacts")
        if not isinstance(part_artifacts, dict):
            raise ValueError(f"CAD manifest is missing independent artifacts for {part_id}")
        sources = {
            "step": artifact_path(part_artifacts.get("step"), label=f"{part_id} STEP"),
            "stl": artifact_path(part_artifacts.get("stl"), label=f"{part_id} STL"),
            "threeMf": artifact_path(part_artifacts.get("threeMf"), label=f"{part_id} 3MF"),
        }
        if isinstance(part_artifacts.get("snapshot"), dict):
            sources["preview"] = artifact_path(part_artifacts.get("snapshot"), label=f"{part_id} snapshot")
        part_dir = output_dir / "parts" / part_id
        part_dir.mkdir(parents=True, exist_ok=True)
        names = {"step": "model.step", "stl": "model.stl", "threeMf": "model.3mf", "preview": "snapshot.png"}
        files: dict[str, dict[str, Any]] = {}
        for key, source in sources.items():
            destination = part_dir / names[key]
            shutil.copyfile(source, destination)
            files[key] = nested_file_record(destination, output_dir)
        quantity = int(declared_parts[part_id]["quantity"])
        packaged_parts.append(
            {
                "id": part_id,
                "quantity": quantity,
                "interface": declared_parts[part_id].get("interface", ""),
                "occurrenceId": generated_part.get("occurrenceId"),
                "bbox": generated_part.get("bbox"),
                "files": files,
            }
        )
        slicer_parts.append({"id": part_id, "quantity": quantity, "stl": part_dir / "model.stl"})

    geometry_valid = all(item["fitsPrinterEnvelope"] for item in checks)
    slice_validation = build_bambu_project(slicer_parts, print_kit)
    validation = {
        "schemaVersion": 2,
        "status": "GENERATED_UNVERIFIED",
        "valid": geometry_valid and slice_validation["valid"],
        "geometryValid": geometry_valid,
        "machine": "Bambu Lab A1 mini",
        "printerEnvelopeMm": envelope,
        "partLabelGate": True,
        "artifactIntegrity": True,
        "parts": checks,
        "slice_validation": slice_validation,
        "release": "UNVERIFIED_DO_NOT_PRINT",
    }
    validation_path = output_dir / "validation.json"
    validation_path.write_text(f"{json.dumps(validation, ensure_ascii=False, indent=2)}\n", encoding="utf-8")

    kit = {
        "schemaVersion": 2,
        "status": "GENERATED_UNVERIFIED",
        "generatedAt": datetime.now(UTC).isoformat(),
        "designId": printing.get("design_id"),
        "title": printing.get("title"),
        "revision": printing.get("revision"),
        "cadManifest": {
            "path": repo_path(cad_manifest_path),
            "sha256": cad_manifest_hash,
        },
        "parts": packaged_parts,
        "artifacts": {
            "threeMf": {
                "path": repo_path(print_kit),
                "bytes": print_kit.stat().st_size,
                "sha256": sha256_file(print_kit),
            },
            "previewGlb": {
                "path": repo_path(preview),
                "bytes": preview.stat().st_size,
                "sha256": sha256_file(preview),
            },
            "validation": {
                "path": repo_path(validation_path),
                "bytes": validation_path.stat().st_size,
                "sha256": sha256_file(validation_path),
            },
        },
        "release": "UNVERIFIED_DO_NOT_PRINT",
    }
    kit_path = output_dir / "kit.json"
    kit_path.write_text(f"{json.dumps(kit, ensure_ascii=False, indent=2)}\n", encoding="utf-8")
    return kit


def main() -> int:
    parser = argparse.ArgumentParser(prog="sindri-print-package")
    parser.add_argument("printing", type=Path)
    parser.add_argument("--cad-manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = package(args.printing, args.cad_manifest, args.out)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc)) from exc
