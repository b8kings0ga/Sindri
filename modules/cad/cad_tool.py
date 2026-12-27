from __future__ import annotations

import argparse
import ast
import hashlib
import inspect
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cadpy.glb_topology import read_step_topology_manifest_from_glb


MODULE_DIR = Path(__file__).resolve().parent
ROOT = MODULE_DIR.parents[1]
STEP_TOOL = MODULE_DIR / "scripts" / "step"
INSPECT_TOOL = MODULE_DIR / "scripts" / "inspect"
SNAPSHOT_TOOL = MODULE_DIR / "scripts" / "snapshot"
ALLOWED_IMPORT_ROOTS = {
    "__future__",
    "build123d",
    "cadpy",
    "collections",
    "dataclasses",
    "enum",
    "functools",
    "itertools",
    "math",
    "operator",
    "statistics",
    "typing",
}
BLOCKED_CALLS = {
    "__import__",
    "breakpoint",
    "compile",
    "eval",
    "exec",
    "globals",
    "input",
    "locals",
    "open",
    "vars",
}
MAX_TOOL_OUTPUT = 1_000_000
TOOL_TIMEOUT_SECONDS = 300
SNAPSHOT_BATCH_SIZE = 4


def stable_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def repository_path(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def resolve_repository_path(value: str | Path, *, label: str, base: Path | None = None) -> Path:
    candidate = Path(value)
    resolved = candidate.resolve() if candidate.is_absolute() else ((base or ROOT) / candidate).resolve()
    try:
        resolved.relative_to(ROOT)
    except ValueError as exc:
        raise ValueError(f"{label} must stay inside the Sindri repository") from exc
    return resolved


def read_json(path: Path, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is missing or invalid: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def validate_source(source: Path) -> ast.Module:
    text = source.read_text(encoding="utf-8")
    try:
        tree = ast.parse(text, filename=str(source))
    except SyntaxError as exc:
        raise ValueError(f"CAD source has invalid Python syntax: {exc}") from exc

    has_gen_step = False
    has_legacy_build = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            has_gen_step = has_gen_step or node.name == "gen_step"
            has_legacy_build = has_legacy_build or node.name == "build"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in ALLOWED_IMPORT_ROOTS:
                    raise ValueError(f"CAD source import is not allowed: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".", 1)[0]
            if node.level or root not in ALLOWED_IMPORT_ROOTS:
                raise ValueError(f"CAD source import is not allowed: {node.module or '<relative>'}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in BLOCKED_CALLS:
            raise ValueError(f"CAD source call is not allowed: {node.func.id}()")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise ValueError(f"CAD source dunder access is not allowed: {node.attr}")
        elif isinstance(node, ast.Name) and node.id == "__builtins__":
            raise ValueError("CAD source cannot access __builtins__")

    if not has_gen_step:
        if has_legacy_build:
            raise ValueError(
                "Legacy build(ctx) CAD sources are no longer supported; "
                "migrate the source to gen_step(params)."
            )
        raise ValueError("CAD source must define gen_step() or gen_step(params)")
    return tree


def validate_asset_locks(entries: object) -> list[dict[str, Any]]:
    if entries is None:
        return []
    if not isinstance(entries, list):
        raise ValueError("lockedAssets must be an array")
    result: list[dict[str, Any]] = []
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            raise ValueError(f"lockedAssets[{index}] must be an object")
        reference = str(raw.get("ref") or "")
        if not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*@\d+\.\d+\.\d+", reference):
            raise ValueError(f"lockedAssets[{index}].ref is invalid")
        item = {"ref": reference}
        if raw.get("path"):
            asset_path = resolve_repository_path(raw["path"], label=f"lockedAssets[{index}].path")
            if not asset_path.is_file():
                raise ValueError(f"locked Asset file is missing: {asset_path}")
            actual = sha256_file(asset_path)
            expected = str(raw.get("sha256") or "")
            if expected and expected != actual:
                raise ValueError(f"locked Asset hash mismatch: {reference}")
            item.update({"path": repository_path(asset_path), "sha256": actual})
        result.append(item)
    return result


def validate_parts(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("parts must be a non-empty array")
    seen: set[str] = set()
    parts: list[dict[str, Any]] = []
    for index, raw in enumerate(value):
        if not isinstance(raw, dict):
            raise ValueError(f"parts[{index}] must be an object")
        part_id = str(raw.get("id") or "")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", part_id):
            raise ValueError(f"parts[{index}].id must use lowercase kebab-case")
        if part_id in seen:
            raise ValueError(f"duplicate CAD part id: {part_id}")
        seen.add(part_id)
        quantity = int(raw.get("quantity") or 0)
        if quantity < 1:
            raise ValueError(f"parts[{index}].quantity must be positive")
        parts.append(
            {
                "id": part_id,
                "quantity": quantity,
                "interface": str(raw.get("interface") or ""),
                "notes": list(raw.get("notes") or []),
            }
        )
    return parts


def wrapper_source(
    source: Path,
    params: dict[str, Any],
    *,
    output_dir: Path,
    allowed_asset_paths: list[Path],
) -> str:
    allowed_reads = [
        source.parent.resolve(),
        output_dir.resolve(),
        (ROOT / "packages").resolve(),
        Path(sys.prefix).resolve(),
        Path(sys.base_prefix).resolve(),
        *[item.resolve() for item in allowed_asset_paths],
    ]
    return f"""# Generated by Sindri engineering.cad. Do not edit.
import importlib.util as _importlib_util
import inspect as _inspect
import os as _os
import sys as _sys
import types as _types
from pathlib import Path as _Path

_SOURCE = _Path({str(source)!r}).resolve()
_OUTPUT = _Path({str(output_dir)!r}).resolve()
_ALLOWED_READS = tuple(_Path(value).resolve() for value in {json.dumps([str(p) for p in allowed_reads])})
_PARAMS = _types.MappingProxyType({stable_json(params)})

def _inside(path, roots):
    try:
        resolved = _Path(path).resolve()
    except (OSError, TypeError, ValueError):
        return False
    for root in roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            pass
    return False

def _audit(event, args):
    if event.startswith("socket.") or event.startswith("subprocess.") or event in {{
        "os.system", "os.posix_spawn", "os.spawn", "pty.spawn"
    }}:
        raise PermissionError("CAD source external side effect denied: " + event)
    if event == "open" and args:
        target = args[0]
        if isinstance(target, (str, bytes, _os.PathLike)):
            mode = str(args[1] if len(args) > 1 else "r")
            writing = any(flag in mode for flag in ("w", "a", "x", "+"))
            roots = (_OUTPUT,) if writing else _ALLOWED_READS
            if not _inside(target, roots):
                raise PermissionError("CAD source file access denied: " + str(target))

_sys.addaudithook(_audit)
_spec = _importlib_util.spec_from_file_location("_sindri_product_model", _SOURCE)
if _spec is None or _spec.loader is None:
    raise RuntimeError("Unable to load CAD source")
_module = _importlib_util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
_user_gen_step = getattr(_module, "gen_step", None)
if not callable(_user_gen_step):
    raise RuntimeError("CAD source must define gen_step")

def gen_step():
    signature = _inspect.signature(_user_gen_step)
    positional = [
        parameter for parameter in signature.parameters.values()
        if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
    ]
    if not positional:
        result = _user_gen_step()
    elif len(positional) == 1 and all(
        parameter.default is not parameter.empty
        or parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD)
        or parameter is positional[0]
        for parameter in signature.parameters.values()
    ):
        result = _user_gen_step(_PARAMS)
    else:
        raise TypeError("gen_step must accept zero arguments or one params mapping")
    return result
"""


def run_tool(
    argv: list[str], *, cwd: Path = ROOT, timeout: int = TOOL_TIMEOUT_SECONDS, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", ""),
        "PYTHONPATH": os.pathsep.join(
            [
                str(ROOT / "packages" / "cadpy" / "src"),
                str(MODULE_DIR / "scripts"),
            ]
        ),
    }
    result = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        input=stdin,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    output_size = len(result.stdout.encode()) + len(result.stderr.encode())
    if output_size > MAX_TOOL_OUTPUT:
        raise RuntimeError("CAD tool output exceeded the 1 MB safety limit")
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail[-6000:] or f"CAD tool failed with exit code {result.returncode}")
    return result


def topology_leaf_nodes(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    root = (manifest.get("assembly") or {}).get("root")
    if not isinstance(root, dict):
        return []
    result: list[dict[str, Any]] = []

    def visit(node: dict[str, Any]) -> None:
        children = [item for item in node.get("children") or [] if isinstance(item, dict)]
        if not children and node.get("nodeType") == "part":
            result.append(node)
        for child in children:
            visit(child)

    visit(root)
    return result


def file_record(path: Path) -> dict[str, Any]:
    return {
        "path": repository_path(path),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def render_snapshots(
    targets: list[tuple[Path, str]], output_dir: Path
) -> tuple[dict[Path, dict[str, Any]], dict[Path, str]]:
    """Render bounded batches, keeping a failed preview isolated to its own STEP."""
    records: dict[Path, dict[str, Any]] = {}
    warnings: dict[Path, str] = {}

    def render(batch: list[tuple[Path, str]]) -> None:
        with tempfile.TemporaryDirectory(prefix=".snapshots-", dir=output_dir) as directory:
            staging = Path(directory)
            jobs = [
                {
                    "input": str(step),
                    "outputs": [{"path": str(staging / f"{index}.png"), "camera": "iso"}],
                    "appearance": "workbench",
                    "display": {"mode": "solid"},
                    "render": {"sizeProfile": profile},
                }
                for index, (step, profile) in enumerate(batch)
            ]
            try:
                run_tool([sys.executable, str(SNAPSHOT_TOOL), "--job", "-"], cwd=output_dir, stdin=json.dumps(jobs))
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                if len(batch) == 1:
                    warnings[batch[0][0]] = str(exc)
                else:
                    for target in batch:
                        render([target])
                return
            for index, (step, _) in enumerate(batch):
                outputs = list(staging.glob(f"{index}_*.png"))
                if len(outputs) != 1:
                    warnings[step] = "snapshot command did not return one output"
                    continue
                snapshot_path = step.with_name("snapshot.png")
                outputs[0].replace(snapshot_path)
                records[step] = file_record(snapshot_path)

    for start in range(0, len(targets), SNAPSHOT_BATCH_SIZE):
        render(targets[start : start + SNAPSHOT_BATCH_SIZE])
    for step in warnings:
        step.with_name("snapshot.png").unlink(missing_ok=True)
    return records, warnings


def export_part_artifacts(
    step_path: Path,
    output_dir: Path,
    parts: list[dict[str, Any]],
    *,
    linear: float,
    angular: float,
    assembly_record: dict[str, Any],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Export each named leaf as a local-origin, independently printable package."""
    import build123d
    from OCP.BRepMesh import BRepMesh_IncrementalMesh

    from cadpy.step_export import export_build123d_step_scene
    from cadpy.step_scene import (
        load_step_scene,
        occurrence_selector_id,
        scene_export_shape,
        scene_leaf_occurrences,
        scene_occurrence_prototype_shape,
    )
    from cadpy.stl import export_shape_stl
    from cadpy.threemf import export_shape_3mf

    scene = load_step_scene(step_path)
    leaves = {occurrence_selector_id(node): node for node in scene_leaf_occurrences(scene)}
    exported: dict[str, dict[str, dict[str, Any]]] = {}
    for part in parts:
        part_id = part["id"]
        occurrence_id = part["occurrenceId"]
        node = leaves.get(occurrence_id)
        if node is None:
            raise RuntimeError(f"CAD occurrence disappeared before part export: {occurrence_id}")
        part_dir = output_dir / "parts" / part_id
        part_dir.mkdir(parents=True, exist_ok=True)
        part_step = part_dir / "model.step"
        part_stl = part_dir / "model.stl"
        part_3mf = part_dir / "model.3mf"

        shape = build123d.Shape(obj=scene_occurrence_prototype_shape(scene, node))
        shape.label = part_id
        part_scene = export_build123d_step_scene(
            shape,
            part_step,
            text_to_cad_entry_kind="part",
            source_path=assembly_record["path"],
            source_hash=assembly_record["sha256"],
        )
        raw_shape = scene_export_shape(part_scene)
        mesher = BRepMesh_IncrementalMesh(raw_shape, linear, False, angular, True)
        mesher.Perform()
        if not mesher.IsDone():
            raise RuntimeError(f"CAD part meshing failed: {part_id}")
        export_shape_stl(raw_shape, part_stl)
        export_shape_3mf(raw_shape, part_3mf)

        exported[part_id] = {
            "step": file_record(part_step),
            "stl": file_record(part_stl),
            "threeMf": file_record(part_3mf),
        }
    return exported


def generate(input_path: Path, output_dir: Path, *, render_snapshot: bool = True) -> dict[str, Any]:
    input_path = resolve_repository_path(input_path, label="CAD input", base=Path.cwd())
    output_dir = resolve_repository_path(output_dir, label="CAD output", base=Path.cwd())
    value = read_json(input_path, label="CAD input")
    if value.get("schemaVersion") != 1:
        raise ValueError("CAD input must use schemaVersion 1")

    source = resolve_repository_path(value.get("source") or "", label="CAD source", base=input_path.parent)
    if not source.is_file() or source.suffix != ".py":
        raise ValueError("CAD source must be an existing project-local .py file")
    source_bytes = source.read_bytes()
    source_hash = sha256_bytes(source_bytes)
    if value.get("sourceSha256") != source_hash:
        raise ValueError("CAD source SHA-256 does not match cad-input.json")
    validate_source(source)

    parameters_file = resolve_repository_path(
        value.get("parametersFile") or "",
        label="CAD parameters",
        base=input_path.parent,
    )
    parameters = read_json(parameters_file, label="CAD parameters")
    if not all(
        isinstance(item, (int, float))
        and not isinstance(item, bool)
        and math.isfinite(float(item))
        for item in parameters.values()
    ):
        raise ValueError("CAD parameters must contain finite numeric values only")
    parts = validate_parts(value.get("parts"))
    locked_assets = validate_asset_locks(value.get("lockedAssets"))
    allowed_asset_paths = [ROOT / item["path"] for item in locked_assets if item.get("path")]

    mesh = value.get("mesh") or {}
    if not isinstance(mesh, dict):
        raise ValueError("mesh must be an object")
    linear = float(mesh.get("linearDeflection", 0.02))
    angular = float(mesh.get("angularDeflection", 0.05))
    if not (0 < linear <= 10 and 0 < angular <= 3.2):
        raise ValueError("mesh deflections must be positive and bounded")

    output_dir.mkdir(parents=True, exist_ok=True)
    wrapper = output_dir / "_sindri_model.py"
    wrapper.write_text(
        wrapper_source(source, parameters, output_dir=output_dir, allowed_asset_paths=allowed_asset_paths),
        encoding="utf-8",
    )
    step_path = output_dir / "model.step"
    stl_path = output_dir / "model.stl"
    three_mf_path = output_dir / "model.3mf"
    native_glb_path = output_dir / "model.glb"
    run_tool(
        [
            sys.executable,
            str(STEP_TOOL),
            str(wrapper),
            "--output",
            str(step_path),
            "--stl",
            stl_path.name,
            "--3mf",
            three_mf_path.name,
            "--glb",
            native_glb_path.name,
            "--mesh-tolerance",
            str(linear),
            "--mesh-angular-tolerance",
            str(angular),
            "--force",
        ]
    )
    topology_paths = sorted(output_dir.glob(".model.step.glb"))
    if len(topology_paths) != 1:
        raise RuntimeError("CAD generation did not create exactly one model STEP topology sidecar")
    topology_path = topology_paths[0]

    inspect_result = run_tool(
        [
            sys.executable,
            str(INSPECT_TOOL),
            "refs",
            step_path.name,
            "--facts",
            "--planes",
            "--positioning",
            "--format",
            "json",
        ],
        cwd=output_dir,
    )
    inspection = json.loads(inspect_result.stdout)
    inspection_path = output_dir / "inspection.json"
    inspection_path.write_text(f"{json.dumps(inspection, ensure_ascii=False, indent=2)}\n", encoding="utf-8")

    topology = read_step_topology_manifest_from_glb(topology_path)
    if not isinstance(topology, dict):
        raise RuntimeError("CAD topology sidecar is unreadable")
    leaves = topology_leaf_nodes(topology)
    leaf_ids = [str(item.get("displayName") or "") for item in leaves]
    expected_ids = [item["id"] for item in parts]
    if sorted(leaf_ids) != sorted(expected_ids):
        raise ValueError(
            "CAD part labels do not match the printing manifest: "
            f"expected {expected_ids}, generated {leaf_ids}"
        )

    artifacts = {
        "step": file_record(step_path),
        "stl": file_record(stl_path),
        "threeMf": file_record(three_mf_path),
        "glb": file_record(native_glb_path),
        "topologyGlb": file_record(topology_path),
        "inspection": file_record(inspection_path),
    }

    manifest_parts = [
        {
            **part,
            "occurrenceId": next(
                str(node.get("occurrenceId"))
                for node in leaves
                if node.get("displayName") == part["id"]
            ),
            "bbox": next(
                node.get("bbox")
                for node in leaves
                if node.get("displayName") == part["id"]
            ),
        }
        for part in parts
    ]
    part_artifacts = export_part_artifacts(
        step_path,
        output_dir,
        manifest_parts,
        linear=linear,
        angular=angular,
        assembly_record=artifacts["step"],
    )
    for part in manifest_parts:
        part["artifacts"] = part_artifacts[part["id"]]

    snapshot_warning = None
    if render_snapshot:
        part_steps = [ROOT / part["artifacts"]["step"]["path"] for part in manifest_parts]
        snapshots, warnings = render_snapshots(
            [(step_path, "assembly"), *((part_step, "simple") for part_step in part_steps)],
            output_dir,
        )
        if step_path in snapshots:
            artifacts["snapshot"] = snapshots[step_path]
        snapshot_warning = warnings.get(step_path)
        for part, part_step in zip(manifest_parts, part_steps, strict=True):
            if part_step in snapshots:
                part["artifacts"]["snapshot"] = snapshots[part_step]

    manifest = {
        "schemaVersion": 1,
        "status": "GENERATED_UNVERIFIED",
        "generatedAt": datetime.now(UTC).isoformat(),
        "generator": {
            "module": "engineering.cad",
            "cadpy": "0.3.11",
            "upstreamCommit": "c7f194c22f78bb52db80fe99ce580319db4a62f8",
        },
        "source": {"path": repository_path(source), "sha256": source_hash},
        "parameters": {
            "path": repository_path(parameters_file),
            "sha256": sha256_file(parameters_file),
        },
        "lockedAssets": locked_assets,
        "mesh": {"linearDeflection": linear, "angularDeflection": angular},
        "geometry": {
            "units": "mm",
            "kind": topology.get("entryKind"),
            "bbox": topology.get("bbox"),
            "stats": topology.get("stats"),
            "topologySchemaVersion": topology.get("schemaVersion"),
        },
        "parts": manifest_parts,
        "artifacts": artifacts,
        "validation": {
            "sourceRestricted": True,
            "sourceHashMatched": True,
            "partLabelsMatched": True,
            "snapshot": "generated" if "snapshot" in artifacts else "unavailable",
            **({"snapshotWarning": snapshot_warning} if snapshot_warning else {}),
        },
    }
    manifest_path = output_dir / "cad-manifest.json"
    manifest_path.write_text(f"{json.dumps(manifest, ensure_ascii=False, indent=2)}\n", encoding="utf-8")
    wrapper.unlink(missing_ok=True)
    return {**manifest, "manifest": file_record(manifest_path)}


def forward(tool: Path, argv: list[str]) -> int:
    result = subprocess.run([sys.executable, str(tool), *argv], cwd=ROOT, check=False)
    return int(result.returncode)


def inspect_args(argv: list[str]) -> list[str]:
    if not argv:
        raise ValueError("inspect requires a STEP target")
    if argv[0] in {"refs", "diff", "frame", "measure", "align", "worker", "batch"}:
        return argv
    translated = [item for item in argv if item != "--json"]
    target = resolve_repository_path(translated[0], label="inspect target", base=Path.cwd())
    if not target.is_file() or target.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("inspect target must be an existing repository STEP file")
    translated[0] = str(target)
    output_format = "json" if "--json" in argv else "text"
    return [
        "refs",
        *translated,
        "--facts",
        "--positioning",
        "--planes",
        "--format",
        output_format,
    ]


def snapshot(target: Path, output: Path) -> int:
    target = resolve_repository_path(target, label="snapshot target", base=Path.cwd())
    output = resolve_repository_path(output, label="snapshot output", base=Path.cwd())
    if not target.is_file() or target.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("snapshot target must be an existing repository STEP file")
    output.parent.mkdir(parents=True, exist_ok=True)
    existing = {
        item.resolve()
        for item in output.parent.iterdir()
        if item.is_file() and item.stem.startswith(f"{output.stem}_") and item.suffix == output.suffix
    }
    code = forward(SNAPSHOT_TOOL, ["--input", str(target), "--output", str(output)])
    if code != 0:
        return code
    if output.is_file():
        return 0
    generated = [
        item
        for item in output.parent.iterdir()
        if item.is_file()
        and item.resolve() not in existing
        and item.stem.startswith(f"{output.stem}_")
        and item.suffix == output.suffix
    ]
    if len(generated) != 1:
        raise RuntimeError(f"snapshot did not produce one exact output for {output}")
    generated[0].replace(output)
    return 0


def publish(source: Path, label: str) -> dict[str, Any]:
    source = resolve_repository_path(source, label="publish source")
    validate_source(source)
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "cad"
    versions_root = MODULE_DIR / "artifacts" / "versions"
    versions_root.mkdir(parents=True, exist_ok=True)
    existing = [
        int(match.group(1))
        for path in versions_root.iterdir()
        if (match := re.match(r"v(\d+)_", path.name))
    ]
    version = max(existing, default=0) + 1
    output_dir = versions_root / f"v{version}_{slug}"
    publish_input = output_dir / "cad-input.json"
    parameters = output_dir / "parameters.json"
    output_dir.mkdir(parents=True, exist_ok=False)
    parameters.write_text("{}\n", encoding="utf-8")
    publish_input.write_text(
        f"{json.dumps({'schemaVersion': 1, 'source': repository_path(source), 'sourceSha256': sha256_file(source), 'parametersFile': repository_path(parameters), 'parts': [{'id': source.stem.replace('_', '-'), 'quantity': 1, 'interface': 'interactive CAD source'}], 'lockedAssets': [], 'mesh': {'linearDeflection': 0.02, 'angularDeflection': 0.05}}, indent=2)}\n",
        encoding="utf-8",
    )
    return generate(publish_input, output_dir)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sindri-cad")
    sub = parser.add_subparsers(dest="command", required=True)
    generate_parser = sub.add_parser("generate")
    generate_parser.add_argument("input", type=Path)
    generate_parser.add_argument("--out", type=Path, required=True)
    inspect_parser = sub.add_parser("inspect")
    inspect_parser.add_argument("args", nargs=argparse.REMAINDER)
    snapshot_parser = sub.add_parser("snapshot")
    snapshot_parser.add_argument("target")
    snapshot_parser.add_argument("--out", required=True)
    publish_parser = sub.add_parser("publish")
    publish_parser.add_argument("source", type=Path)
    publish_parser.add_argument("--label", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        result = generate(args.input, args.out)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "inspect":
        return forward(INSPECT_TOOL, inspect_args(args.args))
    if args.command == "snapshot":
        return snapshot(Path(args.target), Path(args.out))
    if args.command == "publish":
        result = publish(args.source, args.label)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    raise SystemExit(f"unsupported CAD command: {args.command}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc)) from exc
