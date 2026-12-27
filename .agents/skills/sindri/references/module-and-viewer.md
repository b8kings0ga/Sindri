# Module and unified Viewer gates

## Module contract

Treat `schemas/module.schema.json` and each current `sindri.module.json` as authority.

- Keep module working directories inside the module and use argv arrays without a shell.
- Share only explicit inputs and files across modules. Never import private runtime files or in-memory state.
- A module may generate outputs, but it does not own product planning or cross-module lifecycle.
- The generic Sindri CLI rejects `physical` commands. Physical actions remain inside the owning module's human approval flow.

## Unified Viewer document

`projects/<slug>/project.json` is a presentation and evidence index. It may be authored by Codex, another Agent, or an external system. Sindri reads it; Sindri does not manage its task transitions.

When editing the document directly:

- preserve the original prompt and current requirements;
- keep decisions, unknowns, components, outputs, and validation state understandable to a human;
- use repository-relative paths for artifacts;
- store byte size and SHA-256 for files the Viewer loads;
- update every dependent view when a shared interface changes;
- retain stale history only when clearly labelled, and never select stale artifacts as the current view.

The root Viewer validates registered file size and SHA-256 before loading structure GLB/JSON, the electronics bundle, printed-kit manifests, downloads, or FEM JSON. Every electronics Viewer config, diagram and board asset is separately checked against `electronics-kit.json`; printed-kit child PNG/STEP/STL files are separately checked against `kit.json`. A missing or changed file must appear as an explicit error.

For DSL products, `project.productGraph` is the PWA-facing relationship and update summary compiled from `product.sindri.yaml`. It contains the three system fingerprints, shared interfaces, pairwise links, exact Asset lock, and current update propagation. It is evidence metadata, not a task state machine. The disposable compiler IR and generated recipe live under the ignored project `.sindri/` directory.

The electronics, FEM, structure, printing and assembly views are native components of the same root Viewer. Modules generate data and artifacts only; do not embed module pages, iframe reports, simulators or module-private runtime state.

The root printing view may provide a lightweight product preview, but full CAD
review is delegated directly to the pinned text-to-cad CAD Viewer. `sindri open`
starts or reuses that runtime, and the root Viewer emits a review URL only after
the registered STEP, adjacent topology GLB, CAD manifest, inspection and
snapshot have passed repository-path, byte-size, SHA-256, generator-version and
topology-schema checks as one evidence bundle.
Review URLs must address artifacts relative to the CAD Viewer's declared
repository root. Do not expose absolute workstation paths, and refuse a review
URL when the registered STEP resolves outside that root.
This is a linked native tool, not an iframe or module-private page.

## Electronics Asset repository

- `assets/electronics/` is the single reusable component library. Each manufacturer/MPN/revision package is immutable and includes metadata, a local appearance, a symbol, normalized pins and source provenance.
- Search by hard requirements before acquisition. Lock exact `assetId@revision` references in product inputs; never copy or edit shared pins inside a project.
- Create a new revision for refreshed sources or manually calibrated visual coordinates. Preserve the old revision and keep electrical verification independent from coordinate alignment.
- Generated electronics packages copy only locked local Assets and hash every copied file. The Viewer serves those copies through a registered bundle route; it must never hot-link remote images or read a module-private asset directory.
- Exact products expose manufacturer, MPN, source and purchase entry without volatile price or stock. Unknown BOM lines remain `MISSING_ASSET` or `SPECIFICATION_ONLY`.

## Mechanical Asset repository

- `assets/mechanical/` is the reusable, immutable profile, panel and hardware library. Use exact `assetId@revision` references and validate every package hash before structure generation.
- New rectilinear frame projects default to `sindri-reference.euro30-frame-system@1.1.0`; its combination manifest locks the compatible 3030 profile, source-backed MISUMI HBLFSN6 M6 joint hardware, feet, anchors and splice hardware.
- Structure artifacts must record the resulting `mechanical-asset-lock.json`. Missing, changed or incompatible Assets stop generation; anonymous box fallback geometry is prohibited.
- Supplier-neutral geometry remains `GENERATED_UNVERIFIED`. A supplier-specific drawing or engineering property requires a new immutable revision with source evidence.

Keep product semantics in `projects/<slug>/inputs/`. Prefer one shared interface-variable document when structure geometry, FEM coordinates, electronic mechanical envelopes and printed-part dimensions must change together. Module optimizers may interpret generic primitives, constraints and objectives, but must not contain product-named templates or branches.

## Structure, 3D, and FEM

- Structure generation should directly expose members, BOM, cut list, assembly order, printed-part needs, validation notes, FEM input and preview.
- Frame members must distinguish topology centerlines from fabrication solids: retain node spans for joint/FEM connectivity and exact face-to-face cut lengths for stock nesting. Register `dimensions.structure_json`; the Viewer dimension layer shows the finished envelope and joint fastener axes. Overflow or positive-volume primary-solid overlap is a blocking geometry failure.
- Printed parts carry explicit interface dimensions. Non-structural covers and brackets cannot substitute for metal load paths or anti-drop hardware.
- FEM consumes an explicit exported model and remains independent of the structure module's internal state.
- The Viewer separates the product dossier into five full-screen bottom-Dock views, but rendered state never proves acceptance.

## Geometry and printing

- Read `modules/3d-printing/AGENTS.md` and `cad/CAD_RULES.md` before geometry work.
- Edit only `cad/model.py` for the interactive global CAD source. A DSL may separately name a project-local restricted `model.py` for an explicitly unverified linked kit; it cannot import modules, access files, or replace/publish the global source.
- Publishing CAD may create STEP, STL, GLB, and 3MF artifacts but never starts a print.
- Require the module's artifact hash, live printer and AMS checks, one-time nonce, plate-clear confirmation, and human approval before any physical print.
- Never commit printer endpoints, serials, access codes, runtime jobs, camera frames, or generated CAD version directories.
