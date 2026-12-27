# Sindri 3D printing safety module

## Capability boundary

- This module consumes a hash-verified `engineering.cad` manifest and its
  independent part STL/STEP/3MF records.
- It may package, slice, inspect material/plate state and manage the physical
  print state machine. It must not define, edit, publish or roll back CAD.
- `print-prepare` resolves a registered `print.3mf` from
  `projects/<slug>/project.json` and rechecks the caller-supplied SHA-256.
- Bambu Studio expands declared quantities, arranges all parts, performs real
  slicing and exports the native project 3MF. A generic CAD 3MF is never
  presented as a slicer-validated print project.
- Generated packages remain `GENERATED_UNVERIFIED` and
  `UNVERIFIED_DO_NOT_PRINT` until the physical safety flow is completed.

## Physical printing

- Package generation never connects to or starts a printer.
- Only the print state machine may upload or start a job.
- Require the immutable artifact hash, live A1 mini and AMS checks, a
  ten-minute one-time nonce and explicit human confirmation that the plate is
  clear.
- Credentials remain outside the repository in macOS Keychain and the user's
  local Sindri configuration directory.
