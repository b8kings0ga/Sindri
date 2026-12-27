from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import yaml

from mechanical_asset_tool import acquire


ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "https://api.step.parts"
USER_AGENT = "sindri-component-assets/0.2"


def request(url: str, timeout: float) -> bytes:
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, headers={"User-Agent": USER_AGENT}),
            timeout=timeout,
        ) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise ValueError(f"step.parts returned HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"step.parts request failed: {exc.reason}") from exc


def fetch_json(url: str, timeout: float) -> dict[str, Any]:
    value = json.loads(request(url, timeout))
    if not isinstance(value, dict):
        raise ValueError("step.parts response must be a JSON object")
    return value


def compact(part: dict[str, Any]) -> dict[str, Any]:
    return {
        key: part.get(key)
        for key in (
            "id", "name", "category", "family", "standard", "attributes",
            "stepUrl", "pageUrl", "apiUrl", "sha256",
        )
    }


def search(query: str, limit: int, timeout: float) -> dict[str, Any]:
    params = urllib.parse.urlencode({"q": query, "page": 1, "pageSize": max(1, min(limit, 100))})
    value = fetch_json(f"{ORIGIN}/v1/parts?{params}", timeout)
    return {
        "provider": "step.parts",
        "status": "candidates",
        "selectionRequired": True,
        "items": [compact(item) for item in value.get("items", []) if isinstance(item, dict)],
    }


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "part"


def acquire_exact(part_id: str, *, asset_id: str | None, revision: str, timeout: float) -> dict[str, Any]:
    encoded = urllib.parse.quote(part_id, safe="")
    part = fetch_json(f"{ORIGIN}/v1/parts/{encoded}", timeout)
    if str(part.get("id")) != part_id:
        raise ValueError("step.parts exact part ID did not resolve to the requested record")
    expected_hash = str(part.get("sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        raise ValueError("step.parts record has no authoritative STEP SHA-256")
    step_url = urllib.parse.urljoin(f"{ORIGIN}/", str(part.get("stepUrl") or ""))
    if not step_url:
        raise ValueError("step.parts record has no STEP download")
    step_bytes = request(step_url, timeout)
    actual_hash = hashlib.sha256(step_bytes).hexdigest()
    if actual_hash != expected_hash:
        raise ValueError(f"step.parts STEP SHA-256 mismatch: expected {expected_hash}, got {actual_hash}")

    model_slug = slug(part_id)
    resolved_asset_id = asset_id or f"step-parts.{model_slug}"
    with tempfile.TemporaryDirectory(prefix="sindri-step-parts-") as temporary_name:
        temporary = Path(temporary_name)
        model = temporary / "model.step"
        model.write_bytes(step_bytes)
        preview = temporary / "preview.glb"
        subprocess.run(
            [
                str(ROOT / "modules/cad/.venv/bin/python"),
                str(ROOT / "modules/cad/scripts/step"),
                "--kind", "part",
                "--glb", preview.name,
                "--force",
                str(model),
            ],
            cwd=temporary,
            check=True,
            capture_output=True,
            text=True,
            timeout=300,
        )
        geometry = {
            "schema_version": "1.0",
            "kind": "supplier-step",
            "units": "mm",
            "source_sha256": actual_hash,
        }
        engineering = {
            "schema_version": "1.0",
            "status": "SOURCE_VERIFIED",
            "manufacturer_dimensions": part.get("attributes") or {},
            "verification": "STEP bytes matched the checksum published by step.parts.",
        }
        compatibility = {
            "schema_version": "1.0",
            "requires": [],
            "compatible_with": [],
            "selection_policy": "Explicit exact part ID; no fuzzy-search auto-selection.",
        }
        sources = {
            "schema_version": "1.0",
            "provider": "step.parts",
            "provider_part_id": part_id,
            "api_url": part.get("apiUrl") or f"{ORIGIN}/v1/parts/{encoded}",
            "page_url": part.get("pageUrl"),
            "step_url": step_url,
            "step_sha256": actual_hash,
            "upstream_commit": "c7f194c22f78bb52db80fe99ce580319db4a62f8",
        }
        for name, value in (
            ("geometry.yaml", geometry),
            ("engineering.yaml", engineering),
            ("compatibility.yaml", compatibility),
            ("sources.yaml", sources),
        ):
            (temporary / name).write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")
        specification = {
            "asset_id": resolved_asset_id,
            "revision": revision,
            "manufacturer": "step.parts catalog",
            "manufacturer_slug": "step-parts",
            "model": str(part.get("name") or part_id),
            "model_slug": model_slug,
            "category": str(part.get("category") or "standard-part"),
            "description": f"Exact step.parts part {part_id}; checksum-verified supplier STEP.",
            "status": "SOURCE_VERIFIED",
            "search": {
                "provider": "step.parts",
                "provider_part_id": part_id,
                "family": part.get("family"),
                "standard": part.get("standard"),
            },
            "files": {
                "geometry": "geometry.yaml",
                "engineering": "engineering.yaml",
                "compatibility": "compatibility.yaml",
                "preview": "preview.glb",
                "model_file": "model.step",
                "sources": "sources.yaml",
            },
        }
        spec_path = temporary / "acquire.json"
        spec_path.write_text(f"{json.dumps(specification, ensure_ascii=False, indent=2)}\n", encoding="utf-8")
        result = acquire(spec_path)
    return {
        **result,
        "provider": "step.parts",
        "providerPartId": part_id,
        "stepSha256": actual_hash,
        "selection": "explicit",
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="sindri-step-parts")
    sub = parser.add_subparsers(dest="command", required=True)
    search_parser = sub.add_parser("search")
    search_parser.add_argument("query")
    search_parser.add_argument("--limit", type=int, default=10)
    search_parser.add_argument("--timeout", type=float, default=30)
    acquire_parser = sub.add_parser("acquire")
    acquire_parser.add_argument("part_id")
    acquire_parser.add_argument("--asset-id")
    acquire_parser.add_argument("--revision", default="1.0.0")
    acquire_parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    if args.command == "search":
        value = search(args.query, args.limit, args.timeout)
    else:
        value = acquire_exact(
            args.part_id,
            asset_id=args.asset_id,
            revision=args.revision,
            timeout=args.timeout,
        )
    print(json.dumps(value, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from exc
