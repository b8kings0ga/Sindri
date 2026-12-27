from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cad_tool


def write(path: Path, value: str) -> Path:
    path.write_text(value, encoding="utf-8")
    return path


def test_source_contract_accepts_zero_and_parameter_entrypoints(tmp_path: Path) -> None:
    cad_tool.validate_source(write(tmp_path / "zero.py", "def gen_step():\n    return 1\n"))
    cad_tool.validate_source(write(tmp_path / "params.py", "def gen_step(params):\n    return params\n"))


def test_source_contract_rejects_legacy_build_with_migration_message(tmp_path: Path) -> None:
    source = write(tmp_path / "legacy.py", "def build(ctx):\n    return []\n")
    with pytest.raises(ValueError, match=r"Legacy build\(ctx\).*gen_step"):
        cad_tool.validate_source(source)


@pytest.mark.parametrize(
    "body, message",
    [
        ("import os\ndef gen_step():\n    return 1\n", "import is not allowed"),
        ("def gen_step():\n    return open('secret')\n", "call is not allowed"),
        ("def gen_step():\n    return eval('1')\n", "call is not allowed"),
    ],
)
def test_source_contract_rejects_dangerous_capabilities(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        cad_tool.validate_source(write(tmp_path / "unsafe.py", body))


def test_parts_reject_missing_extra_and_duplicate_labels() -> None:
    with pytest.raises(ValueError, match="duplicate CAD part id"):
        cad_tool.validate_parts([
            {"id": "same", "quantity": 1},
            {"id": "same", "quantity": 1},
        ])
    with pytest.raises(ValueError, match="positive"):
        cad_tool.validate_parts([{"id": "part", "quantity": 0}])


def test_locked_asset_path_cannot_escape_repository() -> None:
    with pytest.raises(ValueError, match="inside the Sindri repository"):
        cad_tool.validate_asset_locks([
            {"ref": "vendor.part@1.0.0", "path": "/tmp/not-a-sindri-asset.step"},
        ])


def test_inspect_public_interface_maps_to_upstream_refs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = write(tmp_path / "model.step", "ISO-10303-21;\n")
    monkeypatch.setattr(cad_tool, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    assert cad_tool.inspect_args(["model.step", "#o1.2", "--json"]) == [
        "refs",
        str(target),
        "#o1.2",
        "--facts",
        "--positioning",
        "--planes",
        "--format",
        "json",
    ]
    assert cad_tool.inspect_args(["measure", "model.step", "--from", "#f1", "--to", "#f2"]) == [
        "measure",
        "model.step",
        "--from",
        "#f1",
        "--to",
        "#f2",
    ]


def test_snapshot_public_interface_keeps_exact_output_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = write(tmp_path / "model.step", "ISO-10303-21;\n")
    output = tmp_path / "snapshot.png"
    monkeypatch.setattr(cad_tool, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)

    def fake_forward(_tool: Path, argv: list[str]) -> int:
        assert argv[:2] == ["--input", str(target)]
        write(tmp_path / "snapshot_20260731T000000Z.png", "png")
        return 0

    monkeypatch.setattr(cad_tool, "forward", fake_forward)
    assert cad_tool.snapshot(target, output) == 0
    assert output.read_text(encoding="utf-8") == "png"
    assert not (tmp_path / "snapshot_20260731T000000Z.png").exists()


def test_linked_snapshots_retry_only_the_failed_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cad_tool, "ROOT", tmp_path)
    targets = []
    for name in ("assembly", "part-a", "part-b", "part-c", "part-d"):
        directory = tmp_path / name
        directory.mkdir()
        step = write(directory / "model.step", name)
        write(directory / "snapshot.png", "stale")
        targets.append((step, "assembly" if name == "assembly" else "simple"))

    calls = []

    def fake_run(argv: list[str], *, cwd: Path, stdin: str) -> None:
        assert argv[-2:] == ["--job", "-"]
        assert cwd == tmp_path
        jobs = json.loads(stdin)
        names = [Path(job["input"]).parent.name for job in jobs]
        calls.append(names)
        if "part-b" in names:
            raise RuntimeError("part-b did not render")
        for name, job in zip(names, jobs, strict=True):
            assert job["render"]["sizeProfile"] == ("assembly" if name == "assembly" else "simple")
            output = Path(job["outputs"][0]["path"])
            write(output.with_stem(f"{output.stem}_20260731T000000Z"), name)

    monkeypatch.setattr(cad_tool, "run_tool", fake_run)
    records, warnings = cad_tool.render_snapshots(targets, tmp_path)
    assert calls == [["assembly", "part-a", "part-b", "part-c"], ["assembly"], ["part-a"], ["part-b"], ["part-c"], ["part-d"]]
    assert warnings == {targets[2][0]: "part-b did not render"}
    assert not targets[2][0].with_name("snapshot.png").exists()
    for step, record in records.items():
        snapshot = tmp_path / record["path"]
        assert snapshot.read_text() == step.parent.name
        assert record["sha256"] == cad_tool.sha256_file(snapshot)
    assert len(records) == 4


def test_generate_round_trip_shape_step_mesh_topology_inspection_and_3mf() -> None:
    artifacts_root = cad_tool.MODULE_DIR / "artifacts"
    artifacts_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cad-test-", dir=artifacts_root) as temporary_name:
        temporary = Path(temporary_name)
        source = write(
            temporary / "model.py",
            "from build123d import Box\n"
            "from cadpy.assembly import AssemblyHelper\n"
            "def gen_step(params):\n"
            "    assembly = AssemblyHelper('round-trip')\n"
            "    assembly.add(Box(params['size'], 8, 4), 'test-part')\n"
            "    return assembly.build()\n",
        )
        parameters = temporary / "parameters.json"
        parameters.write_text('{"size": 12}\n', encoding="utf-8")
        input_path = temporary / "cad-input.json"
        input_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "source": source.name,
                    "sourceSha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                    "parametersFile": parameters.name,
                    "parts": [{"id": "test-part", "quantity": 1, "interface": "test"}],
                    "lockedAssets": [],
                    "mesh": {"linearDeflection": 0.02, "angularDeflection": 0.05},
                }
            ),
            encoding="utf-8",
        )
        output = temporary / "output"
        manifest = cad_tool.generate(input_path, output, render_snapshot=False)
        assert manifest["geometry"]["kind"] == "assembly"
        assert manifest["validation"]["partLabelsMatched"] is True
        assert manifest["parts"][0]["id"] == "test-part"
        part_artifacts = manifest["parts"][0]["artifacts"]
        assert set(part_artifacts) == {"step", "stl", "threeMf"}
        for record in part_artifacts.values():
            assert (cad_tool.ROOT / record["path"]).stat().st_size == record["bytes"]
            assert cad_tool.sha256_file(cad_tool.ROOT / record["path"]) == record["sha256"]
        for name in ("model.step", "model.stl", "model.3mf", "model.glb", ".model.step.glb", "inspection.json"):
            assert (output / name).stat().st_size > 0
        with zipfile.ZipFile(output / "model.3mf") as archive:
            model_xml = archive.read("3D/3dmodel.model").decode("utf-8")
            assert all(item.date_time == (1980, 1, 1, 0, 0, 0) for item in archive.infolist())
        assert "test-part" in model_xml
        assert "'1970-01-01T00:00:00'" in (output / "model.step").read_text(encoding="utf-8")[:512]
        inspected = subprocess.run(
            [
                sys.executable,
                str(cad_tool.INSPECT_TOOL),
                "refs",
                str(output / "model.step"),
                "#o1.1",
                "--facts",
                "--format",
                "json",
            ],
            cwd=cad_tool.ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
        assert json.loads(inspected.stdout)["ok"] is True
        deterministic = {
            name: (output / name).read_bytes()
            for name in ("model.step", "model.stl", "model.3mf", "model.glb")
        }
        cad_tool.generate(input_path, output, render_snapshot=False)
        for name in ("model.step", "model.stl", "model.3mf", "model.glb"):
            assert deterministic[name] == (output / name).read_bytes()
