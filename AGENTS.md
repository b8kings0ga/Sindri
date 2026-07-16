# Sindri prompt-to-product workspace

Sindri turns a product prompt into validated manufacturing outputs. Capabilities
live under `modules/` and must expose explicit inputs, artifacts, validation and
safety gates through a `sindri.module.json` manifest.

## 3D printing module

- The current implementation is `modules/3d-printing`.
- Edit only `modules/3d-printing/cad/model.py` when changing geometry.
- Read `modules/3d-printing/cad/CAD_RULES.md` before editing geometry.
- Publish immutable versions with `npm run 3d:publish -- "short-label"`.
- CAD generation may create STEP, STL, GLB and 3MF artifacts, but it must never
  start a physical print.
- Physical printing is allowed only through the module print state machine with
  a matching artifact SHA-256, live printer/AMS preflight, one-time nonce and an
  explicit human confirmation that the build plate is clear.
- Never commit printer addresses, serial numbers, access codes, runtime jobs,
  camera frames or generated CAD version directories.

## Future modules

Keep BOM generation, electronics development and other manufacturing domains as
separate sibling modules. Integrate them through manifests and artifacts rather
than importing private runtime state across module boundaries.
