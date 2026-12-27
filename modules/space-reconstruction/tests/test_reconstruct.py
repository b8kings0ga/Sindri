from __future__ import annotations

import hashlib
import json
import uuid
import zlib
from pathlib import Path

import pytest
import numpy as np
import yaml

from sindri_space import reconstruct_capture, validate_capture


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture_fixture(root: Path) -> Path:
    capture = root / "corner.sindriscan"
    (capture / "frames").mkdir(parents=True)
    (capture / "mesh").mkdir()
    (capture / "video").mkdir()
    files = {
        "video/camera.mov": b"synthetic-video",
        "frames/000001.color.jpg": b"jpeg",
        "frames/000001.depth.f16.zlib": zlib.compress(np.ones((192, 256), dtype="<f2").tobytes()),
        "frames/000001.confidence.u8.zlib": zlib.compress(np.full((192, 256), 2, dtype=np.uint8).tobytes()),
        "mesh/scene.ply": b"ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n",
    }
    for name, data in files.items():
        path = capture / name
        path.write_bytes(data)
    planes = {
        "schemaVersion": 1,
        "planes": [
            {"id": "floor", "classification": "floor", "alignment": "horizontal", "centerWorldM": [0, 0, 0], "normalWorld": [0, 1, 0], "extentM": [2.0, 0, 2.0], "confidence": 0.98},
            {"id": "wall-a", "classification": "wall", "alignment": "vertical", "centerWorldM": [0, 1.3, 0], "normalWorld": [0, 0, 1], "extentM": [2.0, 2.6, 0], "confidence": 0.96},
            {"id": "wall-b", "classification": "wall", "alignment": "vertical", "centerWorldM": [0, 1.3, 0], "normalWorld": [1, 0, 0], "extentM": [0, 2.6, 1.5], "confidence": 0.95},
        ],
    }
    plane_file = capture / "mesh/planes.json"
    plane_file.write_text(json.dumps(planes))
    files["mesh/planes.json"] = plane_file.read_bytes()
    frame = {"timestamp": 1.0, "color": "frames/000001.color.jpg", "depth": "frames/000001.depth.f16.zlib", "confidence": "frames/000001.confidence.u8.zlib", "depthSize": [256, 192], "intrinsics": [200, 0, 128, 0, 200, 96, 0, 0, 1], "cameraTransform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 1, 1, 1], "tracking": "normal", "orientation": "portrait"}
    frame_file = capture / "frames/index.jsonl"
    frame_file.write_text(json.dumps(frame) + "\n")
    files["frames/index.jsonl"] = frame_file.read_bytes()
    records = []
    for name in sorted(files):
        path = capture / name
        records.append({"path": name, "bytes": path.stat().st_size, "sha256": sha(path), "mediaType": "application/octet-stream"})
    manifest = {
        "schemaVersion": 1, "captureId": str(uuid.uuid4()), "createdAt": "2026-07-21T00:00:00Z",
        "device": {"model": "Synthetic iPad", "systemName": "iPadOS", "systemVersion": "17.0", "lidar": True, "sceneDepth": True, "meshWithClassification": True},
        "coordinateSystem": "arkit-right-handed-y-up-meters",
        "streams": {"video": "video/camera.mov", "frames": "frames/index.jsonl"},
        "mesh": {"anchors": "mesh/scene.ply", "planes": "mesh/planes.json"},
        "referenceMeasurements": [], "files": records,
    }
    (capture / "manifest.json").write_text(json.dumps(manifest))
    return capture


def test_validates_and_reconstructs_two_wall_corner(tmp_path: Path) -> None:
    capture = capture_fixture(tmp_path)
    assert validate_capture(capture)["status"] == "VALID"
    result = reconstruct_capture(capture, tmp_path / "out")
    assert result["manufacturing_status"] == "UNVERIFIED_DO_NOT_ORDER"
    space = yaml.safe_load((tmp_path / "out/space.sindri.yaml").read_text())
    assert space["working_corner"]["walls"] == ["wall-a", "wall-b"]
    assert space["units"] == "mm"
    assert (tmp_path / "out/site.glb").stat().st_size > 0


def test_confirmations_make_site_measured(tmp_path: Path) -> None:
    capture = capture_fixture(tmp_path)
    ids = ["wall_width", "maximum_depth", "ceiling_height", "baseboard_height", "fixed_obstacles", "fixing_surface"]
    confirmations = tmp_path / "confirmations.json"
    confirmations.write_text(json.dumps({"working_corner": {"floor": "floor", "walls": ["wall-b", "wall-a"]}, "measurements": {item: {"value_mm": 1000, "confirmed": True, "source": "tape"} for item in ids}, "obstacles": [], "surfaces": {}}))
    result = reconstruct_capture(capture, tmp_path / "out", confirmations)
    assert result["status"] == "MEASURED_CONFIRMED"
    assert yaml.safe_load((tmp_path / "out/space.sindri.yaml").read_text())["working_corner"]["walls"] == ["wall-b", "wall-a"]


def test_changed_capture_file_is_rejected(tmp_path: Path) -> None:
    capture = capture_fixture(tmp_path)
    (capture / "frames/000001.depth.f16.zlib").write_bytes(b"changed")
    with pytest.raises(ValueError, match="size is invalid|hash changed"):
        validate_capture(capture)


def test_tape_reference_calibrates_capture_scale(tmp_path: Path) -> None:
    capture = capture_fixture(tmp_path)
    manifest_file = capture / "manifest.json"; manifest = json.loads(manifest_file.read_text())
    manifest["referenceMeasurements"] = [{"id": "tape", "startM": [0, 0, 0], "endM": [1, 0, 0], "measuredMm": 1010}]
    manifest_file.write_text(json.dumps(manifest))
    reconstruct_capture(capture, tmp_path / "out")
    validation = json.loads((tmp_path / "out/validation.json").read_text())
    assert validation["reference_scale"] == pytest.approx(1.01)
    assert validation["checks"]["reference_calibrated"] is True
