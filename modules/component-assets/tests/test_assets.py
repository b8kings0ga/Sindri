import json
import tempfile
from pathlib import Path

import pytest
from PIL import Image

import asset_tool
import mechanical_asset_tool
import preset_tool


def specification(path: Path, revision="1.0.0") -> Path:
    value = {
        "asset_id": "acme.driver-24v",
        "revision": revision,
        "manufacturer": "Acme",
        "manufacturer_slug": "acme",
        "mpn": "DRIVER-24V",
        "mpn_slug": "driver-24v",
        "category": "motor-driver",
        "package": "module",
        "lifecycle": "active",
        "status": "VERIFIED",
        "capabilities": {"voltage_v": 36, "current_a": 10, "interfaces": ["step-dir", "motor-4wire"]},
        "mechanical": {"envelope_mm": [80, 50, 20]},
        "render": {"color": "#162238", "accent": "#79aaff"},
        "pin_map": {"coordinate_status": "SOURCE_EXTRACTED", "electrical_status": "SOURCE_VERIFIED", "pins": [{"name": "STEP", "x": 0, "y": 0.4}, {"name": "A+", "x": 1, "y": 0.4}]},
        "procurement": [{"supplier": "Acme", "url": "https://example.com/driver"}],
    }
    path.write_text(json.dumps(value))
    return path


def test_acquire_search_validate_and_immutable_revision(monkeypatch):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "assets"
        spec = specification(Path(temporary) / "source.json")
        result = asset_tool.acquire(spec, root)
        assert result["ref"] == "acme.driver-24v@1.0.0"
        assert asset_tool.validate_catalog(root)["assets"] == 1
        catalog_before = (root / "catalog.json").read_bytes()
        asset_tool.rebuild_catalog(root)
        assert (root / "catalog.json").read_bytes() == catalog_before
        monkeypatch.setattr(asset_tool, "fetch_remote", lambda _url: (_ for _ in ()).throw(AssertionError("local search used network")))
        matched = asset_tool.search_assets({"category": "motor-driver", "interfaces": ["step-dir"], "minimum": {"voltage_v": 24}}, root)
        assert matched["selected"]["ref"] == result["ref"]
        rejected = asset_tool.search_assets({"minimum": {"current_a": 20}}, root)
        assert rejected["status"] == "acquisition_required"
        with pytest.raises(ValueError, match="already exists"):
            asset_tool.acquire(spec, root)


def test_pin_bounds_and_changed_hash_are_rejected():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "assets"
        spec = specification(Path(temporary) / "source.json")
        asset_tool.acquire(spec, root)
        directory = asset_tool.component_directories(root)[0]
        pins = json.loads((directory / "pins.json").read_text())
        pins["pins"][0]["x"] = 1.5
        (directory / "pins.json").write_text(json.dumps(pins))
        with pytest.raises(ValueError, match="pin coordinate|hash changed"):
            asset_tool.catalog_value(root)


def test_private_and_credentialed_urls_are_rejected():
    for url in ["http://example.com/image.png", "https://user:secret@example.com/a.png", "https://127.0.0.1/a.png"]:
        with pytest.raises(ValueError):
            asset_tool.safe_remote_url(url)


def test_preview_parser_prefers_declared_page_image():
    parser = asset_tool.PreviewImageParser()
    parser.feed('<html><head><meta content="https://cdn.example.com/part.png" property="og:image"></head></html>')
    assert parser.images == ["https://cdn.example.com/part.png"]


def test_parse_product_page_reuses_structured_gallery_and_probes_candidates(monkeypatch):
    page = '''
      <script type="application/ld+json">{"@type":"Product","image":["https://cdn.example.com/board-top.jpg"]}</script>
      <img data-zoom-image="https://cdn.example.com/board-angle.png" src="https://cdn.example.com/thumb.jpg">
      <meta property="og:image" content="https://cdn.example.com/banner.jpg">
    '''
    monkeypatch.setattr(asset_tool, "fetch_page_html", lambda _url: (page, "https://example.com/board"))
    image = asset_tool.placeholder({"mpn": "BOARD"})
    buffer = asset_tool.BytesIO()
    image.save(buffer, "PNG")
    monkeypatch.setattr(asset_tool, "fetch_remote", lambda url, _referer=None: (buffer.getvalue(), "image/png", url))
    parsed = asset_tool.parse_product_page("https://example.com/board", match="board", limit=10)
    assert parsed["status"] == "parsed"
    assert [item["url"] for item in parsed["candidates"]] == [
        "https://cdn.example.com/board-top.jpg",
        "https://cdn.example.com/board-angle.png",
    ]
    assert parsed["candidates"][0]["origins"] == ["product-jsonld", "page-raster-url"]
    assert parsed["candidates"][0]["sha256"] == asset_tool.digest_bytes(buffer.getvalue())
    assert parsed["candidates"][0]["width"] == image.width


def test_page_parser_normalizes_cdn_paths_and_prefers_large_variants():
    page = '''
      <script type="application/ld+json">{"@type":"Product","image":["https://cdn.example.com//970x728/part.jpg"]}</script>
      <img srcset="https://cdn.example.com/145x109/part.jpg 145w, https://cdn.example.com/640x480/part.jpg 640w">
    '''
    candidates = asset_tool.page_image_candidates("https://example.com/product", page)
    assert [item["url"] for item in candidates] == [
        "https://cdn.example.com/970x728/part.jpg",
        "https://cdn.example.com/640x480/part.jpg",
        "https://cdn.example.com/145x109/part.jpg",
    ]


def test_package_top_view_is_orthographic_and_recorded():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "assets"
        spec = specification(Path(temporary) / "source.json")
        value = json.loads(spec.read_text())
        value["package"] = "TSSOP-20"
        value["mechanical"] = {"envelope_mm": [6.5, 6.4, 1.2]}
        value["render"] = {"mode": "package-top-view", "view": "orthographic-top", "body_mm": [6.5, 4.4], "pin_count": 20, "package_family": "TSSOP"}
        value["source"] = {
            "page_url": "https://example.com/part",
            "type": "manufacturer-package-data-derived",
            "selection": {
                "subject_match": "exact",
                "image_role": "package",
                "view": "orthographic-top",
                "review": "official-datasheet-cross-check",
            },
        }
        spec.write_text(json.dumps(value))
        result = asset_tool.acquire(spec, root)
        component = asset_tool.find_asset(result["ref"], root)
        assert component["appearance_view"] == "orthographic-top"
        sources = json.loads((component["directory"] / "sources.json").read_text())
        assert sources["derived"]["processing"] == "manufacturer-package-data,orthographic-top-render"
        assert sources["sources"][0]["selection"]["subject_match"] == "exact"
        with Image.open(component["directory"] / component["appearance"]) as image:
            assert image.width == 900 and image.height == 700


def test_failed_acquisition_leaves_no_partial_revision(monkeypatch):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "assets"
        spec = specification(Path(temporary) / "source.json")
        value = json.loads(spec.read_text())
        value["source"] = {"url": "https://example.com/component.png"}
        spec.write_text(json.dumps(value))
        monkeypatch.setattr(asset_tool, "fetch_remote", lambda _url, _referer=None: (_ for _ in ()).throw(ValueError("wrong MIME")))
        with pytest.raises(ValueError, match="wrong MIME"):
            asset_tool.acquire(spec, root)
        assert asset_tool.component_directories(root) == []
        assert not (root / "catalog.json").exists()


def test_manual_calibration_creates_revision_without_verifying_electrical_pins():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "assets"
        spec = specification(Path(temporary) / "source.json")
        acquired = asset_tool.acquire(spec, root)
        component = asset_tool.find_asset(acquired["ref"], root)
        pins = json.loads((component["directory"] / "pins.json").read_text())
        request = {
            "appearance_sha256": asset_tool.digest_file(component["directory"] / "appearance.webp"),
            "pins": {pin["name"]: {"x": min(1, pin["x"] + 0.05), "y": pin["y"]} for pin in pins["pins"]},
        }
        request_file = Path(temporary) / "calibration.json"
        request_file.write_text(json.dumps(request))
        result = asset_tool.calibrate(acquired["ref"], request_file, root)
        revised = asset_tool.find_asset(result["ref"], root)
        revised_pins = json.loads((revised["directory"] / "pins.json").read_text())
        self_original = asset_tool.find_asset(acquired["ref"], root)
        original_pins = json.loads((self_original["directory"] / "pins.json").read_text())
        assert result["ref"] == "acme.driver-24v@1.0.1"
        assert revised_pins["coordinate_status"] == "HUMAN_CALIBRATED"
        assert revised_pins["electrical_status"] == "SOURCE_VERIFIED"
        assert original_pins["coordinate_status"] == "SOURCE_EXTRACTED"
        request["appearance_sha256"] = "0" * 64
        request_file.write_text(json.dumps(request))
        with pytest.raises(ValueError, match="appearance SHA-256"):
            asset_tool.calibrate(acquired["ref"], request_file, root)


def test_refresh_preserves_engineering_metadata_symbol_and_pins(monkeypatch):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "assets"
        spec = specification(Path(temporary) / "source.json")
        acquired = asset_tool.acquire(spec, root)
        original = asset_tool.find_asset(acquired["ref"], root)
        refresh_file = Path(temporary) / "refresh.json"
        refresh_file.write_text(json.dumps({
            "source": {
                "url": "https://example.com/component.png",
                "page_url": "https://example.com/component",
                "type": "manufacturer-product-image",
                "selection": {
                    "subject_match": "exact",
                    "subject_level": "development-board",
                    "image_role": "product",
                    "view": "orthographic-top",
                    "review": "pixel-inspected",
                },
                "additional_views": [{
                    "name": "isometric",
                    "url": "https://example.com/component-isometric.png",
                    "type": "manufacturer-product-image",
                    "selection": {
                        "subject_match": "exact",
                        "subject_level": "development-board",
                        "image_role": "product",
                        "view": "isometric-front",
                        "review": "pixel-inspected",
                    },
                }],
            }
        }))
        image = asset_tool.placeholder({"mpn": "DRIVER-24V"})
        buffer = asset_tool.BytesIO()
        image.save(buffer, "PNG")
        monkeypatch.setattr(asset_tool, "fetch_remote", lambda _url, _referer=None: (buffer.getvalue(), "image/png", "https://cdn.example.com/component.png"))
        refreshed = asset_tool.refresh(acquired["ref"], refresh_file, root)
        revised = asset_tool.find_asset(refreshed["ref"], root)
        assert refreshed["ref"] == "acme.driver-24v@1.0.1"
        for key in ("lifecycle", "status", "description", "capabilities", "mechanical", "procurement"):
            assert revised[key] == original[key]
        assert (revised["directory"] / revised["symbol"]).read_bytes() == (original["directory"] / original["symbol"]).read_bytes()
        assert json.loads((revised["directory"] / revised["pins"]).read_text()) == json.loads((original["directory"] / original["pins"]).read_text())
        revised_sources = json.loads((revised["directory"] / revised["sources"]).read_text())
        assert revised_sources["sources"][0]["page_url"] == "https://example.com/component"
        assert revised_sources["sources"][0]["selection"]["subject_level"] == "development-board"
        assert revised["appearance_view"] == "orthographic-top"
        assert revised["appearances"] == [
            {"name": "primary", "path": "appearance.webp", "view": "orthographic-top", "image_role": "product"},
            {"name": "isometric", "path": "appearance-isometric.webp", "view": "isometric-front", "image_role": "product"},
        ]
        assert (revised["directory"] / "appearance-isometric.webp").is_file()
        assert revised_sources["sources"][1]["view_name"] == "isometric"
        assert revised_sources["derived_views"]["isometric"]["appearance_sha256"] == asset_tool.digest_file(revised["directory"] / "appearance-isometric.webp")


def test_mechanical_asset_search_validation_and_immutable_revision(tmp_path: Path) -> None:
    root = tmp_path / "mechanical"
    files = {
        "geometry": ("geometry.yaml", "kind: extrusion-profile\nparameters: {width_mm: 30}\n"),
        "engineering": ("engineering.yaml", "verified: false\n"),
        "compatibility": ("compatibility.yaml", "requires: []\nprofile_series: '3030'\nslot_width_mm: 8\n"),
        "preview": ("preview.glb", "glb"),
        "model_file": ("model.step", "STEP"),
        "sources": ("sources.yaml", "sources: []\n"),
    }
    for _, (name, content) in files.items():
        (tmp_path / name).write_text(content)
    spec = {
        "asset_id": "test.euro3030", "revision": "1.0.0", "manufacturer": "Test", "manufacturer_slug": "test",
        "model": "Euro3030", "model_slug": "euro3030", "category": "extrusion-profile", "description": "test profile",
        "search": {"series": "3030", "slot_width_mm": 8}, "files": {key: value[0] for key, value in files.items()},
    }
    source = tmp_path / "source.json"
    source.write_text(json.dumps(spec))
    result = mechanical_asset_tool.acquire(source, root)
    assert result["ref"] == "test.euro3030@1.0.0"
    assert mechanical_asset_tool.validate_catalog(root)["assets"] == 1
    assert mechanical_asset_tool.search_assets({"category": "extrusion-profile", "series": "3030", "slot_width_mm": 8}, root)["selected"]["ref"] == result["ref"]
    with pytest.raises(ValueError, match="already exists"):
        mechanical_asset_tool.acquire(source, root)
    source.write_text(json.dumps({**spec, "revision": "1.0.1"}))
    revised = mechanical_asset_tool.acquire(source, root)
    assert mechanical_asset_tool.search_assets({"category": "extrusion-profile", "series": "3030", "slot_width_mm": 8}, root)["selected"]["ref"] == revised["ref"]
    unsafe = {**spec, "revision": "1.0.2", "manufacturer_slug": "../escape"}
    source.write_text(json.dumps(unsafe))
    with pytest.raises(ValueError, match="slugs|escapes"):
        mechanical_asset_tool.acquire(source, root)
    package = mechanical_asset_tool.find_asset(result["ref"], root)
    (package["directory"] / "geometry.yaml").write_text("changed")
    with pytest.raises(ValueError, match="hash changed"):
        mechanical_asset_tool.validate_catalog(root)


def test_preset_search_show_validate_and_asset_coverage() -> None:
    assert preset_tool.validate()["presets"] >= 1
    reference = "sindri.furniture.euro30-birch-cost-first@1.0.0"
    preset = preset_tool.show(reference)
    assert preset["policy_document"]["structure"]["hard_constraints"]["require_explicit_members"] is True
    assert preset_tool.search({"frame_series": "3030", "objective": "cost"})["selected"]["ref"] == reference
    mechanical_only = asset_tool.asset_coverage({"preset_ref": reference})
    assert mechanical_only["status"] == "complete"
    assert mechanical_only["preferences"][0]["active"] is False
    with_electronics = asset_tool.asset_coverage({"preset_ref": reference, "electronics": {"controller": "required"}})
    assert with_electronics["status"] in {"complete", "research_required"}
    if not with_electronics["preferences"][0]["matches"]:
        assert with_electronics["status"] == "research_required"


def test_mechanical_compare_includes_engineering_compatibility_and_sources() -> None:
    result = asset_tool.compare_assets(
        ["misumi.hblfsn6@1.0.0", "sindri-reference.euro30-corner-bracket@1.0.0"],
        "mechanical",
    )
    assert result["status"] == "compared"
    assert all({"geometry_document", "engineering_document", "compatibility_document", "sources_document"} <= set(item) for item in result["assets"])
