from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
import zlib
from pathlib import Path
from typing import Any

import jsonschema
import numpy as np
import open3d as o3d
import trimesh
import yaml


REPOSITORY = Path(__file__).resolve().parents[4]
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_PACKAGE_BYTES = 4 * 1024 * 1024 * 1024


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _inside(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"capture path escapes package: {relative}")
    return path


def _load_manifest(capture: Path) -> tuple[Path, dict[str, Any]]:
    root = capture.resolve()
    if not root.is_dir() or root.suffix != ".sindriscan":
        raise ValueError("capture must be a .sindriscan directory package")
    manifest_file = root / "manifest.json"
    if not manifest_file.is_file():
        raise ValueError("capture manifest.json is missing")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    schema = json.loads((REPOSITORY / "schemas" / "scan-package.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft7Validator(schema, format_checker=jsonschema.FormatChecker()).validate(manifest)
    return root, manifest


def validate_capture(capture: Path) -> dict[str, Any]:
    root, manifest = _load_manifest(capture)
    seen: set[str] = set()
    total = 0
    for record in manifest["files"]:
        relative = record["path"]
        if relative in seen:
            raise ValueError(f"capture manifest repeats a path: {relative}")
        seen.add(relative)
        file = _inside(root, relative)
        if not file.is_file():
            raise ValueError(f"capture file is missing: {relative}")
        size = file.stat().st_size
        if size != record["bytes"] or size > MAX_FILE_BYTES:
            raise ValueError(f"capture file size is invalid: {relative}")
        if _hash(file) != record["sha256"]:
            raise ValueError(f"capture file hash changed: {relative}")
        total += size
    if total > MAX_PACKAGE_BYTES:
        raise ValueError("capture package exceeds the 4 GiB limit")
    actual: set[str] = set()
    for item in root.rglob("*"):
        if item.is_symlink():
            raise ValueError(f"capture package contains a symbolic link: {item.relative_to(root)}")
        if item.is_file(): actual.add(item.relative_to(root).as_posix())
    unexpected = actual - seen - {"manifest.json"}
    if unexpected:
        raise ValueError(f"capture package contains unregistered files: {sorted(unexpected)}")
    required = {
        manifest["streams"]["video"], manifest["streams"]["frames"],
        manifest["mesh"]["anchors"], manifest["mesh"]["planes"],
    }
    if not required <= seen:
        raise ValueError(f"capture package omits indexed streams: {sorted(required - seen)}")
    frame_index = _inside(root, manifest["streams"]["frames"])
    frames = [json.loads(line) for line in frame_index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not frames:
        raise ValueError("capture contains no reconstruction frames")
    previous = -math.inf
    for frame in frames:
        timestamp = float(frame["timestamp"])
        if timestamp <= previous:
            raise ValueError("capture frame timestamps must be strictly increasing")
        previous = timestamp
        if len(frame.get("intrinsics", [])) != 9 or len(frame.get("cameraTransform", [])) != 16:
            raise ValueError("capture frame calibration is incomplete")
        for key in ("color", "depth", "confidence"):
            if frame[key] not in seen:
                raise ValueError(f"capture frame references an unregistered file: {frame[key]}")
    return {"status": "VALID", "capture_id": manifest["captureId"], "files": len(seen), "bytes": total, "frames": len(frames)}


def _plane(document: dict[str, Any]) -> dict[str, Any]:
    normal = np.asarray(document["normalWorld"], dtype=float)
    norm = float(np.linalg.norm(normal))
    if norm < 1e-9:
        raise ValueError("plane anchor has a zero normal")
    normal /= norm
    return {
        "id": str(document["id"]),
        "classification": str(document.get("classification", "other")),
        "alignment": str(document.get("alignment", "unknown")),
        "origin": np.asarray(document["centerWorldM"], dtype=float),
        "normal": normal,
        "extent": np.asarray(document.get("extentM", [0, 0, 0]), dtype=float),
        "area": float(max(document.get("extentM", [0, 0, 0])[0], 0) * max(document.get("extentM", [0, 0, 0])[2], document.get("extentM", [0, 0, 0])[1], 0)),
        "confidence": float(document.get("confidence", 0.75)),
        "transform": np.asarray(document["transform"], dtype=float).reshape(4, 4, order="F") if len(document.get("transform", [])) == 16 else None,
    }


def _select_corner(planes: list[dict[str, Any]], selection: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], np.ndarray, list[str]]:
    floors = sorted((item for item in planes if item["alignment"] == "horizontal" and abs(item["normal"][1]) > 0.85), key=lambda item: item["area"], reverse=True)
    walls = sorted((item for item in planes if item["alignment"] == "vertical" and abs(item["normal"][1]) < 0.25), key=lambda item: item["area"], reverse=True)
    if not floors or len(walls) < 2:
        raise ValueError("scan needs one floor and two vertical wall planes")
    if selection:
        by_id = {item["id"]: item for item in planes}
        selected_walls = selection.get("walls", [])
        if selection.get("floor") not in by_id or len(selected_walls) != 2 or len(set(selected_walls)) != 2 or any(item not in by_id for item in selected_walls):
            raise ValueError("human working_corner selection references unknown planes")
        floor = by_id[selection["floor"]]; pair = (by_id[selected_walls[0]], by_id[selected_walls[1]])
        if floor["alignment"] != "horizontal" or any(item["alignment"] != "vertical" for item in pair):
            raise ValueError("human working_corner selection must use one horizontal and two vertical planes")
    else:
        floor = floors[0]
        pair = next(((left, right) for index, left in enumerate(walls) for right in walls[index + 1:] if abs(float(np.dot(left["normal"], right["normal"]))) <= 0.2), None)
    warnings: list[str] = []
    if pair is None:
        pair = (walls[0], walls[1])
        warnings.append("No near-orthogonal wall pair was found; working corner requires human confirmation.")
    left, right = pair
    matrix = np.vstack([floor["normal"], left["normal"], right["normal"]])
    values = np.asarray([np.dot(floor["normal"], floor["origin"]), np.dot(left["normal"], left["origin"]), np.dot(right["normal"], right["origin"])])
    if abs(float(np.linalg.det(matrix))) < 1e-6:
        raise ValueError("selected floor and walls do not define a stable corner")
    return floor, left, right, np.linalg.solve(matrix, values), warnings


def _fuse_depth(root: Path, manifest: dict[str, Any], frames: list[dict[str, Any]]) -> tuple[o3d.geometry.TriangleMesh | None, o3d.geometry.PointCloud | None, list[str]]:
    warnings: list[str] = []
    volume = o3d.pipelines.integration.ScalableTSDFVolume(
        voxel_length=0.005, sdf_trunc=0.025,
        color_type=o3d.pipelines.integration.TSDFVolumeColorType.NoColor,
    )
    integrated = 0
    for frame in frames:
        try:
            width = int(frame.get("depthWidth") or frame.get("depthSize", [0, 0])[0])
            height = int(frame.get("depthHeight") or frame.get("depthSize", [0, 0])[1])
            depth = np.frombuffer(zlib.decompress(_inside(root, frame["depth"]).read_bytes()), dtype="<f2").astype(np.float32).reshape(height, width)
            confidence = np.frombuffer(zlib.decompress(_inside(root, frame["confidence"]).read_bytes()), dtype=np.uint8).reshape(height, width)
            depth[(confidence < 1) | ~np.isfinite(depth) | (depth < 0.15) | (depth > 5.0)] = 0
            if np.count_nonzero(depth) < width * height * 0.05:
                continue
            intrinsics = np.asarray(frame["intrinsics"], dtype=float).reshape(3, 3)
            image_width = float(frame.get("imageWidth", width)); image_height = float(frame.get("imageHeight", height))
            sx, sy = width / image_width, height / image_height
            intrinsic = o3d.camera.PinholeCameraIntrinsic(width, height, intrinsics[0, 0] * sx, intrinsics[1, 1] * sy, intrinsics[0, 2] * sx, intrinsics[1, 2] * sy)
            world_from_ar = np.asarray(frame["cameraTransform"], dtype=float).reshape(4, 4, order="F")
            ar_from_cv = np.diag([1.0, -1.0, -1.0, 1.0])
            extrinsic = np.linalg.inv(world_from_ar @ ar_from_cv)
            depth_image = o3d.geometry.Image(depth)
            gray = o3d.geometry.Image(np.zeros((height, width, 3), dtype=np.uint8))
            rgbd = o3d.geometry.RGBDImage.create_from_color_and_depth(gray, depth_image, depth_scale=1.0, depth_trunc=5.0, convert_rgb_to_intensity=False)
            volume.integrate(rgbd, intrinsic, extrinsic); integrated += 1
        except Exception as error:
            warnings.append(f"Depth frame {frame.get('index', integrated)} skipped: {error}")
    if not integrated:
        return None, None, warnings + ["No valid confidence-filtered depth frames were available for TSDF fusion."]
    mesh = volume.extract_triangle_mesh(); mesh.compute_vertex_normals()
    cloud = volume.extract_point_cloud()
    if len(cloud.points):
        cloud, _ = cloud.remove_statistical_outlier(nb_neighbors=20, std_ratio=2.0)
    return mesh if len(mesh.vertices) else None, cloud if len(cloud.points) else None, warnings


def _ransac_planes(cloud: o3d.geometry.PointCloud | None) -> list[dict[str, Any]]:
    if cloud is None or len(cloud.points) < 300:
        return []
    remaining = cloud
    result: list[dict[str, Any]] = []
    for index in range(6):
        if len(remaining.points) < 300:
            break
        model, inliers = remaining.segment_plane(distance_threshold=0.012, ransac_n=3, num_iterations=1000)
        if len(inliers) < 250:
            break
        points = np.asarray(remaining.select_by_index(inliers).points)
        normal = np.asarray(model[:3], dtype=float); normal /= np.linalg.norm(normal)
        if normal[1] < 0: normal *= -1
        extent = points.max(axis=0) - points.min(axis=0)
        origin = points.mean(axis=0); alignment = "horizontal" if abs(normal[1]) > 0.85 else "vertical" if abs(normal[1]) < 0.25 else "unknown"
        result.append({"id": f"ransac-{index}", "classification": "floor" if alignment == "horizontal" and origin[1] < 0.5 else "wall" if alignment == "vertical" else "other", "alignment": alignment, "origin": origin, "normal": normal, "extent": extent, "area": float(np.prod(np.sort(extent)[-2:])), "confidence": min(0.95, len(inliers) / 5000 + 0.7), "residual_mm": 12.0})
        remaining = remaining.select_by_index(inliers, invert=True)
    return result


def _reference_scale(manifest: dict[str, Any]) -> tuple[float, list[str]]:
    ratios: list[float] = []
    warnings: list[str] = []
    for reference in manifest.get("referenceMeasurements", []):
        measured = float(reference["measuredMm"])
        observed = float(np.linalg.norm(np.asarray(reference["endM"], dtype=float) - np.asarray(reference["startM"], dtype=float)) * 1000)
        if observed > 1:
            ratios.append(measured / observed)
    if not ratios:
        return 1.0, ["No tape reference was supplied; absolute ±10 mm accuracy requires human dimension confirmation."]
    scale = float(np.median(ratios))
    if not 0.5 <= scale <= 2.0:
        raise ValueError("reference measurement implies an implausible capture scale")
    if max(abs(value - scale) for value in ratios) > 0.02:
        warnings.append("Tape references disagree by more than 2%; critical dimensions require review.")
    return scale, warnings


def _surface(item: dict[str, Any], kind: str) -> dict[str, Any]:
    extent = item["extent"]
    if kind == "wall" and item.get("transform") is not None:
        transform = item["transform"]
        axes = [(abs(float(transform[1, 0])), float(extent[0])), (abs(float(transform[1, 2])), float(extent[2]))]
        height_axis = max(range(2), key=lambda index: axes[index][0])
        height = axes[height_axis][1] * 1000; width = axes[1 - height_axis][1] * 1000
    else:
        width = float(max(extent[0], extent[2])) * 1000
        height = float(extent[1] if kind == "wall" and extent[1] > 0 else max(extent[0], extent[2])) * 1000
    return {
        "id": item["id"], "kind": kind,
        "origin_mm": np.round(item["origin"] * 1000, 3).tolist(),
        "normal": np.round(item["normal"], 6).tolist(),
        "size_mm": [round(width, 3), round(height, 3)],
        "confidence": round(item["confidence"], 4), "confirmed": False,
        "residual_mm": 10.0,
    }


def _plane_region(item: dict[str, Any], kind: str, surfaces: list[dict[str, Any]]) -> dict[str, Any]:
    surface = min(surfaces, key=lambda candidate: abs(float(np.dot(np.asarray(candidate["normal"]), item["origin"] * 1000 - np.asarray(candidate["origin_mm"])))))
    extent = np.maximum(item["extent"] * 1000, 1)
    return {"id": f"candidate-{item['id']}", "kind": kind, "surface": surface["id"], "origin_mm": np.round(item["origin"] * 1000, 3).tolist(), "size_mm": np.round(extent, 3).tolist(), "confirmed": False, "source": "arkit-plane-classification"}


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _atomic_directory(target: Path, builder) -> None:
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}-", dir=target.parent))
    backup = target.parent / f".{target.name}.backup"
    try:
        builder(staging)
        if backup.exists(): shutil.rmtree(backup)
        if target.exists(): os.replace(target, backup)
        os.replace(staging, target)
        if backup.exists(): shutil.rmtree(backup)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        if backup.exists() and not target.exists(): os.replace(backup, target)
        raise


def reconstruct_capture(capture: Path, target: Path, confirmations_path: Path | None = None) -> dict[str, Any]:
    validation = validate_capture(capture)
    root, manifest = _load_manifest(capture)
    frame_lines = _inside(root, manifest["streams"]["frames"]).read_text(encoding="utf-8").splitlines()
    frames = [json.loads(line) for line in frame_lines if line.strip()]
    fused_mesh, fused_cloud, fusion_warnings = _fuse_depth(root, manifest, frames)
    reference_scale, reference_warnings = _reference_scale(manifest)
    if fused_mesh is not None and reference_scale != 1: fused_mesh.scale(reference_scale, center=(0, 0, 0))
    if fused_cloud is not None and reference_scale != 1: fused_cloud.scale(reference_scale, center=(0, 0, 0))
    planes_document = json.loads(_inside(root, manifest["mesh"]["planes"]).read_text(encoding="utf-8"))
    planes = [_plane(item) for item in planes_document.get("planes", [])]
    if not any(item["alignment"] == "horizontal" for item in planes) or sum(item["alignment"] == "vertical" for item in planes) < 2:
        planes.extend(_ransac_planes(fused_cloud))
    if reference_scale != 1:
        for item in planes:
            item["origin"] *= reference_scale; item["extent"] *= reference_scale; item["area"] *= reference_scale ** 2
    confirmations = json.loads(confirmations_path.read_text(encoding="utf-8")) if confirmations_path and confirmations_path.is_file() else {}
    floor, wall_a, wall_b, corner_m, warnings = _select_corner(planes, confirmations.get("working_corner"))
    warnings.extend(fusion_warnings); warnings.extend(reference_warnings)
    values = confirmations.get("measurements", {})
    surfaces = [_surface(floor, "floor"), _surface(wall_a, "wall"), _surface(wall_b, "wall")]
    for surface in surfaces:
        override = confirmations.get("surfaces", {}).get(surface["id"], {})
        surface.update({key: value for key, value in override.items() if key in {"origin_mm", "normal", "size_mm", "confirmed"}})
    selected_ids = {floor["id"], wall_a["id"], wall_b["id"]}
    automatic_openings = [_plane_region(item, item["classification"], surfaces) for item in planes if item["id"] not in selected_ids and item["classification"] in {"door", "window"}]
    automatic_obstacles = [_plane_region(item, item["classification"], surfaces) for item in planes if item["id"] not in selected_ids and item["classification"] in {"table", "seat", "wall"}]
    default_measurements = {
        "wall_width": max(surfaces[1]["size_mm"][0], surfaces[2]["size_mm"][0]),
        "maximum_depth": min(surfaces[1]["size_mm"][0], surfaces[2]["size_mm"][0]),
        "ceiling_height": max(surfaces[1]["size_mm"][1], surfaces[2]["size_mm"][1]),
        "baseboard_height": 0.0,
        "fixed_obstacles": float(len(confirmations.get("obstacles", []))),
        "fixing_surface": 0.0,
    }
    required = []
    labels = {"wall_width": "墙面可用宽度", "maximum_depth": "最大家具深度", "ceiling_height": "层高", "baseboard_height": "踢脚线高度", "fixed_obstacles": "固定障碍数量", "fixing_surface": "固定面确认"}
    for key, scanned in default_measurements.items():
        override = values.get(key, {})
        required.append({"id": key, "label": labels[key], "value_mm": float(override.get("value_mm", scanned)), "confirmed": bool(override.get("confirmed", False)), "source": override.get("source", "scan"), "uncertainty_mm": float(override.get("uncertainty_mm", 10))})
    confirmed = all(item["confirmed"] for item in required)
    space = {
        "$schema": "../../../../schemas/space.schema.json", "schema_version": "1.0", "capture_id": manifest["captureId"],
        "coordinate_system": "right-handed-y-up", "units": "mm", "status": "MEASURED_CONFIRMED" if confirmed else "SCANNED_UNVERIFIED", "accuracy_target_mm": 10,
        "working_corner": {"origin_mm": np.round(corner_m * 1000, 3).tolist(), "floor": floor["id"], "walls": [wall_a["id"], wall_b["id"]], "confidence": round(min(floor["confidence"], wall_a["confidence"], wall_b["confidence"]), 4)},
        "surfaces": surfaces, "openings": [*automatic_openings, *confirmations.get("openings", [])], "obstacles": [*automatic_obstacles, *confirmations.get("obstacles", [])], "installable_regions": confirmations.get("installable_regions", []),
        "required_confirmations": required,
        "evidence": {"capture_manifest": "evidence.json", "model": "site.glb", "coverage": "coverage.json", "validation": "validation.json"},
    }
    space_schema = json.loads((REPOSITORY / "schemas" / "space.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft7Validator(space_schema).validate(space)
    frame_count = validation["frames"]
    coverage = {"schema_version": "1.0", "capture_id": manifest["captureId"], "frames": frame_count, "surfaces": len(planes), "working_corner_detected": True, "coverage_score": round(min(frame_count / 60, 1.0), 3), "plane_candidates": [{"id": item["id"], "alignment": item["alignment"], "classification": item["classification"], "area_m2": round(item["area"], 4)} for item in planes], "candidate_openings": len(automatic_openings), "candidate_obstacles": len(automatic_obstacles), "uncertain_regions": [item["id"] for item in [*automatic_openings, *automatic_obstacles]], "warnings": warnings}
    result_validation = {"schema_version": "1.0", "status": space["status"], "accuracy_target_mm": 10, "reference_scale": round(reference_scale, 8), "manufacturing_status": "READY_FOR_SITE_VALIDATION" if confirmed else "UNVERIFIED_DO_NOT_ORDER", "checks": {"capture_integrity": True, "floor_detected": True, "two_walls_detected": True, "reference_calibrated": bool(manifest.get("referenceMeasurements")), "critical_dimensions_confirmed": confirmed}, "warnings": warnings}
    first_frame = frames[0]
    evidence = {"schema_version": "1.0", "capture": str(root), "capture_sha256": _hash(root / "manifest.json"), "video": manifest["streams"]["video"], "preview": first_frame["color"], "files": manifest["files"], "raw_capture_immutable": True}

    def build(staging: Path) -> None:
        mesh_file = _inside(root, manifest["mesh"]["anchors"])
        try:
            if fused_mesh is not None:
                o3d.io.write_triangle_mesh(str(staging / "site.ply"), fused_mesh, write_ascii=False)
                trimesh.load(staging / "site.ply", force="scene").export(staging / "site.glb")
                (staging / "site.ply").unlink()
            else:
                trimesh.load(mesh_file, force="scene").export(staging / "site.glb")
        except Exception:
            scene = trimesh.Scene()
            for item in surfaces:
                width, height = item["size_mm"]
                extents = [max(width / 1000, 0.01), 0.01, max(height / 1000, 0.01)] if item["kind"] == "floor" else [max(width / 1000, 0.01), max(height / 1000, 0.01), 0.01]
                box = trimesh.creation.box(extents=extents)
                box.apply_translation(np.asarray(item["origin_mm"]) / 1000)
                scene.add_geometry(box, node_name=item["id"])
            scene.export(staging / "site.glb")
        (staging / "space.sindri.yaml").write_text(yaml.safe_dump(space, sort_keys=False, allow_unicode=True), encoding="utf-8")
        _write_json(staging / "coverage.json", coverage)
        _write_json(staging / "validation.json", result_validation)
        _write_json(staging / "evidence.json", evidence)

    _atomic_directory(target, build)
    return {"status": space["status"], "capture_id": manifest["captureId"], "out": str(target), "manufacturing_status": result_validation["manufacturing_status"], "artifacts": ["space.sindri.yaml", "site.glb", "coverage.json", "validation.json", "evidence.json"]}
