# Component Assets

This module owns the safe acquisition and immutable versioning mechanics for
the repository-level `assets/electronics` and `assets/mechanical` libraries.
Product specifications use exact `asset-id@revision` references and never
import module-private state.

```bash
uv run python asset_tool.py search requirements.json
uv run python asset_tool.py show mean-well.lrs-350-24@1.0.0
uv run python asset_tool.py acquire source-spec.json
uv run python asset_tool.py validate
uv run python asset_tool.py search '{"category":"extrusion-profile","series":"3030"}' --domain mechanical
uv run python asset_tool.py validate --domain mechanical
uv run python asset_tool.py compare misumi.hblfsn6@1.0.0 sindri-reference.euro30-corner-bracket@1.0.0 --domain mechanical
uv run python asset_tool.py preset-search '{}'
uv run python asset_tool.py preset-show sindri.furniture.euro30-birch-cost-first@1.0.0
uv run python asset_tool.py preset-validate
uv run python asset_tool.py coverage ../../projects/<slug>/inputs/assembly.yaml
```

`acquire` accepts a reviewed HTTPS source or a repository-local migration
source, processes it into a local package, records provenance and hashes, and
atomically rebuilds the central catalog. It never performs purchasing or any
physical action.

Presets are immutable, inspectable design constraints rather than layout
templates. `coverage` is the offline gate between Agent-led research/acquisition
and deterministic generation; `compare` returns geometry, engineering,
compatibility and provenance documents for detailed selection work.
