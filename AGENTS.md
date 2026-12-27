# Sindri prompt-to-product workspace

Sindri turns a product prompt into validated manufacturing outputs. Capabilities
live under `modules/` and must expose explicit inputs, artifacts, validation and
safety gates through a `sindri.module.json` manifest.

## Tool and Viewer boundary

- Use `.agents/skills/sindri` as the single entry point for Sindri tool, Viewer,
  artifact-integrity and manufacturing-safety rules.
- Sindri is not a project manager. The active Agent owns planning, questions,
  decisions and cross-tool coordination.
- Treat `projects/<slug>/project.json` as Viewer input and an evidence index,
  not as a Sindri-owned workflow state machine.
- Treat `modules/*` as independent tools. Run safe commands through
  `npm run sindri -- tool run ...`; never import another module's private state.
- Search `assets/electronics/catalog.json` before selecting an electronic part.
  Only acquire a missing compatible part through `engineering.component-assets`,
  store it centrally first, and lock an exact `assetId@revision` before generation.
- Electronics generation is offline: it may use only project-locked central Asset
  revisions and must label unresolved lines `MISSING_ASSET` rather than inventing
  a manufacturer or MPN.
- Search `assets/mechanical/catalog.json` before overriding the default frame system.
  Structure generation must use exact immutable mechanical Asset revisions, validate
  their hashes offline, and never fall back to anonymous box geometry.
- Open a product workspace with `npm run sindri -- open [project-slug]`.
- `open` must start or reuse the pinned text-to-cad CAD Viewer and expose an
  exact review URL only after the registered STEP, topology, manifest,
  inspection and snapshot pass the root Viewer hash checks as one bundle. Keep
  the root Viewer as the product dossier; use the upstream CAD
  Viewer directly for deep CAD review instead of reimplementing its workbench.

## Site capture

- `apps/sindri-scan` captures immutable ARKit evidence; it does not use RoomPlan
  and does not collect product requirements.
- Raw `.sindriscan` packages and `confirmations.json` stay out of Git. Validate
  paths, sizes and SHA-256 before moving an upload into a project capture path.
- `engineering.space-reconstruction` may derive Site YAML/GLB/coverage evidence,
  but it must never rewrite the raw package. Site is product context, not a
  fourth manufacturing system.
- Structure concepts may consume an unconfirmed Site, but procurement and cut
  release must remain `UNVERIFIED_DO_NOT_ORDER` until every critical site field
  is human-confirmed.

## CAD and 3D printing

- `modules/cad` (`engineering.cad`) owns restricted `gen_step()` /
  `gen_step(params)` execution, assembly and independent-part STEP/STL/3MF,
  GLB/topology export, inspection, snapshots and immutable CAD publishing.
- Edit `modules/cad/models/model.py` for the default interactive CAD source and
  publish with `npm run cad:publish -- modules/cad/models/model.py --label "short-label"`.
- Project CAD sources live at `projects/<slug>/model.py`; the compiler freezes
  parameters and source SHA-256 in `cad-input.json`. Legacy geometry entrypoints
  are rejected with a migration error.
- `modules/3d-printing` owns print-package verification, Bambu-native project
  3MF generation from verified part STLs, real slicing, material/plate checks
  and the physical state machine. It does not generate CAD.
- CAD generation and print-package generation may create STEP, STL, GLB and 3MF
  artifacts, but neither may start a physical print.
- The root printing view may keep a lightweight product preview, but its deep
  CAD entrypoint must open the pinned text-to-cad Viewer against the registered
  STEP and adjacent topology sidecars. Do not iframe or fork the upstream
  workbench inside a module page.
- Physical printing is allowed only through the module print state machine with
  a matching artifact SHA-256, live printer/AMS preflight, one-time nonce and an
  explicit human confirmation that the build plate is clear.
- Never commit printer addresses, serial numbers, access codes, runtime jobs,
  camera frames or generated CAD version directories.

## Future modules

Keep BOM generation, electronics development and other manufacturing domains as
separate sibling modules. Integrate them through manifests and artifacts rather
than importing private runtime state across module boundaries.
