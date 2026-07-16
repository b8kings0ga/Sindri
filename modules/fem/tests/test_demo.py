from __future__ import annotations

from pathlib import Path

from sindri_fem.analysis import analyze_model
from sindri_fem.models import load_model
from sindri_fem.reporting import write_html_report, write_json_report


DEMO = Path(__file__).parents[1] / "examples" / "3030-workbench.yaml"


def _case(report: dict, case_id: str) -> dict:
    return next(item for item in report["load_cases"] if item["id"] == case_id)


def test_demo_finds_expected_hotspots_and_never_passes() -> None:
    model = load_model(DEMO)
    report = analyze_model(model)
    assert report["status"] in {"FAIL", "UNVERIFIED"}
    assert report["unknown_parameters"]
    assert _case(report, "front_edge_100kg")["max_deflection"]["magnitude_mm"] > _case(report, "distributed_100kg")["max_deflection"]["magnitude_mm"]
    lateral_rows = [row for row in report["member_hotspots"] if row["case"].startswith("lateral_")]
    assert max(lateral_rows, key=lambda row: row["utilization"])["member"].startswith("LEG_")
    assert report["summary"]["critical_member"]["case"] == "front_edge_100kg"


def test_center_crossbeam_reduces_front_edge_deflection() -> None:
    model = load_model(DEMO)
    model.load_cases = [case for case in model.load_cases if case.id == "front_edge_100kg"]
    full = analyze_model(model)

    reduced = model.model_copy(deep=True)
    reduced.members = [member for member in reduced.members if not member.id.startswith("CENTER_")]
    reduced.nodes = [node for node in reduced.nodes if node.id != "TMC"]
    without_center = analyze_model(reduced)
    assert without_center["summary"]["max_deflection"]["magnitude_mm"] > full["summary"]["max_deflection"]["magnitude_mm"]


def test_html_and_json_share_critical_result(tmp_path: Path) -> None:
    model = load_model(DEMO)
    model.load_cases = [case for case in model.load_cases if case.id == "front_edge_100kg"]
    report = analyze_model(model)
    json_path = tmp_path / "report.json"
    html_path = tmp_path / "report.html"
    write_json_report(report, json_path)
    write_html_report(model, report, html_path)
    document = html_path.read_text(encoding="utf-8")
    assert report["summary"]["critical_member"]["member"] in document
    assert report["summary"]["max_deflection"]["case"] in document
    assert '"status": "FAIL"' in json_path.read_text(encoding="utf-8")
    assert "sindri-fem-plot" in document
