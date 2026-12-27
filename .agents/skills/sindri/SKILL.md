---
name: sindri
description: Operate Sindri engineering tools and its unified local Viewer to generate complete product design packages while enforcing module boundaries, artifact integrity, CAD rules, and physical-device safety. Use when Codex needs to turn a product idea into synchronized structure, electronics, BOM, assembly, 3D-printing and FEM outputs, or open and inspect those outputs in the Viewer.
---

# Sindri

Treat Sindri as a tool and Viewer layer, not a project manager. The active Agent owns planning, questions, task coordination, and decisions.

## Establish repository truth

1. Read applicable `AGENTS.md` files and the root `README.md`.
2. Run `git status --short`; preserve unrelated and user-authored changes.
3. Run `npm run sindri -- module list --json` and use only commands declared by current manifests.
4. Read [references/tool-cli.md](references/tool-cli.md) before invoking a module.
5. Read [references/module-and-viewer.md](references/module-and-viewer.md) before changing CAD, connecting outputs, opening the Viewer, or discussing fabrication.

## Keep responsibilities separate

- Use the Agent's normal working plan for decomposition and progress. Do not create a parallel Sindri task graph or state machine.
- Treat `projects/<slug>/project.json` as a Viewer document supplied by the Agent or another system, not as Sindri workflow authority.
- Preserve the original prompt, requirements, decisions, unknowns, component information, output references, and validation status in that Viewer document when the current task needs a durable product dossier.
- Update linked structure, electronics, printed-part, assembly, and validation information together when a shared interface changes. Mark stale evidence explicitly; do not silently display a previous artifact as current.
- Keep every module independent. Exchange explicit inputs and files; never import another module's private runtime state.
- Treat site capture as immutable product context, not a fourth manufacturing system. Keep human corrections in `confirmations.json`; never rewrite raw `.sindriscan` evidence.

## Use tools honestly

- Invoke finite safe commands with `npm run sindri -- tool run <module> <command> -- [args]`.
- Treat `assets/electronics/catalog.json` as the only reusable electronics Asset index. Extract hard electrical, interface, package, temperature, pin and envelope requirements from the prompt, then run `npm run sindri -- asset search '<requirements-json>'` before choosing a component.
- Treat `assets/mechanical/catalog.json` as the reusable mechanical Asset index. Rectilinear frame projects default to the exact frame-system revision declared in `references/frame-system.md`; search with `--domain mechanical` before overriding a profile or connector.
- Treat `assets/presets/catalog.json` as constrained policy, never as a hidden layout generator. Search and lock an exact preset revision, then author the product's exact members, panels, joints, hardware quantities and assembly steps.
- Run `asset coverage` before generation. Prefer project-locked Assets, then compatible local verified Assets, then compatible local unverified Assets. Research and acquire only unresolved requirements; generation stays offline.
- Reuse only a compatible, available local `assetId@revision`. Resolve the represented physical level first: bare IC, radio module, development board, or complete controller. A board-level diagram node requires the exact board-level Asset even when the prompt colloquially calls it a "chip". An existing picture never overrides a hard engineering constraint.
- If no local Asset matches, read [references/component-acquisition.md](references/component-acquisition.md) and use the dedicated `asset acquire <source-spec.json>` flow. Treat page-level image discovery as candidate discovery only: inspect the selected raster before acquisition, bind a reviewed direct URL or manufacturer-data-derived render, and reject any candidate whose exact subject or image role is uncertain. Finish and validate the immutable central revision before placing its exact reference in a product lock; never let `generate` browse the web or silently update a reference.
- Reuse `asset parse-page <https-product-page> [--match fragment]` to enumerate and probe structured product/gallery imagery before writing source specifications. Do not build one-off page scrapers for ordinary component acquisition.
- A development-board Asset must use an inspected orthographic top/front image as its primary appearance. Preserve an inspected isometric product image as a named secondary view when the manufacturer provides one; an isometric-only board Asset is incomplete for Viewer touchpoint work.
- Keep visual pin coordinates separate from electrical pin identity. A visual suggestion or manual image alignment does not verify a datasheet pin number.
- Map work only to commands found in `module list --json`. Missing electronics, BOM, firmware, sourcing, or integration capabilities remain Agent-visible gaps; do not invent modules or results.
- Record generated file paths, byte sizes, SHA-256 values, source modules, assumptions, and validation status in the Viewer document when those outputs should appear in the unified Viewer.
- Keep validation findings and engineering assumptions inside the generated package; do not turn them into a second project lifecycle.

## Author the product contract

- Prefer `projects/<slug>/product.sindri.yaml` as the Agent-facing contract. Declare product intent, the three system sources, exact shared interfaces, and their participating systems there.
- Write structure detail in an explicit project-owned `assembly.yaml` or supported structure input; write electronics detail and its exact Asset lock in project inputs.
- For linked project print kits, write `projects/<slug>/model.py` with
  `gen_step(params)` and semantic `AssemblyHelper` labels. Reference it with
  `systems.printing.cadSource`. The compiler freezes parameters and the source
  SHA-256, `engineering.cad.generate` exports the CAD package, and
  `manufacturing.3d-printing.package` consumes only its verified manifest.
- Keep shared mechanical/electrical values on named DSL interfaces. Do not copy the same enclosure, mount, cable, hole, or keep-out dimension into three unrelated files.
- For a site-bound product, set `site.source` to `inputs/site/space.sindri.yaml`. A changed Site fingerprint must directly invalidate structure and propagate through the existing three-system links.
- Run `npm run sindri -- build <project-slug>`. The parser materializes module inputs, validates exact central Asset revisions, creates pairwise links for every shared interface, records `CHANGED` / `LINKED_UPDATE`, executes the safe modules, hashes the results, and refreshes the PWA evidence index.

## Generate everything in one step

- When the user asks to make or generate a product, do not stop after writing requirements or showing placeholder envelopes.
- For a DSL product, use `npm run sindri -- build <project-slug>` as the normal single command. Use `--open` when the generated result should immediately open in the PWA.
- For a legacy product with a declared `generate.json`, run `plan` first and then `generate`. Planning validates declared tools, artifact types and safety effects; it is not a project-management state machine.
- Electronics generation must be offline and deterministic: it may copy only versions named by the product Asset lock. Missing parts stay `MISSING_ASSET` or `SPECIFICATION_ONLY`; do not fabricate a manufacturer or MPN.
- The recipe should directly produce the complete available package: structure model, structural BOM, cut list, assembly sequence, FEM input and report, electronics architecture and BOM, interactive pin-level circuit bundle, printable STEP/STL/GLB/3MF, validation results and Viewer metadata.
- Do not add selection, approval, release, or blocker stages around file generation. Missing real-world measurements become assumptions or validation notes in the generated outputs; they do not suppress other outputs.
- Use `GENERATED` and `FAILED` as generation outcomes. Validation results such as FEM pass/fail remain report data, not project states.
- Physical commands remain excluded from recipes. A complete file package never starts a printer, powers electronics, purchases parts or operates machinery.

## Route rectilinear frame products

For furniture, cabinets, equipment racks, workbenches, enclosures, or other non-human-support products built from T-slot extrusion and sheet panels, read [references/frame-system.md](references/frame-system.md). The Agent owns the design and writes a project-owned explicit `assembly.yaml`; run coverage, geometry checks, cutting, procurement, CAD and FEM export through `engineering.structure-planning.build`. No public structure command infers a furniture layout.

## Open the product workspace

Run `npm run sindri -- open [project-slug]`. With no slug, Sindri opens the most recently updated Viewer project. The URL carries the selected project, so one running Viewer can switch projects without restarting.

`open` also starts or reuses the pinned text-to-cad CAD Viewer. The root Viewer
remains the product dossier and quick preview; the printing view hands its
hash-verified STEP/topology/manifest/inspection/snapshot evidence bundle to the upstream CAD workbench for assembly,
topology/reference selection, view controls, screenshots, annotations,
appearance, clipping and exploded-view review. Do not reproduce those controls
in another Sindri-owned full CAD workbench.

Use `npm run sindri -- doctor cad-viewer --install` to verify and materialize
the pinned runtime into the repository-local ignored cache when portability or
runtime provenance is being checked.

The Viewer should expose the complete product dossier through its six full-screen bottom-Dock views: summary, captured site, whole-product engineering with FEM, interactive electronics, printed parts, and assembly/files. `open` defaults to summary and `view=summary|site|engineering|components|printing|assembly` deep-links without changing the product. It must show artifact hashes and explicit errors for missing or changed files.

## Capture a site

- Use `scan pair <project>` for a ten-minute, one-capture LAN token; use `scan import <project> <package.sindriscan>` as the Files/AirDrop fallback.
- Run `scan reconstruct <project> <capture-id>` only after package path, byte-size and SHA-256 validation. Reconstruction remains local and produces Site YAML, GLB, coverage, validation and evidence artifacts.
- Do not release cut lists or procurement from a scanned Site until wall width, maximum depth, ceiling height, baseboard, fixed obstacles and fixing surface are all human-confirmed. Preserve `UNVERIFIED_DO_NOT_ORDER` while allowing concept geometry.

## Keep physical actions separate

- Refuse every `physical` command through generic `tool run`.
- Keep CAD generation separate from physical printing.
- For interactive global CAD, edit `modules/cad/models/model.py` and publish
  through `npm run cad:publish -- <source.py> --label <label>`. For a linked
  product, use only its project-local restricted `gen_step(params)` source and
  keep every generated artifact explicitly unverified.
- Allow physical printing only through the 3D module state machine with matching artifact hash, live printer and AMS preflight, one-time nonce, plate-clear confirmation, and explicit human approval.
- Record unknown materials, loads, interfaces, supplier ratings and test results as engineering notes inside the generated package without creating a release workflow.

## Finish the turn

Report which tools ran, which files changed, which Viewer data is current, and which physical actions were intentionally not started.
