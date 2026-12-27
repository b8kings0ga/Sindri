# Sindri CAD

`engineering.cad` is Sindri's STEP-first CAD tool. It embeds the pinned
text-to-cad `cadpy` runtime and exposes only explicit manifest commands.

```bash
npm run sindri -- tool run engineering.cad generate -- path/to/cad-input.json --out artifacts/example
npm run sindri -- tool run engineering.cad inspect -- artifacts/example/model.step --facts --planes --positioning
npm run sindri -- tool run engineering.cad snapshot -- artifacts/example/model.step --out /tmp/model.png
npm run cad:publish -- models/model.py --label enclosure-v2
```

Product Python sources define `gen_step()` or `gen_step(params)`. The optional
parameter argument is a frozen mapping compiled from named Sindri interfaces.
The source may import `build123d`, `cadpy`, and small pure-Python support
modules, but it cannot directly access the network, processes, environment, or
arbitrary files.

Generated files never authorize a physical print. Printing consumes the
resulting `cad-manifest.json` through the separate
`manufacturing.3d-printing` module.

Assembly outputs are accompanied by `parts/<part-id>/model.step`, `model.stl`,
`model.3mf` and, when snapshot rendering is available, `snapshot.png`. Every
part record in `cad-manifest.json` binds those files to its semantic occurrence
ID, byte size and SHA-256 so printing and the Viewer never substitute the full
assembly for an individual part.
