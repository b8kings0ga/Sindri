# Third-party notices

## text-to-cad CAD runtime

Sindri vendors the CAD production runtime from:

- Project: `b8kings0ga/text-to-cad`, forked from `earthtojake/text-to-cad`
- Commit: `c7f194c22f78bb52db80fe99ce580319db4a62f8`
- Components: `cadpy` 0.3.11, `cadjs` 0.3.11, CAD `step`, `inspect`
  and `snapshot` command sources, the step.parts client integration, and the
  directly launched CAD Viewer 0.3.11 review runtime
- License: MIT
- Copyright: Copyright (c) 2026 earthtojake

The complete MIT license is retained beside both vendored packages.

Sindri-specific adapters, manifests, safety guards and product Viewer
components are maintained in this repository. Sindri starts or reuses the
installed pinned CAD Viewer for deep review of hash-verified CAD evidence
bundles. `doctor cad-viewer --install` may copy that unmodified runtime into the
ignored repository-local `runtime/` cache; Sindri does not fork its source.
MoveIt2, Implicit CAD,
robot-description and generic G-code workflows are not part of the Sindri
product-generation pipeline.
