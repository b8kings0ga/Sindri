# Sindri Structure Planning

Deterministic planning for non-human-support equipment frames made from common
T-slot aluminum extrusion, standard brackets and fasteners. The module turns a
numeric request into three inspectable candidates, then exports the selected
candidate as a plan, BOM, cut list, assembly sequence, GLB preview and FEM input.

The built-in catalog is deliberately unverified. Its hollow-envelope section
approximations and indicative costs are for algorithm testing only. Replace all
unverified entries with supplier-backed data before release.

```bash
uv sync
uv run sindri-structure validate examples/equipment-stand.yaml
uv run sindri-structure optimize examples/equipment-stand.yaml \
  --catalog catalog/common-t-slot-demo.yaml --out artifacts/demo
uv run sindri-structure select artifacts/demo/optimization.json \
  <candidate-id> --out artifacts/selected
```

`optimize` returns 0 when a candidate package is produced, 2 for invalid input
or an internal failure, and 4 when no manufacturable candidate survives. A
successful process is not a structural release: unverified catalog data,
printed connector requirements, FEM and proof-load evidence remain explicit
gates.

For a new deterministic rectilinear product, the Agent authors every member,
panel, joint orientation, hardware quantity and assembly step:

```bash
uv run sindri-structure build ../../projects/<slug>/inputs/assembly.yaml \
  --out artifacts/frame-cabinet
```

`build` requires `kind: explicit-asset-assembly`; it never infers a cabinet
layout. It validates the exact product Preset and mechanical Asset revisions,
including source-backed MISUMI HBLFSN6 M6 joint hardware, and produces a
slotted-profile GLB, assembly STEP, Preset and Asset locks, coverage report,
dimensions, cut lists, nesting, sheet layout, procurement, assembly and FEM
input. The module exposes no public command that infers a furniture layout from
`frame.yaml`.

The requested envelope is the finished outside envelope. Structural members keep centerline `start`/`end` nodes for joints and FEM, plus separate `cut_start_mm`, `cut_end_mm`, `node_span_mm`, `cut_length_mm`, and `end_insets_mm` fields for fabrication. Rails between 3030 uprights therefore stop at the mating faces instead of overlapping the uprights. Panel solids carry explicit bounds and reference planes. `geometry_validation` blocks overflow and positive-volume primary-solid intersections, while `dimensions.json` provides overall dimensions, member cuts, panel cuts, and both bolt-axis extension lines for each bracket.
