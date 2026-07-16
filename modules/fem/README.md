# Sindri FEM

Independent structural validation module for modular furniture frames. It reads
an explicit frame/load model, runs a 3D elastic analysis, checks members and
connection demand envelopes, and emits machine-readable plus interactive
reports.

This is an engineering screening and release-gating tool, not a certification.
The included 3030 data is deliberately marked demo-only. A model cannot become
production-ready until supplier/coupon data replaces every unverified input and
the first assembly passes its staged physical proof load.

## Run the demo

```bash
cd modules/fem
uv sync
uv run sindri-fem validate examples/3030-workbench.yaml
uv run sindri-fem analyze examples/3030-workbench.yaml --out artifacts/demo
open artifacts/demo/report.html
```

`analyze` always writes artifacts before returning a gate-oriented exit code:

| Code | Status | Meaning |
| ---: | --- | --- |
| 0 | `PASS` | All numerical gates passed and no release inputs are unknown. |
| 2 | `INVALID` | Schema, reference or solver failure. |
| 3 | `UNVERIFIED` | Numerically acceptable, but release data is missing. |
| 4 | `FAIL` | At least one structural, connection, stability or serviceability gate failed. |

## Input boundary

The YAML/JSON model uses `mm`, `N`, and `MPa`. Other Sindri modules contribute
loads through named nodes and `source_system`; FEM does not import their private
runtime state or CAD implementation.

Required production data includes supplier-backed material properties, exact
section properties, and measured or supplier-backed six-DOF connection capacity
and stiffness. v0.1 uses connection stiffness for local translation/rotation
checks while the global PyNite frame remains rigid-jointed. The report therefore
keeps this coupling gap as a release blocker.

## Safety boundary

- The demo is a stationary 100 kg equipment workbench only.
- Sitting, standing, climbing, lifting and suspended loads are prohibited.
- Printed connector solid stress, anisotropy, creep and fatigue are not modeled.
- Every first assembly requires the generated staged proof-load procedure with
  nobody inside the hazard zone.
