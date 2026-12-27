# Sindri Space Reconstruction

This module validates immutable `.sindriscan` directory packages and derives a
parametric `space.sindri.yaml`. It never changes raw camera evidence. A scan may
support concept geometry immediately, but supplier-facing cut files remain
`UNVERIFIED_DO_NOT_ORDER` until every required site measurement is confirmed.

The deterministic local pipeline decodes Float16/zlib depth, removes low
confidence pixels, applies optional tape-reference scale, fuses a 5 mm Open3D
TSDF, removes statistical outliers, supplements missing ARKit anchors with
RANSAC planes, and selects a floor plus two nearly orthogonal walls without
silently straightening a poor scan.

```bash
uv sync
uv run sindri-space validate-capture path/to/capture.sindriscan
uv run sindri-space reconstruct path/to/capture.sindriscan --out artifacts/demo
```
