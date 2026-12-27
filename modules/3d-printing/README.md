# Sindri 3D Printing

This module starts after CAD generation. It verifies the registered CAD
manifest and 3MF, checks part IDs, quantities, hashes and the printer envelope,
then creates a non-released print package.

```text
engineering.cad manifest + independent part STLs
  -> package integrity and A1 mini envelope checks
  -> Bambu Studio quantity expansion, multi-plate arrangement and real slicing
  -> native project 3MF + per-plate instances/time/material summary
  -> immutable per-part files and SHA-256
  -> print preparation creates immutable gcode.3mf + SHA-256
  -> live printer/AMS preflight
  -> one-time nonce + human plate-clear approval
  -> upload / print / monitor
```

Safe package generation:

```bash
npm run sindri -- tool run manufacturing.3d-printing package -- \
  ../../projects/<slug>/.sindri/inputs/printing.json \
  --cad-manifest ../cad/artifacts/<slug>/<revision>/cad-manifest.json \
  --out artifacts/<slug>/<revision>
```

Package generation, tests and acceptance never start a physical print. The
physical flow remains separate and requires a project slug plus the exact
registered 3MF SHA-256 before preparation.

`validation.json` keeps the 3MF build count as the project instance truth and
separately records each plate's instance names, grouped part quantities, time
and filament estimate. A build instance that is absent from every plate, or a
plate assignment that is absent from the slice result, fails validation and is
listed explicitly; it is never hidden as a slicer reporting discrepancy.
