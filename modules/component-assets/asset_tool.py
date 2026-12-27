from __future__ import annotations

import argparse
import hashlib
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps
import yaml


ROOT = Path(__file__).resolve().parents[2]
ASSET_ROOT = ROOT / "assets" / "electronics"
CATALOG = ASSET_ROOT / "catalog.json"
ID_RE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")
REV_RE = re.compile(r"^\d+\.\d+\.\d+$")
MAX_BYTES = 20 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}


class PreviewImageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.images: list[str] = []
        self.fallback_images: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value for key, value in attrs if value}
        if tag.lower() == "meta" and values.get("property", values.get("name", "")).lower() in {"og:image", "twitter:image", "twitter:image:src"}:
            if values.get("content"):
                self.images.append(values["content"])
        elif tag.lower() == "link" and values.get("rel", "").lower() == "image_src" and values.get("href"):
            self.images.append(values["href"])
        elif tag.lower() == "img":
            source = values.get("data-zoom-image") or values.get("data-largeimg") or values.get("data-src") or values.get("data-original") or values.get("src")
            if source and not source.startswith("data:") and not source.lower().endswith(".svg"):
                self.fallback_images.append(source)


class ProductGalleryParser(HTMLParser):
    """Collect structured and gallery-like image references without selecting one."""

    def __init__(self) -> None:
        super().__init__()
        self.candidates: list[tuple[str, str]] = []
        self.json_ld_blocks: list[str] = []
        self._json_ld = False
        self._json_ld_parts: list[str] = []

    def add(self, value: str | None, origin: str) -> None:
        if not value or value.startswith("data:"):
            return
        self.candidates.append((value, origin))

    def add_srcset(self, value: str | None, origin: str) -> None:
        if not value:
            return
        for entry in value.split(","):
            self.add(entry.strip().split()[0] if entry.strip() else None, origin)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value for key, value in attrs if value}
        tag = tag.lower()
        if tag == "script" and values.get("type", "").lower() == "application/ld+json":
            self._json_ld = True
            self._json_ld_parts = []
            return
        if tag == "meta" and values.get("property", values.get("name", "")).lower() in {"og:image", "twitter:image", "twitter:image:src"}:
            self.add(values.get("content"), "social-preview")
        elif tag == "link" and values.get("rel", "").lower() == "image_src":
            self.add(values.get("href"), "declared-image")
        elif tag == "img":
            for key in ("data-zoom-image", "data-largeimg", "data-original", "data-src", "src"):
                self.add(values.get(key), f"img:{key}")
            self.add_srcset(values.get("data-srcset") or values.get("srcset"), "img:srcset")
        elif tag == "source":
            self.add_srcset(values.get("data-srcset") or values.get("srcset"), "source:srcset")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._json_ld:
            self.json_ld_blocks.append("".join(self._json_ld_parts))
            self._json_ld = False
            self._json_ld_parts = []

    def handle_data(self, data: str) -> None:
        if self._json_ld:
            self._json_ld_parts.append(data)


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def write_json(path: Path, value: object) -> None:
    path.write_bytes(json_bytes(value))


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_record(path: Path, base: Path) -> dict[str, object]:
    return {"path": path.relative_to(base).as_posix(), "bytes": path.stat().st_size, "sha256": digest_file(path)}


def split_ref(value: str) -> tuple[str, str | None]:
    asset_id, marker, revision = value.partition("@")
    if not ID_RE.fullmatch(asset_id) or (marker and not REV_RE.fullmatch(revision)):
        raise ValueError("asset reference must be <asset-id>[@<semver>]")
    return asset_id, revision if marker else None


def component_directories(root: Path = ASSET_ROOT) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(path.parent for path in root.glob("*/*/*/component.json"))


def load_packages(root: Path = ASSET_ROOT) -> list[dict]:
    packages = []
    for directory in component_directories(root):
        component = json.loads((directory / "component.json").read_text())
        packages.append({**component, "directory": directory})
    return packages


def public_component(component: dict) -> dict:
    return {key: value for key, value in component.items() if key != "directory"}


def expected_directory(component: dict, root: Path = ASSET_ROOT) -> Path:
    return root / component["manufacturer_slug"] / component["mpn_slug"] / component["revision"]


def repository_path(path: Path, root: Path = ASSET_ROOT) -> str:
    """Return a stable path for the real repository and isolated test libraries."""
    resolved = path.resolve()
    base = ROOT if resolved.is_relative_to(ROOT) else root.resolve()
    return resolved.relative_to(base).as_posix()


def resolve_local_source(value: str, root: Path = ASSET_ROOT) -> Path:
    if not isinstance(value, str) or Path(value).is_absolute() or ".." in Path(value).parts:
        raise ValueError("local asset source path must be relative and cannot escape its library")
    for base in (ROOT, root.resolve()):
        candidate = (base / value).resolve()
        if candidate.is_file() and candidate.is_relative_to(base):
            return candidate
    raise ValueError("local asset source is missing or outside repository")


def validate_package(directory: Path, seen: set[str]) -> dict:
    component_file = directory / "component.json"
    component = json.loads(component_file.read_text())
    required = {
        "schema_version", "asset_id", "revision", "manufacturer", "manufacturer_slug", "mpn", "mpn_slug",
        "category", "lifecycle", "status", "package", "capabilities", "mechanical", "appearance",
        "symbol", "pins", "sources", "procurement", "files",
    }
    missing = sorted(required - set(component))
    if missing:
        raise ValueError(f"{directory}: missing component fields: {', '.join(missing)}")
    ref = f"{component['asset_id']}@{component['revision']}"
    if ref in seen:
        raise ValueError(f"duplicate asset revision: {ref}")
    seen.add(ref)
    if not ID_RE.fullmatch(component["asset_id"]) or not REV_RE.fullmatch(component["revision"]):
        raise ValueError(f"invalid asset identity: {ref}")
    if directory.resolve() != expected_directory(component, directory.parents[2]).resolve():
        raise ValueError(f"asset directory does not match metadata: {ref}")
    if component["lifecycle"] not in {"active", "nrnd", "obsolete", "unknown", "custom"}:
        raise ValueError(f"invalid lifecycle: {ref}")
    for name in ("appearance", "symbol", "pins", "sources"):
        value = component[name]
        if not isinstance(value, str) or Path(value).is_absolute() or ".." in Path(value).parts:
            raise ValueError(f"unsafe {name} path: {ref}")
        if not (directory / value).is_file():
            raise ValueError(f"missing {name}: {ref}")
    appearances = component.get("appearances")
    if appearances is not None:
        if not isinstance(appearances, list) or not appearances:
            raise ValueError(f"appearances must be a non-empty list: {ref}")
        appearance_names = set()
        for index, record in enumerate(appearances):
            if not isinstance(record, dict) or not isinstance(record.get("name"), str) or not isinstance(record.get("path"), str):
                raise ValueError(f"invalid appearance record: {ref}")
            if record["name"] in appearance_names:
                raise ValueError(f"duplicate appearance name: {ref}:{record['name']}")
            appearance_names.add(record["name"])
            path = Path(record["path"])
            if path.is_absolute() or ".." in path.parts or not (directory / path).is_file():
                raise ValueError(f"unsafe or missing appearance path: {ref}:{record['path']}")
            if index == 0 and record["path"] != component["appearance"]:
                raise ValueError(f"first appearance must be the primary appearance: {ref}")
    pins = json.loads((directory / component["pins"]).read_text())
    names = set()
    for pin in pins.get("pins", []):
        if pin.get("name") in names:
            raise ValueError(f"duplicate pin name in {ref}")
        names.add(pin.get("name"))
        if not (0 <= pin.get("x", -1) <= 1 and 0 <= pin.get("y", -1) <= 1):
            raise ValueError(f"pin coordinate is outside normalized bounds in {ref}")
    for record in component["files"]:
        file = directory / record.get("path", "")
        if not file.is_file() or file.stat().st_size != record.get("bytes") or digest_file(file) != record.get("sha256"):
            raise ValueError(f"asset file hash changed: {ref}:{record.get('path')}")
    return component


def catalog_value(root: Path = ASSET_ROOT) -> dict:
    seen: set[str] = set()
    components = [validate_package(directory, seen) for directory in component_directories(root)]
    components.sort(key=lambda item: (item["asset_id"], tuple(int(v) for v in item["revision"].split("."))))
    return {
        "schema_version": "1.0",
        "components": [
            {
                "ref": f"{item['asset_id']}@{item['revision']}",
                "asset_id": item["asset_id"],
                "revision": item["revision"],
                "manufacturer": item["manufacturer"],
                "mpn": item["mpn"],
                "category": item["category"],
                "lifecycle": item["lifecycle"],
                "status": item["status"],
                "package": item["package"],
                "appearance_view": item.get("appearance_view", "unspecified"),
                "capabilities": item["capabilities"],
                "mechanical": item["mechanical"],
                "path": repository_path(expected_directory(item, root), root),
            }
            for item in components
        ],
    }


def atomic_write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    installed = False
    try:
        temporary.write_bytes(value)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def rebuild_catalog(root: Path = ASSET_ROOT) -> dict:
    value = catalog_value(root)
    atomic_write(root / "catalog.json", json_bytes(value))
    return value


def validate_catalog(root: Path = ASSET_ROOT) -> dict:
    value = catalog_value(root)
    if not (root / "catalog.json").is_file():
        raise ValueError("central asset catalog is missing")
    stored = json.loads((root / "catalog.json").read_text())
    if stored != value:
        raise ValueError("central asset catalog is stale")
    return {"status": "valid", "assets": len(value["components"]), "catalog_sha256": digest_file(root / "catalog.json")}


def requirement_result(component: dict, requirements: dict) -> tuple[bool, list[str]]:
    reasons = []
    if requirements.get("category") and component.get("category") != requirements["category"]:
        reasons.append("category")
    if requirements.get("package") and component.get("package") != requirements["package"]:
        reasons.append("package")
    required_interfaces = set(requirements.get("interfaces", []))
    if not required_interfaces <= set(component.get("capabilities", {}).get("interfaces", [])):
        reasons.append("interfaces")
    capabilities = component.get("capabilities", {})
    for key, minimum in requirements.get("minimum", {}).items():
        actual = capabilities.get(key)
        if not isinstance(actual, (int, float)) or actual < minimum:
            reasons.append(f"minimum.{key}")
    for key, maximum in requirements.get("maximum", {}).items():
        actual = capabilities.get(key)
        if not isinstance(actual, (int, float)) or actual > maximum:
            reasons.append(f"maximum.{key}")
    envelope = requirements.get("max_envelope_mm")
    actual_envelope = component.get("mechanical", {}).get("envelope_mm")
    if envelope and (not isinstance(actual_envelope, list) or len(actual_envelope) != len(envelope) or any(a > b for a, b in zip(actual_envelope, envelope))):
        reasons.append("max_envelope_mm")
    return not reasons, reasons


def rank(component: dict, pinned: str | None) -> tuple:
    ref = f"{component['asset_id']}@{component['revision']}"
    status = component.get("status")
    lifecycle = component.get("lifecycle")
    availability_rank = 0 if lifecycle in {"active", "custom"} and status == "VERIFIED" else 1 if lifecycle in {"active", "custom"} and status == "SELECTED_UNVERIFIED" else 2 if status == "SELECTED_UNVERIFIED" else 3 if status == "SPECIFICATION_ONLY" else 4
    lifecycle_rank = {"active": 0, "custom": 0, "unknown": 1, "nrnd": 2, "obsolete": 3}.get(lifecycle, 4)
    revision = tuple(-int(value) for value in component["revision"].split("."))
    return (0 if pinned == ref else 1, availability_rank, lifecycle_rank, revision, ref)


def search_assets(requirements: dict, root: Path = ASSET_ROOT) -> dict:
    pinned = requirements.get("pinned")
    matches, rejected = [], []
    for component in load_packages(root):
        compatible, reasons = requirement_result(component, requirements)
        record = {"ref": f"{component['asset_id']}@{component['revision']}", "manufacturer": component["manufacturer"], "mpn": component["mpn"]}
        (matches if compatible else rejected).append({**record, **({} if compatible else {"reasons": reasons})})
    by_ref = {f"{item['asset_id']}@{item['revision']}": item for item in load_packages(root)}
    matches.sort(key=lambda item: rank(by_ref[item["ref"]], pinned))
    return {"status": "matched" if matches else "acquisition_required", "selected": matches[0] if matches else None, "matches": matches, "rejected": rejected}


def safe_remote_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("asset URL must be credential-free HTTPS")
    for result in socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM):
        address = ipaddress.ip_address(result[4][0])
        if not address.is_global:
            raise ValueError("asset URL resolves to a private or non-global address")


def fetch_remote(url: str, referer: str | None = None) -> tuple[bytes, str, str]:
    safe_remote_url(url)
    if referer:
        safe_remote_url(referer)
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 SindriComponentAssets/0.1",
        "Accept": "image/avif,image/webp,image/png,image/jpeg;q=0.9,*/*;q=0.2",
        **({"Referer": referer} if referer else {}),
    }
    with httpx.Client(follow_redirects=False, timeout=12) as client:
        current = url
        for _ in range(4):
            with client.stream("GET", current, headers=headers) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("asset redirect has no location")
                    current = str(response.url.join(location))
                    safe_remote_url(current)
                    continue
                response.raise_for_status()
                media_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                if media_type not in ALLOWED_IMAGE_TYPES:
                    raise ValueError(f"unsupported asset MIME type: {media_type or 'missing'}")
                chunks, total = [], 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ValueError("asset exceeds maximum download size")
                    chunks.append(chunk)
                return b"".join(chunks), media_type, current
        raise ValueError("asset exceeded redirect limit")


def fetch_page_html(url: str) -> tuple[str, str]:
    safe_remote_url(url)
    with httpx.Client(follow_redirects=False, timeout=12) as client:
        current = url
        for _ in range(4):
            response = client.get(current, headers={"User-Agent": "SindriComponentAssets/0.1"})
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("asset page redirect has no location")
                current = str(response.url.join(location))
                safe_remote_url(current)
                continue
            response.raise_for_status()
            media_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            if media_type not in {"text/html", "application/xhtml+xml"}:
                raise ValueError(f"asset discovery page has unsupported MIME type: {media_type or 'missing'}")
            if len(response.content) > 4 * 1024 * 1024:
                raise ValueError("asset discovery page exceeds maximum size")
            return response.text, current
        raise ValueError("asset page exceeded redirect limit")


def _json_image_values(value: object, within_product: bool = False) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        kind = value.get("@type")
        product = within_product or kind == "Product" or (isinstance(kind, list) and "Product" in kind)
        for key, child in value.items():
            if key == "image" and product:
                if isinstance(child, str):
                    found.append(child)
                elif isinstance(child, list):
                    found.extend(item for item in child if isinstance(item, str))
                elif isinstance(child, dict) and isinstance(child.get("url"), str):
                    found.append(child["url"])
            found.extend(_json_image_values(child, product))
    elif isinstance(value, list):
        for child in value:
            found.extend(_json_image_values(child, within_product))
    return found


def page_image_candidates(page_url: str, page_html: str) -> list[dict]:
    parser = ProductGalleryParser()
    parser.feed(page_html)
    pairs = list(parser.candidates)
    for block in parser.json_ld_blocks:
        try:
            document = json.loads(block)
        except json.JSONDecodeError:
            continue
        pairs.extend((value, "product-jsonld") for value in _json_image_values(document))
    normalized_html = html.unescape(page_html).replace("\\/", "/").replace("\\u0026", "&")
    raster_pattern = re.compile(r"https?://[^\s\"'<>]+?\.(?:png|jpe?g|webp)(?:\?[^\s\"'<>]*)?", re.IGNORECASE)
    pairs.extend((match.group(0), "page-raster-url") for match in raster_pattern.finditer(normalized_html))
    records: dict[str, dict] = {}
    for raw_url, origin in pairs:
        value = html.unescape(raw_url).replace("\\/", "/").replace("\\u0026", "&")
        url = urljoin(page_url, value)
        parsed_url = urlparse(url)
        url = parsed_url._replace(path=re.sub(r"/{2,}", "/", parsed_url.path)).geturl()
        if urlparse(url).scheme != "https" or Path(urlparse(url).path).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            continue
        record = records.setdefault(url, {"url": url, "origins": []})
        if origin not in record["origins"]:
            record["origins"].append(origin)
    priority = {"product-jsonld": 0, "img:data-zoom-image": 1, "img:data-largeimg": 1, "declared-image": 2, "img:srcset": 2, "source:srcset": 2, "page-raster-url": 3, "social-preview": 5}

    def resolution_hint(url: str) -> int:
        dimensions = [(int(width), int(height)) for width, height in re.findall(r"(\d{2,4})x(\d{2,4})", url)]
        return max((width * height for width, height in dimensions), default=0)

    return sorted(records.values(), key=lambda item: (min(priority.get(origin, 4) for origin in item["origins"]), -resolution_hint(item["url"]), item["url"]))


def parse_product_page(page_url: str, match: str | None = None, limit: int = 40) -> dict:
    if limit < 1 or limit > 100:
        raise ValueError("parse-page limit must be between 1 and 100")
    page_html, final_page_url = fetch_page_html(page_url)
    candidates = page_image_candidates(final_page_url, page_html)
    if match:
        candidates = [item for item in candidates if match.lower() in item["url"].lower()]
    results = []
    rejection_markers = ("banner", "hero", "feature", "application", "advert", "scene", "logo", "family", "icon", "avatar", "sprite")
    for candidate in candidates[:limit]:
        url = candidate["url"]
        signals = sorted({marker for marker in rejection_markers if marker in url.lower()})
        try:
            raw, media_type, final_url = fetch_remote(url, final_page_url)
            with Image.open(BytesIO(raw)) as image:
                width, height = image.size
            results.append({
                **candidate,
                "status": "fetched",
                "final_url": final_url,
                "media_type": media_type,
                "width": width,
                "height": height,
                "bytes": len(raw),
                "sha256": digest_bytes(raw),
                "rejection_signals": signals,
            })
        except (ValueError, httpx.HTTPError, OSError) as error:
            results.append({**candidate, "status": "rejected", "reason": str(error), "rejection_signals": signals})
    return {
        "status": "parsed",
        "page_url": page_url,
        "final_page_url": final_page_url,
        "match": match,
        "discovered": len(candidates),
        "probed": len(results),
        "candidates": results,
    }


def discover_page_image(url: str) -> tuple[bytes, str, str]:
    page_html, current = fetch_page_html(url)
    parser = PreviewImageParser(); parser.feed(page_html)
    candidates = parser.images or parser.fallback_images
    if not candidates:
        raise ValueError("asset page has no declared preview image")
    for candidate in candidates[:24]:
        image_url = urljoin(current, candidate)
        if any(marker in image_url.lower() for marker in ("logo", "icon", "sprite", "avatar")):
            continue
        try:
            raw, image_type, final_url = fetch_remote(image_url, current)
            with Image.open(BytesIO(raw)) as image:
                if image.width >= 240 and image.height >= 180:
                    return raw, image_type, final_url
        except (ValueError, httpx.HTTPError, OSError):
            continue
    raise ValueError("asset page has no suitable product preview image")


def placeholder(spec: dict) -> Image.Image:
    width, height = spec.get("render", {}).get("size", [640, 420])
    color = spec.get("render", {}).get("color", "#233127")
    accent = spec.get("render", {}).get("accent", "#b7ff63")
    image = Image.new("RGB", (int(width), int(height)), color)
    draw = ImageDraw.Draw(image)
    margin = max(12, int(min(width, height) * 0.06))
    draw.rounded_rectangle((margin, margin, width - margin, height - margin), radius=24, outline=accent, width=5)
    title = spec.get("mpn") or spec.get("asset_id")
    subtitle = spec.get("manufacturer", "Sindri")
    font = ImageFont.load_default(size=max(14, int(min(width, height) * 0.07)))
    small = ImageFont.load_default(size=max(11, int(min(width, height) * 0.035)))
    title_box = draw.textbbox((0, 0), title, font=font)
    draw.text(((width - (title_box[2] - title_box[0])) / 2, height * 0.44), title, fill="white", font=font)
    sub_box = draw.textbbox((0, 0), subtitle, font=small)
    draw.text(((width - (sub_box[2] - sub_box[0])) / 2, height * 0.60), subtitle, fill=accent, font=small)
    return image


def package_top_view(spec: dict) -> Image.Image:
    """Render a deterministic orthographic package view from manufacturer package data."""
    render = spec.get("render", {})
    width, height = (int(value) for value in render.get("size", [900, 700]))
    body_mm = render.get("body_mm") or spec.get("mechanical", {}).get("envelope_mm", [6, 6])[:2]
    if not isinstance(body_mm, list) or len(body_mm) < 2 or min(body_mm[:2]) <= 0:
        raise ValueError("package-top-view requires positive body_mm dimensions")
    package = str(render.get("package_family", spec.get("package", ""))).lower()
    pin_count = int(render.get("pin_count", 0))
    if pin_count < 0 or pin_count > 256:
        raise ValueError("package-top-view pin_count is invalid")

    image = Image.new("RGBA", (width, height), "#f2f0eb")
    draw = ImageDraw.Draw(image)
    margin = int(min(width, height) * 0.15)
    available_w, available_h = width - margin * 2, height - margin * 2
    aspect = float(body_mm[0]) / float(body_mm[1])
    body_w = min(available_w, int(available_h * aspect))
    body_h = min(available_h, int(available_w / aspect))
    cx, cy = width // 2, height // 2
    left, top, right, bottom = cx - body_w // 2, cy - body_h // 2, cx + body_w // 2, cy + body_h // 2
    lead = max(14, int(min(body_w, body_h) * 0.11))
    metal = "#c9ced2"
    metal_edge = "#727a80"

    def side_leads(count: int, horizontal: bool) -> None:
        if count <= 0:
            return
        if horizontal:
            pitch = body_h / count
            for index in range(count):
                y = top + (index + 0.5) * pitch
                thickness = max(4, int(pitch * 0.38))
                for x0, x1 in ((left - lead, left + 3), (right - 3, right + lead)):
                    draw.rounded_rectangle((x0, y - thickness / 2, x1, y + thickness / 2), radius=2, fill=metal, outline=metal_edge, width=2)
        else:
            pitch = body_w / count
            for index in range(count):
                x = left + (index + 0.5) * pitch
                thickness = max(4, int(pitch * 0.38))
                for y0, y1 in ((top - lead, top + 3), (bottom - 3, bottom + lead)):
                    draw.rounded_rectangle((x - thickness / 2, y0, x + thickness / 2, y1), radius=2, fill=metal, outline=metal_edge, width=2)

    def one_side_leads(count: int, side: str) -> None:
        if count <= 0:
            return
        pitch = body_h / count
        for index in range(count):
            y = top + (index + 0.5) * pitch
            thickness = max(4, int(pitch * 0.38))
            x0, x1 = (left - lead, left + 3) if side == "left" else (right - 3, right + lead)
            draw.rounded_rectangle((x0, y - thickness / 2, x1, y + thickness / 2), radius=2, fill=metal, outline=metal_edge, width=2)

    if any(marker in package for marker in ("tqfp", "lqfp", "qfp")):
        per_side = max(1, pin_count // 4)
        side_leads(per_side, True); side_leads(per_side, False)
    elif any(marker in package for marker in ("qfn", "son", "lga")) and render.get("hide_pads"):
        pass
    elif any(marker in package for marker in ("qfn", "son", "lga")):
        edge_counts = render.get("edge_pin_counts")
        counts = [max(1, pin_count // 4)] * 4
        if isinstance(edge_counts, list) and len(edge_counts) == 4:
            counts = [int(value) for value in edge_counts]
        pad = max(5, int(min(body_w, body_h) * 0.035))
        for side in range(4):
            span = body_h if side < 2 else body_w
            pitch = span / counts[side]
            for index in range(counts[side]):
                position = (index + 0.5) * pitch
                if side == 0: box = (left - pad, top + position - pad / 2, left + pad, top + position + pad / 2)
                elif side == 1: box = (right - pad, top + position - pad / 2, right + pad, top + position + pad / 2)
                elif side == 2: box = (left + position - pad / 2, top - pad, left + position + pad / 2, top + pad)
                else: box = (left + position - pad / 2, bottom - pad, left + position + pad / 2, bottom + pad)
                draw.rectangle(box, fill=metal, outline=metal_edge, width=1)
    elif pin_count == 2 or any(marker in package for marker in ("do-214", "2512", "resistor", "diode")):
        terminal_w = max(lead, int(body_w * 0.18))
        draw.rounded_rectangle((left - terminal_w, top + body_h * 0.12, left + body_w * 0.08, bottom - body_h * 0.12), radius=6, fill=metal, outline=metal_edge, width=2)
        draw.rounded_rectangle((right - body_w * 0.08, top + body_h * 0.12, right + terminal_w, bottom - body_h * 0.12), radius=6, fill=metal, outline=metal_edge, width=2)
    else:
        side_counts = render.get("side_pin_counts")
        if isinstance(side_counts, list) and len(side_counts) == 2:
            one_side_leads(int(side_counts[0]), "left"); one_side_leads(int(side_counts[1]), "right")
        else:
            side_leads(max(1, pin_count // 2), True)

    radius = max(8, int(min(body_w, body_h) * 0.055))
    draw.rounded_rectangle((left + 10, top + 12, right + 10, bottom + 12), radius=radius, fill="#d5d2cb")
    metal_lid = render.get("body_style") == "metal-lid"
    body_fill = "#c8cbc8" if metal_lid else "#171a1b"
    body_outline = "#727875" if metal_lid else "#51585c"
    primary_text = "#202421" if metal_lid else "#f2f4f3"
    secondary_text = "#4f5752" if metal_lid else "#aab2b5"
    marker_fill = "#555c58" if metal_lid else "#b8bdc0"
    draw.rounded_rectangle((left, top, right, bottom), radius=radius, fill=body_fill, outline=body_outline, width=4)
    draw.ellipse((left + radius, top + radius, left + radius * 2.1, top + radius * 2.1), fill=marker_fill)
    if metal_lid:
        vent = max(7, int(min(body_w, body_h) * 0.025))
        draw.ellipse((cx - vent, top + body_h * 0.22 - vent, cx + vent, top + body_h * 0.22 + vent), fill="#3e4440")
    title = str(spec.get("mpn") or spec["asset_id"])
    subtitle = str(spec.get("manufacturer", ""))
    title_font = ImageFont.load_default(size=max(16, int(min(body_w, body_h) * 0.09)))
    subtitle_font = ImageFont.load_default(size=max(12, int(min(body_w, body_h) * 0.045)))
    title_box = draw.textbbox((0, 0), title, font=title_font)
    draw.text((cx - (title_box[2] - title_box[0]) / 2, cy - title_font.size * 0.65), title, fill=primary_text, font=title_font)
    subtitle_box = draw.textbbox((0, 0), subtitle, font=subtitle_font)
    draw.text((cx - (subtitle_box[2] - subtitle_box[0]) / 2, cy + subtitle_font.size * 0.75), subtitle, fill=secondary_text, font=subtitle_font)
    return image


def process_image(raw: bytes, spec: dict) -> tuple[bytes, dict]:
    if spec.get("render", {}).get("mode") == "package-top-view":
        image = package_top_view(spec)
        method = "manufacturer-package-data,orthographic-top-render"
    elif raw:
        with Image.open(BytesIO(raw)) as loaded:
            image = ImageOps.exif_transpose(loaded).convert("RGBA")
            background = Image.new("RGBA", image.size, image.getpixel((0, 0)))
            difference = ImageOps.grayscale(ImageOps.autocontrast(ImageChops.difference(image.convert("RGB"), background.convert("RGB"))))
            box = difference.getbbox()
            if box:
                image = image.crop(box)
            image.thumbnail((1600, 1200), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", image.size, (0, 0, 0, 0))
            canvas.alpha_composite(image)
            image = canvas
            method = "exif-orient,edge-crop,thumbnail"
    else:
        image = placeholder(spec).convert("RGBA")
        method = "local-neutral-render"
    output = BytesIO()
    image.save(output, "WEBP", lossless=True, method=6)
    return output.getvalue(), {"width": image.width, "height": image.height, "processing": method}


def neutral_symbol(spec: dict) -> bytes:
    label = str(spec.get("mpn") or spec["asset_id"]).replace("&", "&amp;").replace("<", "&lt;")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">'
        '<rect x="8" y="8" width="624" height="404" rx="28" fill="#172019" stroke="#87a67e" stroke-width="8"/>'
        f'<text x="320" y="225" text-anchor="middle" fill="#edf2e8" font-family="monospace" font-size="38">{label}</text>'
        '</svg>\n'
    ).encode()


def acquire(specification: Path, root: Path = ASSET_ROOT) -> dict:
    spec = json.loads(specification.read_text())
    required = {"asset_id", "revision", "manufacturer", "manufacturer_slug", "mpn", "mpn_slug", "category", "package"}
    missing = sorted(required - set(spec))
    if missing:
        raise ValueError(f"asset source specification is missing: {', '.join(missing)}")
    if not ID_RE.fullmatch(spec["asset_id"]) or not REV_RE.fullmatch(spec["revision"]):
        raise ValueError("invalid asset identity")
    target = root / spec["manufacturer_slug"] / spec["mpn_slug"] / spec["revision"]
    if target.exists():
        raise ValueError(f"asset revision already exists: {spec['asset_id']}@{spec['revision']}")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{spec['revision']}-", dir=target.parent))
    installed = False
    try:
        source = spec.get("source", {})
        raw, media_type, final_url = b"", "generated", None
        if source.get("url"):
            raw, media_type, final_url = fetch_remote(source["url"], source.get("page_url"))
        elif source.get("page_url") and source.get("acquire_image_from_page"):
            raw, media_type, final_url = discover_page_image(source["page_url"])
        elif source.get("local_file"):
            local = resolve_local_source(source["local_file"], root)
            if local.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                raw = local.read_bytes()
                media_type = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}[local.suffix.lower()]
        appearance, processing = process_image(raw, spec)
        (staging / "appearance.webp").write_bytes(appearance)
        source_records = [{
            "type": source.get("type", "local-generated"),
            "page_url": source.get("page_url"),
            "resource_url": final_url or source.get("url"),
            "retrieved_at": source.get("retrieved_at") or datetime.now(timezone.utc).isoformat(),
            "redistribution": source.get("redistribution", "local-only"),
            "original_sha256": digest_bytes(raw) if raw else None,
            "media_type": media_type,
            "view_name": "primary",
            **({"selection": source["selection"]} if source.get("selection") else {}),
        }]
        appearance_records = [{
            "name": "primary",
            "path": "appearance.webp",
            "view": spec.get("render", {}).get("view") or source.get("selection", {}).get("view", "unspecified"),
            "image_role": source.get("selection", {}).get("image_role", "unspecified"),
        }]
        derived_views = {"primary": {"appearance_sha256": digest_bytes(appearance), **processing}}
        additional_appearance_files = []
        additional_names = set()
        for view_source in source.get("additional_views", []):
            name = view_source.get("name")
            if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or name in additional_names or name == "primary":
                raise ValueError("additional view names must be unique lowercase slugs")
            additional_names.add(name)
            if not view_source.get("url"):
                raise ValueError(f"additional view requires a reviewed direct URL: {name}")
            view_raw, view_media_type, view_final_url = fetch_remote(view_source["url"], view_source.get("page_url") or source.get("page_url"))
            view_appearance, view_processing = process_image(view_raw, spec)
            filename = f"appearance-{name}.webp"
            (staging / filename).write_bytes(view_appearance)
            additional_appearance_files.append(filename)
            selection = view_source.get("selection", {})
            source_records.append({
                "type": view_source.get("type", source.get("type", "manufacturer-product-image")),
                "page_url": view_source.get("page_url") or source.get("page_url"),
                "resource_url": view_final_url or view_source["url"],
                "retrieved_at": view_source.get("retrieved_at") or datetime.now(timezone.utc).isoformat(),
                "redistribution": view_source.get("redistribution", source.get("redistribution", "local-only")),
                "original_sha256": digest_bytes(view_raw),
                "media_type": view_media_type,
                "view_name": name,
                **({"selection": selection} if selection else {}),
            })
            appearance_records.append({
                "name": name,
                "path": filename,
                "view": selection.get("view", "unspecified"),
                "image_role": selection.get("image_role", "unspecified"),
            })
            derived_views[name] = {"appearance_sha256": digest_bytes(view_appearance), **view_processing}
        symbol_source = source.get("symbol_file")
        if symbol_source:
            symbol = resolve_local_source(symbol_source, root)
            if symbol.suffix.lower() != ".svg":
                raise ValueError("symbol_file must be a repository-local SVG")
            (staging / "symbol.svg").write_bytes(symbol.read_bytes())
        else:
            (staging / "symbol.svg").write_bytes(neutral_symbol(spec))
        optional_files = {}
        for source_key, destination, suffixes in [
            ("footprint_file", "footprint.kicad_mod", {".kicad_mod"}),
            ("model_file", "model.step", {".step", ".stp"}),
        ]:
            if source.get(source_key):
                local = resolve_local_source(source[source_key], root)
                if local.suffix.lower() not in suffixes:
                    raise ValueError(f"{source_key} is missing, unsafe or has an invalid format")
                shutil.copy2(local, staging / destination)
                optional_files[source_key.removesuffix("_file")] = destination
        pin_map = spec.get("pin_map", {})
        pin_source = pin_map.get("source_file")
        pins = pin_map.get("pins", [])
        if pin_source:
            geometry_file = resolve_local_source(pin_source, root)
            geometry = json.loads(geometry_file.read_text())
            width, height = geometry.get("width"), geometry.get("height")
            if not isinstance(width, (int, float)) or not isinstance(height, (int, float)) or width <= 0 or height <= 0:
                raise ValueError("pin source geometry has invalid dimensions")
            pins = [
                {"name": name, "x": round(float(point["x"]) / width, 8), "y": round(float(point["y"]) / height, 8)}
                for name, point in geometry.get("pins", {}).items()
            ]
        pin_value = {
            "schema_version": "1.0",
            "coordinate_status": pin_map.get("coordinate_status", "VISUAL_SUGGESTION"),
            "electrical_status": pin_map.get("electrical_status", "UNVERIFIED"),
            "pins": pins,
        }
        write_json(staging / "pins.json", pin_value)
        sources = {
            "schema_version": "1.0",
            "sources": source_records,
            "derived": {"appearance_sha256": digest_bytes(appearance), **processing},
            "derived_views": derived_views,
        }
        write_json(staging / "sources.json", sources)
        tracked = [staging / name for name in ["appearance.webp", *additional_appearance_files, "symbol.svg", "pins.json", "sources.json", *optional_files.values()]]
        component = {
            "schema_version": "1.0",
            "asset_id": spec["asset_id"],
            "revision": spec["revision"],
            "manufacturer": spec["manufacturer"],
            "manufacturer_slug": spec["manufacturer_slug"],
            "mpn": spec["mpn"],
            "mpn_slug": spec["mpn_slug"],
            "category": spec["category"],
            "lifecycle": spec.get("lifecycle", "unknown"),
            "status": spec.get("status", "SELECTED_UNVERIFIED"),
            "package": spec["package"],
            "description": spec.get("description", ""),
            "capabilities": spec.get("capabilities", {}),
            "mechanical": spec.get("mechanical", {}),
            "appearance": "appearance.webp",
            "appearance_view": spec.get("render", {}).get("view") or source.get("selection", {}).get("view", "unspecified"),
            "appearances": appearance_records,
            "symbol": "symbol.svg",
            "pins": "pins.json",
            "sources": "sources.json",
            "procurement": spec.get("procurement", []),
            **optional_files,
            "files": [file_record(path, staging) for path in tracked],
        }
        write_json(staging / "component.json", component)
        os.replace(staging, target)
        installed = True
        rebuild_catalog(root)
        return {"status": "acquired", "ref": f"{spec['asset_id']}@{spec['revision']}", "path": repository_path(target, root)}
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        if installed:
            shutil.rmtree(target, ignore_errors=True)
            if component_directories(root):
                rebuild_catalog(root)
            else:
                (root / "catalog.json").unlink(missing_ok=True)
        raise


def find_asset(reference: str, root: Path = ASSET_ROOT) -> dict:
    asset_id, revision = split_ref(reference)
    matches = [item for item in load_packages(root) if item["asset_id"] == asset_id and (revision is None or item["revision"] == revision)]
    if not matches:
        raise ValueError(f"asset not found: {reference}")
    matches.sort(key=lambda item: tuple(int(v) for v in item["revision"].split(".")), reverse=True)
    return matches[0]


def refresh(reference: str, source_spec: Path, root: Path = ASSET_ROOT) -> dict:
    existing = find_asset(reference, root)
    spec = json.loads(source_spec.read_text())
    spec.setdefault("asset_id", existing["asset_id"])
    spec.setdefault("manufacturer", existing["manufacturer"])
    spec.setdefault("manufacturer_slug", existing["manufacturer_slug"])
    spec.setdefault("mpn", existing["mpn"])
    spec.setdefault("mpn_slug", existing["mpn_slug"])
    spec.setdefault("category", existing["category"])
    spec.setdefault("package", existing["package"])
    for key in ("lifecycle", "status", "description", "capabilities", "mechanical", "procurement"):
        if key in existing:
            spec.setdefault(key, existing[key])
    source = spec.setdefault("source", {})
    existing_directory = existing["directory"]
    if not any(source.get(key) for key in ("url", "page_url", "local_file")):
        source["local_file"] = repository_path(existing_directory / existing["appearance"], root)
    source.setdefault("symbol_file", repository_path(existing_directory / existing["symbol"], root))
    if existing.get("footprint"):
        source.setdefault("footprint_file", repository_path(existing_directory / existing["footprint"], root))
    if existing.get("model"):
        source.setdefault("model_file", repository_path(existing_directory / existing["model"], root))
    if "pin_map" not in spec:
        current_pins = json.loads((existing_directory / existing["pins"]).read_text())
        spec["pin_map"] = {
            "coordinate_status": current_pins.get("coordinate_status", "VISUAL_SUGGESTION"),
            "electrical_status": current_pins.get("electrical_status", "UNVERIFIED"),
            "pins": current_pins.get("pins", []),
        }
    if "revision" not in spec:
        major, minor, patch = (int(v) for v in existing["revision"].split("."))
        spec["revision"] = f"{major}.{minor}.{patch + 1}"
    temporary = Path(tempfile.mkstemp(suffix=".json")[1])
    try:
        write_json(temporary, spec)
        return acquire(temporary, root)
    finally:
        temporary.unlink(missing_ok=True)


def calibrate(reference: str, calibration_file: Path, root: Path = ASSET_ROOT) -> dict:
    existing = find_asset(reference, root)
    if "@" not in reference:
        raise ValueError("calibration requires an exact asset revision")
    request = json.loads(calibration_file.read_text())
    source = existing["directory"]
    appearance = source / existing["appearance"]
    if request.get("appearance_sha256") != digest_file(appearance):
        raise ValueError("calibration appearance SHA-256 does not match the locked revision")
    current_pins = json.loads((source / existing["pins"]).read_text())
    coordinates = request.get("pins")
    names = {pin["name"] for pin in current_pins.get("pins", [])}
    if not isinstance(coordinates, dict) or set(coordinates) != names:
        raise ValueError("calibration must provide every existing pin name exactly once")
    revised_pins = []
    for pin in current_pins.get("pins", []):
        point = coordinates[pin["name"]]
        if not isinstance(point, dict) or not (0 <= point.get("x", -1) <= 1 and 0 <= point.get("y", -1) <= 1):
            raise ValueError(f"calibrated pin is outside normalized bounds: {pin['name']}")
        revised_pins.append({**pin, "x": round(float(point["x"]), 8), "y": round(float(point["y"]), 8)})
    major, minor, patch = (int(value) for value in existing["revision"].split("."))
    revision = request.get("revision", f"{major}.{minor}.{patch + 1}")
    if not REV_RE.fullmatch(revision):
        raise ValueError("calibration revision must be semantic x.y.z")
    target = root / existing["manufacturer_slug"] / existing["mpn_slug"] / revision
    if target.exists():
        raise ValueError(f"asset revision already exists: {existing['asset_id']}@{revision}")
    staging = Path(tempfile.mkdtemp(prefix=f".{revision}-", dir=target.parent))
    installed = False
    try:
        for file in source.iterdir():
            if file.is_file() and file.name != "component.json":
                shutil.copy2(file, staging / file.name)
        current_pins["coordinate_status"] = "HUMAN_CALIBRATED"
        current_pins["pins"] = revised_pins
        write_json(staging / existing["pins"], current_pins)
        sources = json.loads((staging / existing["sources"]).read_text())
        sources.setdefault("sources", []).append({
            "type": "manual-pin-calibration", "page_url": None, "resource_url": None,
            "retrieved_at": request.get("calibrated_at"), "redistribution": "local-only",
            "original_sha256": request["appearance_sha256"], "media_type": "image/webp",
        })
        write_json(staging / existing["sources"], sources)
        tracked = sorted(path for path in staging.iterdir() if path.is_file())
        component = {**public_component(existing), "revision": revision, "files": [file_record(path, staging) for path in tracked]}
        write_json(staging / "component.json", component)
        os.replace(staging, target)
        installed = True
        rebuild_catalog(root)
        return {"status": "calibrated", "from": reference, "ref": f"{existing['asset_id']}@{revision}", "path": repository_path(target, root)}
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        if installed:
            shutil.rmtree(target, ignore_errors=True)
            rebuild_catalog(root)
        raise


def read_json_argument(value: str) -> dict:
    path = Path(value)
    return json.loads(path.read_text()) if path.is_file() else json.loads(value)


EXACT_REF_RE = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*@\d+\.\d+\.\d+$")


def read_document_argument(value: str) -> dict:
    path = Path(value)
    if path.is_file():
        raw = path.read_text(encoding="utf-8")
        document = json.loads(raw) if path.suffix.lower() == ".json" else yaml.safe_load(raw)
    else:
        document = json.loads(value)
    if not isinstance(document, dict):
        raise ValueError("requirements document must be an object")
    return document


def _collect_exact_refs(value: object) -> set[str]:
    refs: set[str] = set()
    if isinstance(value, str) and EXACT_REF_RE.fullmatch(value):
        refs.add(value)
    elif isinstance(value, dict):
        for child in value.values():
            refs.update(_collect_exact_refs(child))
    elif isinstance(value, list):
        for child in value:
            refs.update(_collect_exact_refs(child))
    return refs


def compare_assets(references: list[str], domain: str) -> dict:
    if len(references) < 2:
        raise ValueError("asset compare requires at least two references")
    if domain == "mechanical":
        import mechanical_asset_tool

        assets = [mechanical_asset_tool.inspect_asset(reference) for reference in references]
    else:
        assets = [public_component(find_asset(reference)) for reference in references]
    return {"status": "compared", "domain": domain, "references": references, "assets": assets}


def asset_coverage(document: dict) -> dict:
    """Report what is already local and what requires Agent-led acquisition.

    This command never browses and never invents a substitute.  It is the gate
    between research and offline deterministic generation.
    """
    import mechanical_asset_tool
    import preset_tool

    electronic_refs = {f"{item['asset_id']}@{item['revision']}" for item in load_packages()}
    mechanical_refs = {f"{item['asset_id']}@{item['revision']}" for item in mechanical_asset_tool.load_packages()}
    requested = _collect_exact_refs(document)
    preset_reference = document.get("preset_ref") or document.get("preset")
    preset = preset_tool.show(preset_reference) if preset_reference else None
    if preset:
        requested.update(_collect_exact_refs(preset["policy_document"].get("structure", {})))
    present, missing = [], []
    for reference in sorted(requested):
        if reference.startswith("sindri."):
            continue
        domain = "mechanical" if reference in mechanical_refs else "electronics" if reference in electronic_refs else None
        (present if domain else missing).append({"ref": reference, **({"domain": domain} if domain else {})})
    preferences = []
    research_required = list(missing)
    if preset:
        controller = preset["policy_document"].get("electronics", {}).get("controller_preference", {})
        query = controller.get("local_asset_query")
        if query:
            keywords = [str(value).lower() for value in query.get("keywords", [])]
            category = query.get("category")
            matches = []
            for component in load_packages():
                haystack = json.dumps(public_component(component), ensure_ascii=False).lower()
                if (not category or component.get("category") == category) and all(word in haystack for word in keywords):
                    matches.append(f"{component['asset_id']}@{component['revision']}")
            electronics_required = bool(document.get("electronics") or document.get("electronics_requirements"))
            record = {"kind": "controller", "query": query, "matches": sorted(matches), "active": electronics_required}
            preferences.append(record)
            if electronics_required and not matches:
                research_required.append({"requirement": query, "reason": controller.get("missing_asset_policy", "acquisition-required")})
    return {
        "status": "complete" if not research_required else "research_required",
        "preset_ref": preset.get("ref") if preset else None,
        "present": present,
        "missing": missing,
        "preferences": preferences,
        "research_required": research_required,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage the repository-level Sindri component asset library.")
    sub = parser.add_subparsers(dest="command", required=True)
    search = sub.add_parser("search")
    search.add_argument("requirements")
    search.add_argument("--domain", choices=("electronics", "mechanical"), default="electronics")
    show = sub.add_parser("show")
    show.add_argument("reference")
    show.add_argument("--domain", choices=("electronics", "mechanical"), default="electronics")
    validate_parser = sub.add_parser("validate")
    validate_parser.add_argument("--domain", choices=("electronics", "mechanical"), default="electronics")
    acquire_parser = sub.add_parser("acquire")
    acquire_parser.add_argument("source_spec", type=Path)
    acquire_parser.add_argument("--domain", choices=("electronics", "mechanical"), default="electronics")
    refresh_parser = sub.add_parser("refresh")
    refresh_parser.add_argument("reference")
    refresh_parser.add_argument("source_spec", type=Path)
    refresh_parser.add_argument("--domain", choices=("electronics", "mechanical"), default="electronics")
    calibrate_parser = sub.add_parser("calibrate")
    calibrate_parser.add_argument("reference")
    calibrate_parser.add_argument("calibration", type=Path)
    calibrate_parser.add_argument("--domain", choices=("electronics",), default="electronics")
    compare_parser = sub.add_parser("compare")
    compare_parser.add_argument("references", nargs="+")
    compare_parser.add_argument("--domain", choices=("electronics", "mechanical"), default="electronics")
    coverage_parser = sub.add_parser("coverage")
    coverage_parser.add_argument("requirements")
    parse_page_parser = sub.add_parser("parse-page")
    parse_page_parser.add_argument("page_url")
    parse_page_parser.add_argument("--match")
    parse_page_parser.add_argument("--limit", type=int, default=40)
    preset_search = sub.add_parser("preset-search")
    preset_search.add_argument("requirements")
    preset_show = sub.add_parser("preset-show")
    preset_show.add_argument("reference")
    sub.add_parser("preset-validate")
    args = parser.parse_args()
    if args.command.startswith("preset-"):
        import preset_tool

        if args.command == "preset-search":
            result = preset_tool.search(read_json_argument(args.requirements))
        elif args.command == "preset-show":
            result = preset_tool.show(args.reference)
        else:
            result = preset_tool.validate()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "coverage":
        print(json.dumps(asset_coverage(read_document_argument(args.requirements)), ensure_ascii=False, indent=2))
        return 0
    if args.command == "parse-page":
        print(json.dumps(parse_product_page(args.page_url, args.match, args.limit), ensure_ascii=False, indent=2))
        return 0
    if args.command == "compare":
        print(json.dumps(compare_assets(args.references, args.domain), ensure_ascii=False, indent=2))
        return 0
    if args.domain == "mechanical":
        import mechanical_asset_tool

        if args.command == "search":
            result = mechanical_asset_tool.search_assets(read_json_argument(args.requirements))
        elif args.command == "show":
            result = mechanical_asset_tool.inspect_asset(args.reference)
        elif args.command == "validate":
            result = mechanical_asset_tool.validate_catalog()
        elif args.command == "acquire":
            result = mechanical_asset_tool.acquire(args.source_spec.resolve())
        else:
            result = mechanical_asset_tool.refresh(args.reference, args.source_spec.resolve())
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "search":
        result = search_assets(read_json_argument(args.requirements))
    elif args.command == "show":
        result = public_component(find_asset(args.reference))
    elif args.command == "validate":
        result = validate_catalog()
    elif args.command == "acquire":
        result = acquire(args.source_spec.resolve())
    elif args.command == "refresh":
        result = refresh(args.reference, args.source_spec.resolve())
    else:
        result = calibrate(args.reference, args.calibration.resolve())
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
