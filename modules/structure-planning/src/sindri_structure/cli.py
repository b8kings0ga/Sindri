from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from .artifacts import write_optimization, write_selection
from .assembly import write_assembly_optimization
from .frame import generate_frame, load_explicit_assembly, load_frame_catalog, load_frame_request
from .models import load_catalog, load_request
from .planner import optimize


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sindri-structure", description="Sindri structure planning module")
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate = subparsers.add_parser("validate", help="Validate a structure request and optional catalog")
    validate.add_argument("request", type=Path)
    validate.add_argument("--catalog", type=Path)
    optimize_parser = subparsers.add_parser("optimize", help="Generate and rank structure candidates")
    optimize_parser.add_argument("request", type=Path)
    optimize_parser.add_argument("--catalog", type=Path, required=True)
    optimize_parser.add_argument("--out", type=Path, required=True)
    select = subparsers.add_parser("select", help="Export one human-confirmed candidate")
    select.add_argument("optimization", type=Path)
    select.add_argument("candidate_id")
    select.add_argument("--out", type=Path, required=True)
    assembly = subparsers.add_parser("optimize-assembly", help="Validate, rank and export generic project-owned assembly candidates")
    assembly.add_argument("specification", type=Path)
    assembly.add_argument("--out", type=Path, required=True)
    for name, help_text in (
        ("build", "Build an exact Agent-authored Asset assembly with deterministic CAD, nesting and checks"),
    ):
        frame = subparsers.add_parser(name, help=help_text)
        frame.add_argument("specification", type=Path)
        frame.add_argument("--catalog", type=Path)
        frame.add_argument("--asset-root", type=Path)
        frame.add_argument("--supplier-map", type=Path)
        frame.add_argument("--out", type=Path, required=True)
    return parser


def _error(error: Exception, *, status: str = "INVALID") -> int:
    print(json.dumps({"status": status, "error": f"{type(error).__name__}: {error}"}, ensure_ascii=False, indent=2), file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "validate":
            raw = json.loads(args.request.read_text(encoding="utf-8")) if args.request.suffix.lower() == ".json" else yaml.safe_load(args.request.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("kind") == "explicit-asset-assembly":
                request = load_explicit_assembly(args.request)
                catalog = None
                kind = "explicit-asset-assembly"
            elif isinstance(raw, dict) and "layout" in raw and "envelope" in raw:
                request = load_frame_request(args.request)
                catalog = load_frame_catalog(args.catalog) if args.catalog else None
                if catalog:
                    profile_ids = {item.id for item in catalog.profiles}
                    panel_ids = {item.id for item in catalog.panels}
                    if request.material_system.profile_id not in profile_ids or request.material_system.panel_id not in panel_ids:
                        raise ValueError("frame request selects a profile or panel absent from the catalog")
                kind = "frame-system"
            else:
                request = load_request(args.request)
                catalog = load_catalog(args.catalog) if args.catalog else None
                kind = "structure-request"
            print(json.dumps({
                "status": "VALID",
                "kind": kind,
                "request": str(args.request),
                "name": request.metadata.name,
                "catalog": str(args.catalog) if args.catalog else None,
                "catalog_verified": (catalog.verified if hasattr(catalog, "verified") else catalog.metadata.verified) if catalog else None,
            }, ensure_ascii=False))
            return 0
        if args.command == "optimize":
            request = load_request(args.request)
            catalog = load_catalog(args.catalog)
            result = optimize(request, catalog)
            write_optimization(result, args.out)
            print(json.dumps({
                "status": result["status"],
                "optimization": str(args.out / "optimization.json"),
                "recommended_candidate_id": result["recommended_candidate_id"],
                "candidate_ids": [item["id"] for item in result["candidates"]],
            }, ensure_ascii=False))
            return 0 if result["candidates"] else 4
        if args.command == "optimize-assembly":
            result = write_assembly_optimization(args.out, args.specification)
            print(json.dumps({
                "status": "GENERATED",
                "candidate_id": result["candidate_id"],
                "candidate_key": result["candidate_key"],
                "optimization": str(args.out / "optimization.json"),
                "preview": str(args.out / "candidates" / result["candidate_key"] / "preview.glb"),
                "assembly": str(args.out / "assembly.json"),
            }, ensure_ascii=False))
            return 0
        if args.command == "build":
            raw = json.loads(args.specification.read_text(encoding="utf-8")) if args.specification.suffix.lower() == ".json" else yaml.safe_load(args.specification.read_text(encoding="utf-8"))
            if raw.get("kind") != "explicit-asset-assembly":
                raise ValueError("build requires kind: explicit-asset-assembly; Agent-authored members, panels and joints are not optional")
            result = generate_frame(args.specification, args.catalog, args.out, args.supplier_map, args.asset_root)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        candidate = write_selection(args.optimization, args.candidate_id, args.out)
        print(json.dumps({
            "status": candidate["status"],
            "candidate_id": candidate["id"],
            "plan": str(args.out / "plan.json"),
            "fem_input": str(args.out / "fem-input.yaml") if (args.out / "fem-input.yaml").exists() else None,
        }, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, ValidationError, json.JSONDecodeError) as error:
        return _error(error)
    except Exception as error:
        return _error(error)


if __name__ == "__main__":
    raise SystemExit(main())
