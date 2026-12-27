# Explicit extrusion and panel assembly route

Use this route for rectilinear, non-human-support furniture and equipment structures whose ordinary frame is aluminum T-slot extrusion and birch marine plywood. The active Agent is the design authority. Sindri provides constrained presets, reusable Assets and deterministic manufacturing tools; it does not decide bay count, shelf positions, beam topology or bracket orientation.

## Select policy and evidence first

For a new cabinet, workbench, rack or enclosure, start with the locked policy `sindri.furniture.euro30-birch-cost-first@1.0.0` unless the prompt requires another system. It constrains the default to Euro 3030 slot 8, 18 mm birch marine plywood, cost-first selection, exact revisions, local-first reuse and ESP32-first control when electronics are required.

```bash
npm run sindri -- preset search '{"product_families":"cabinet","objective":"cost"}'
npm run sindri -- preset show sindri.furniture.euro30-birch-cost-first@1.0.0
npm run sindri -- asset validate --domain mechanical
npm run sindri -- asset search '{"category":"corner-bracket","series":"3030","slot_width_mm":8}' --domain mechanical
npm run sindri -- asset compare <asset-ref-a> <asset-ref-b> --domain mechanical
```

Prefer, in order: a project lock, a compatible local source-verified Asset, a compatible local generated-unverified Asset, then acquisition. Pictures are not engineering evidence. When a requirement is unresolved, research manufacturer pages, datasheets and CAD plus an authorized distributor, create an immutable central revision with provenance, validate it, then lock the exact ref. Never browse, acquire or refresh during generation.

When electronics are present, search the local electronics catalog first. Prefer an ESP32 controller only after voltage, interfaces, pin count, temperature, package and envelope constraints pass. A missing compatible ESP32 is `acquisition-required`, not permission to invent a board or MPN.

## Author the exact assembly

Create `projects/<slug>/inputs/assembly.yaml` with `kind: explicit-asset-assembly` and:

- `preset_ref`: an exact immutable preset revision.
- `metadata`, finished `envelope`, `installation` and `manufacturing` assumptions.
- `material_system`: the exact frame-system and panel Asset refs required by the preset.
- `members`: every extrusion with ID, role, exact profile Asset, node start/end and face insets. Omitted members are not inferred.
- `panels`: every rectangular panel with ID, role, exact panel Asset, center, extents and grain rule. Omitted panels are not inferred.
- `joints`: every bracket with the two referenced members, exact position, rail/support/normal axes and signs, accessible side, exact bracket/bolt/T-nut Assets and explicit quantities. The tool does not choose another face.
- `hardware`: exact aggregate quantities. Bracket, bolt and T-nut totals must reconcile exactly with joint instances. Feet, panel brackets, splice plates, compression jacks and wall plates are never estimated.
- `external_components`: motors, actuators, telescoping members, guides and other purchased mechanisms. Keep their envelopes, mass, mounting points, keepouts and locked purchasing refs; never replace them with extrusion.
- `mounting_points`, `keepout_zones`, `loads`, exact `assembly_steps`, and engineering notes.

The default frame-system is `sindri-reference.euro30-frame-system@1.1.0`, which locks `sindri-reference.euro-3030-slot8@1.0.1` and the current compatible MISUMI HBLFSN6, CBM6-12 and HNTT6-6 joint Assets. The default panel is `sindri-reference.birch-marine-plywood-18@1.0.0`. Overrides must be exact, locally present, hash-valid and compatible.

Treat the envelope as finished outside dimensions. Face-to-face rails use end insets; their cut length must not be confused with their node span. Declare the real orientation of every non-square profile. Every panel must remain within the finished envelope and clear primary solids. Declare real metal splice instances when transport limits force a split; structural printed connectors are forbidden.

## Check coverage and build

```bash
npm run sindri -- asset coverage projects/<slug>/inputs/assembly.yaml
npm run sindri -- tool run engineering.structure-planning validate -- ../../projects/<slug>/inputs/assembly.yaml
npm run sindri -- tool run engineering.structure-planning build -- ../../projects/<slug>/inputs/assembly.yaml --out artifacts/<slug>/generated
```

Use this command in `generate.json`:

```json
{
  "id": "structure",
  "module": "engineering.structure-planning",
  "command": "build",
  "args": [
    "../../projects/<slug>/inputs/assembly.yaml",
    "--out", "artifacts/<slug>/generated"
  ]
}
```

Register the canonical structure artifacts plus `lock.mechanical_assets`, `lock.product_preset`, `report.asset_coverage`, procurement, extrusion nesting, panel layout, dimensions and STEP. `build` validates every central file hash before geometry and never falls back to anonymous boxes. There is no public prompt-to-layout or `frame.yaml` generation command.

## Safety and engineering limits

- Refuse human-support structures.
- Require wall anti-tip hardware above the preset height threshold.
- Permit compression jacks only against a declared concrete slab; suspended, gypsum and unknown ceilings require wall anchoring.
- Do not treat a visual mesh as verified section, joint or substrate capacity evidence.
- Preserve unverified profile properties, joint capacities, plywood shear assumptions, wall substrate and supplier data as blockers or engineering notes.
- File generation never purchases, cuts, drills, prints, powers or operates physical equipment.
