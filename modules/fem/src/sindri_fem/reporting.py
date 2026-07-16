from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

import plotly.graph_objects as go

from .models import StructuralModel


def write_json_report(report: dict[str, Any], path: Path) -> None:
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def _utilization_color(value: float) -> str:
    if value >= 1:
        return "#ef4444"
    if value >= 0.7:
        return "#f59e0b"
    return "#22c55e"


def _build_figure(model: StructuralModel, report: dict[str, Any]) -> go.Figure:
    nodes = {node.id: node for node in model.nodes}
    member_results: dict[str, dict[str, Any]] = {}
    for row in report["member_hotspots"]:
        current = member_results.get(row["member"])
        if current is None or row["utilization"] > current["utilization"]:
            member_results[row["member"]] = row

    critical_case = report["summary"]["max_deflection"]["case"]
    case_result = next(item for item in report["load_cases"] if item["id"] == critical_case)
    displacements = {item["node"]: item for item in case_result["node_displacements"]}
    dimensions = [
        max(node.x_mm for node in model.nodes) - min(node.x_mm for node in model.nodes),
        max(node.y_mm for node in model.nodes) - min(node.y_mm for node in model.nodes),
        max(node.z_mm for node in model.nodes) - min(node.z_mm for node in model.nodes),
    ]
    max_disp = max(item["magnitude_mm"] for item in case_result["node_displacements"])
    deformation_scale = min(100.0, max(1.0, max(dimensions) * 0.08 / max(max_disp, 1e-9)))

    figure = go.Figure()
    for member in model.members:
        a, b = nodes[member.node_i], nodes[member.node_j]
        result = member_results[member.id]
        figure.add_trace(
            go.Scatter3d(
                x=[a.x_mm, b.x_mm],
                y=[a.z_mm, b.z_mm],
                z=[a.y_mm, b.y_mm],
                mode="lines",
                line={"color": _utilization_color(result["utilization"]), "width": 8},
                name=member.id,
                legendgroup="members",
                showlegend=False,
                hovertemplate=(
                    f"<b>{html.escape(member.id)}</b><br>"
                    f"utilization={result['utilization']:.3f}<br>"
                    f"case={html.escape(result['case'])}<br>"
                    f"mode={html.escape(result['controlling_mode'])}<extra></extra>"
                ),
            )
        )
        da, db = displacements[member.node_i], displacements[member.node_j]
        figure.add_trace(
            go.Scatter3d(
                x=[a.x_mm + da["dx_mm"] * deformation_scale, b.x_mm + db["dx_mm"] * deformation_scale],
                y=[a.z_mm + da["dz_mm"] * deformation_scale, b.z_mm + db["dz_mm"] * deformation_scale],
                z=[a.y_mm + da["dy_mm"] * deformation_scale, b.y_mm + db["dy_mm"] * deformation_scale],
                mode="lines",
                line={"color": "#60a5fa", "width": 3, "dash": "dash"},
                name="Deformed shape",
                legendgroup="deformed",
                showlegend=member is model.members[0],
                hoverinfo="skip",
            )
        )

    support_nodes = [node for node in model.nodes if node.support]
    figure.add_trace(
        go.Scatter3d(
            x=[node.x_mm for node in support_nodes],
            y=[node.z_mm for node in support_nodes],
            z=[node.y_mm for node in support_nodes],
            mode="markers",
            marker={"color": "#a78bfa", "size": 7, "symbol": "diamond"},
            name="Supports",
            text=[node.id for node in support_nodes],
            hovertemplate="support=%{text}<extra></extra>",
        )
    )

    joint_by_node: dict[str, dict[str, Any]] = {}
    for row in report["joint_hotspots"]:
        current = joint_by_node.get(row["node"])
        if current is None or row["utilization"] > current["utilization"]:
            joint_by_node[row["node"]] = row
    figure.add_trace(
        go.Scatter3d(
            x=[nodes[node].x_mm for node in joint_by_node],
            y=[nodes[node].z_mm for node in joint_by_node],
            z=[nodes[node].y_mm for node in joint_by_node],
            mode="markers",
            marker={
                "size": 6,
                "color": [_utilization_color(row["utilization"]) for row in joint_by_node.values()],
                "line": {"color": "#111827", "width": 1},
            },
            name="Connections",
            text=[
                f"{node}<br>utilization={row['utilization']:.3f}<br>{row['controlling_mode']}"
                for node, row in joint_by_node.items()
            ],
            hovertemplate="%{text}<extra></extra>",
        )
    )
    figure.update_layout(
        template="plotly_dark",
        paper_bgcolor="#09090b",
        plot_bgcolor="#09090b",
        title=f"Critical case: {critical_case} · deformation ×{deformation_scale:.1f}",
        margin={"l": 0, "r": 0, "t": 52, "b": 0},
        scene={
            "xaxis_title": "X / width (mm)",
            "yaxis_title": "Z / depth (mm)",
            "zaxis_title": "Y / height (mm)",
            "aspectmode": "data",
        },
        legend={"orientation": "h", "y": 0.02, "x": 0.02},
    )
    return figure


def write_html_report(model: StructuralModel, report: dict[str, Any], path: Path) -> None:
    figure_html = _build_figure(model, report).to_html(
        full_html=False,
        include_plotlyjs=True,
        div_id="sindri-fem-plot",
        config={"displaylogo": False, "responsive": True},
    )
    summary = report["summary"]
    critical_member = summary["critical_member"]
    critical_joint = summary["critical_joint"]
    failures = ", ".join(summary["failures"]) or "none"
    unknown_rows = "".join(f"<li>{html.escape(item)}</li>" for item in report["unknown_parameters"])
    recommendation_rows = "".join(f"<li>{html.escape(item)}</li>" for item in report["recommendations"])
    case_rows = "".join(
        "<tr>"
        f"<td>{html.escape(case['id'])}</td>"
        f"<td>{case['max_deflection']['magnitude_mm']:.3f}</td>"
        f"<td>{case['max_joint_rotation_deg']:.3f}</td>"
        f"<td>{html.escape(', '.join(case['failures']) or 'none')}</td>"
        "</tr>"
        for case in report["load_cases"]
    )
    document = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Sindri FEM · {html.escape(model.metadata.name)}</title>
  <style>
    :root {{ color-scheme: dark; font-family: Inter, ui-sans-serif, system-ui, sans-serif; }}
    body {{ margin: 0; background: #09090b; color: #e4e4e7; }}
    main {{ max-width: 1440px; margin: auto; padding: 24px; }}
    h1 {{ margin-bottom: 6px; }} .muted {{ color: #a1a1aa; }}
    .status {{ display:inline-block; padding:6px 10px; border-radius:999px; font-weight:700; background:#7f1d1d; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:12px; margin:20px 0; }}
    .card {{ background:#18181b; border:1px solid #27272a; border-radius:12px; padding:16px; }}
    .value {{ font-size:1.5rem; font-weight:700; margin-top:6px; }}
    #sindri-fem-plot {{ height: min(70vh, 780px); }}
    table {{ width:100%; border-collapse:collapse; }} th,td {{ padding:9px; text-align:left; border-bottom:1px solid #27272a; }}
    code {{ color:#93c5fd; }}
  </style>
</head>
<body><main>
  <h1>{html.escape(model.metadata.name)}</h1>
  <p class="muted">Sindri structural validation · units mm / N / MPa</p>
  <span class="status">{report['status']}</span>
  <div class="grid">
    <div class="card">Maximum deflection<div class="value">{summary['max_deflection']['magnitude_mm']:.3f} mm</div><span class="muted">{html.escape(summary['max_deflection']['case'])} @ {html.escape(summary['max_deflection']['location'])}</span></div>
    <div class="card">Minimum safety factor<div class="value">{summary['minimum_safety_factor']:.3f}</div></div>
    <div class="card">Critical member<div class="value">{html.escape(critical_member['member'])}</div><span class="muted">{critical_member['utilization']:.3f} utilization</span></div>
    <div class="card">Critical joint<div class="value">{html.escape(critical_joint['node'])}</div><span class="muted">{critical_joint['utilization']:.3f} utilization</span></div>
  </div>
  <div class="card">{figure_html}</div>
  <div class="grid">
    <section class="card"><h2>Failures</h2><p>{html.escape(failures)}</p><h2>Recommendations</h2><ul>{recommendation_rows}</ul></section>
    <section class="card"><h2>Release blockers</h2><ul>{unknown_rows}</ul></section>
  </div>
  <section class="card"><h2>Load cases</h2><table><thead><tr><th>Case</th><th>Deflection mm</th><th>Joint rotation °</th><th>Failures</th></tr></thead><tbody>{case_rows}</tbody></table></section>
  <p class="muted">This report does not authorize human-support use. A staged physical proof load is required before deployment.</p>
</main></body></html>"""
    path.write_text(document, encoding="utf-8")
