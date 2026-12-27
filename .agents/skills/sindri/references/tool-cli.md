# Sindri tool and Viewer CLI

Run commands from the repository root.

## Open the unified Viewer

```bash
npm run sindri -- open
npm run sindri -- open <project-slug>
```

With no slug, `open` selects the most recently updated readable `projects/<slug>/project.json`. It starts the local Viewer services only when needed and opens:

```text
http://localhost:3000/?project=<project-slug>
```

The Viewer defaults to `summary`. Deep-link a full-screen bottom-Dock view with `&view=engineering`, `components`, `printing`, or `assembly`.

Use `--no-browser` for automated checks.

Verify or materialize the pinned full CAD workbench runtime with:

```bash
npm run sindri -- doctor cad-viewer
npm run sindri -- doctor cad-viewer --install
```

## Discover tools

```bash
npm run sindri -- module list --json
npm run sindri -- module show <module-id>
npm run sindri -- module validate
```

## Select and acquire electronics Assets

Search the central local catalog before selecting a part:

```bash
npm run sindri -- asset list
npm run sindri -- asset search '{"category":"motor-driver","interfaces":["step-dir"],"minimum":{"voltage_v":24}}'
npm run sindri -- asset show analog-devices.tmc5160a-reference-driver@1.0.0
npm run sindri -- asset validate
```

Only when search returns `acquisition_required`, prepare a source specification and run:

```bash
npm run sindri -- asset acquire path/to/source-spec.json
npm run sindri -- asset refresh <asset-id@revision> path/to/source-spec.json
```

`acquire` accepts credential-free public HTTPS raster resources or a repository-local migration source, processes them into an immutable package, and atomically rebuilds the catalog. `refresh` creates a new revision. Neither command changes existing product locks. Product generation never performs network access.

## Select presets and research Assets

Presets are inspectable constraints owned by the Agent, not product generators:

```bash
npm run sindri -- preset list
npm run sindri -- preset search '{"frame_series":"3030","objective":"cost"}'
npm run sindri -- preset show sindri.furniture.euro30-birch-cost-first@1.0.0
npm run sindri -- preset validate
```

Use expanded `show` or `compare` when researching mechanical geometry, compatibility, engineering evidence and provenance. Run coverage on the Agent-authored assembly before offline generation:

```bash
npm run sindri -- asset compare <asset-ref-a> <asset-ref-b> --domain mechanical
npm run sindri -- asset coverage projects/<slug>/inputs/assembly.yaml
```

`coverage` reports local exact revisions and unresolved acquisition requirements. An ESP32 preference activates only when the product declares electronics; it does not force electronics into a mechanical-only product.

## Generate the complete product package

```bash
npm run sindri -- build <project-slug>
npm run sindri -- build <project-slug> --open
npm run sindri -- plan <project-slug>
npm run sindri -- generate <project-slug>
```

For new products, `build` parses `projects/<slug>/product.sindri.yaml`, resolves project sources and exact Asset revisions, compiles named shared interfaces into an explicit three-system graph, writes disposable module inputs under `.sindri/`, and runs the generated safe recipe. A source or interface change marks its owner `CHANGED`, every linked system `LINKED_UPDATE`, and regenerates all linked outputs in the same invocation.

The legacy product `generate.json` path remains available. `plan` validates its dependency DAG, commands, effects and artifact types without spawning tools. `generate` runs every command in dependency order, records bytes and SHA-256, and atomically refreshes the Viewer document. Neither path may contain a `physical` command.

Manifest command effects are authoritative:

- `read` may inspect or validate.
- `artifacts` may write local engineering outputs.
- `physical` is rejected by the generic tool entry point.

## Run a safe tool

```bash
npm run sindri -- tool run <module-id> <command> -- [args]
```

Sindri checks the manifest, uses its declared working directory, passes an argv array without a shell, and refuses physical commands before spawn. The Agent remains responsible for supplying valid inputs, reviewing outputs, updating the Viewer document, and deciding what to do next.

There are intentionally no `project`, `task`, or `artifact` mutation commands. Planning and coordination belong to the active Agent or an external system.
