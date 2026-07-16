# Sindri 3D printing module

## Geometry

- Edit only `cad/model.py` when changing geometry.
- Read `cad/CAD_RULES.md` before editing the model.
- Keep human-adjustable dimensions as named top-level constants.
- Call `show_object()` exactly once for one printable part unless the request
  explicitly requires multiple parts.
- Publish with `npm run cad:publish -- "short-label"`; never edit generated
  `cad/v*_*/` snapshots.

## Validation and physical printing

- A publish must produce valid geometry, plausible dimensions, STEP/STL/GLB/3MF,
  Z=0 placement and a layout inside the A1 mini 170 x 170 mm safe envelope.
- CAD generation never starts a physical print.
- Only the print state machine may upload or start a job.
- Require immutable artifact hash, live printer and AMS checks, a ten-minute
  one-time nonce and explicit human confirmation that the plate is clear.
- Credentials remain outside the repository in macOS Keychain and the user's
  local Sindri configuration directory.
