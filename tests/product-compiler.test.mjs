import assert from "node:assert/strict";
import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { compileProduct } from "../scripts/lib/product-compiler.mjs";
import { buildProduct } from "../scripts/sindri.mjs";

async function fixture() {
  const root = await fsp.mkdtemp(path.join(os.tmpdir(), "sindri-product-"));
  const project = path.join(root, "projects", "linked-product");
  await fsp.mkdir(path.join(root, "assets", "electronics"), { recursive: true });
  await fsp.mkdir(path.join(root, "assets", "mechanical"), { recursive: true });
  await fsp.mkdir(path.join(project, "inputs"), { recursive: true });
  await fsp.writeFile(path.join(root, "assets", "electronics", "catalog.json"), '{"components":[]}\n');
  await fsp.writeFile(path.join(root, "assets", "mechanical", "catalog.json"), '{"assets":[]}\n');
  await fsp.writeFile(path.join(project, "inputs", "structure.yaml"), 'schema_version: "1.0"\nmetadata:\n  name: linked\n');
  await fsp.writeFile(path.join(project, "inputs", "electronics.json"), '{"schema_version":"1.0","design_id":"linked-product","note":"first"}\n');
  await fsp.writeFile(path.join(project, "inputs", "printing.json"), '{"schema_version":"2.0","design_id":"linked-product","parts":[{"id":"box","quantity":1,"interface":"test"}]}\n');
  await fsp.writeFile(path.join(project, "model.py"), 'def gen_step(params):\\n    return None\\n');
  await fsp.writeFile(path.join(project, "product.sindri.yaml"), `schemaVersion: 2
revision: 1
product:
  id: linked-product
  title: Linked product
  prompt: Build a linked product
  objective: Verify automatic cross-system updates
systems:
  structure: {command: optimize-assembly, source: inputs/structure.yaml}
  electronics: {source: inputs/electronics.json}
  printing: {source: inputs/printing.json, cadSource: model.py}
interfaces:
  controller-mount:
    systems: [structure, electronics, printing]
    values: {controller_width_mm: 42}
`);
  return { root, project };
}

test("product compiler creates three linked systems and propagates a system change", async (context) => {
  const { root, project } = await fixture();
  context.after(() => fsp.rm(root, { recursive: true, force: true }));
  const first = await compileProduct({ root, slug: "linked-product", clock: () => 1 });
  assert.deepEqual(Object.keys(first.ir.systems), ["structure", "electronics", "printing"]);
  assert.equal(first.ir.links.length, 3);
  assert.deepEqual(first.recipe.commands.find((item) => item.id === "printing-cad").dependsOn, ["structure", "electronics"]);
  assert.deepEqual(first.recipe.commands.find((item) => item.id === "printing").dependsOn, ["printing-cad"]);
  const second = await compileProduct({ root, slug: "linked-product", clock: () => 2 });
  assert.deepEqual(second.ir.changedSystems, []);
  await fsp.writeFile(path.join(project, "inputs", "electronics.json"), '{"schema_version":"1.0","design_id":"linked-product","note":"changed"}\n');
  const changed = await compileProduct({ root, slug: "linked-product", clock: () => 3 });
  assert.deepEqual(changed.ir.changedSystems, ["electronics"]);
  assert.equal(changed.ir.systems.electronics.update, "CHANGED");
  assert.equal(changed.ir.systems.structure.update, "LINKED_UPDATE");
  assert.equal(changed.ir.systems.printing.update, "LINKED_UPDATE");
  assert.deepEqual(new Set(changed.ir.impactedSystems), new Set(["structure", "electronics", "printing"]));
});

test("product compiler refuses conflicting interface variables", async (context) => {
  const { root, project } = await fixture();
  context.after(() => fsp.rm(root, { recursive: true, force: true }));
  await fsp.appendFile(path.join(project, "product.sindri.yaml"), `  duplicate-mount:
    systems: [structure, printing]
    values: {controller_width_mm: 99}
`);
  await assert.rejects(compileProduct({ root, slug: "linked-product" }), /conflicts/);
});

test("site fingerprint updates structure and all linked manufacturing systems", async (context) => {
  const { root, project } = await fixture();
  context.after(() => fsp.rm(root, { recursive: true, force: true }));
  const siteDir = path.join(project, "inputs", "site");
  await fsp.mkdir(siteDir, { recursive: true });
  await fsp.writeFile(path.join(siteDir, "space.sindri.yaml"), 'schema_version: "1.0"\nunits: mm\nstatus: SCANNED_UNVERIFIED\ncapture_id: first\n');
  const first = await compileProduct({ root, slug: "linked-product", clock: () => 1 });
  assert.equal(first.ir.site.captureId, "first");
  assert.equal(first.ir.systems.structure.update, "CHANGED");
  assert.match(await fsp.readFile(path.join(project, ".sindri", "inputs", "structure.yaml"), "utf8"), /site_file: site\.sindri\.yaml/);
  await fsp.writeFile(path.join(siteDir, "space.sindri.yaml"), 'schema_version: "1.0"\nunits: mm\nstatus: MEASURED_CONFIRMED\ncapture_id: second\n');
  const changed = await compileProduct({ root, slug: "linked-product", clock: () => 2 });
  assert.equal(changed.ir.systems.structure.update, "CHANGED");
  assert.equal(changed.ir.systems.electronics.update, "LINKED_UPDATE");
  assert.equal(changed.ir.systems.printing.update, "LINKED_UPDATE");
});

test("schema v3 materializes firmware source and links firmware after electronics", async (context) => {
  const { root, project } = await fixture();
  context.after(() => fsp.rm(root, { recursive: true, force: true }));
  await fsp.writeFile(path.join(root, "assets", "electronics", "catalog.json"), JSON.stringify({ components: [{ ref: "espressif.test-board@1.0.0", status: "VERIFIED" }, { ref: "nordic.test-fixture@1.0.0", status: "VERIFIED" }] }));
  await fsp.mkdir(path.join(project, "inputs", "firmware"), { recursive: true });
  await fsp.writeFile(path.join(project, "inputs", "firmware", "main.ino"), "void setup(){}\nvoid loop(){}\n");
  await fsp.writeFile(path.join(project, "inputs", "firmware.sindri.yaml"), `schema_version: "1.0"
source_dir: firmware
entrypoint: main.ino
board_asset_ref: espressif.test-board@1.0.0
fixture_asset_ref: nordic.test-fixture@1.0.0
toolchain: {kind: arduino-cli, version: 1.3.1, platform: "esp32:esp32@3.3.11", fqbn: "esp32:esp32:esp32s3", network: false}
logical_nets: [{id: FT_DIN0, dut_pin: GPIO4, fixture_signal: FT_DIN0}]
tests: [{id: gpio, op: gpio.loop}]
`);
  const productFile = path.join(project, "product.sindri.yaml");
  let source = await fsp.readFile(productFile, "utf8");
  source = source.replace("schemaVersion: 2", "schemaVersion: 3").replace("  printing: {source: inputs/printing.json, cadSource: model.py}", "  printing: {source: inputs/printing.json, cadSource: model.py}\n  firmware: {source: inputs/firmware.sindri.yaml}").replace("systems: [structure, electronics, printing]", "systems: [structure, electronics, printing, firmware]");
  await fsp.writeFile(productFile, source);
  const compiled = await compileProduct({ root, slug: "linked-product", clock: () => 1 });
  assert.equal(compiled.ir.systems.firmware.module, "engineering.firmware");
  assert.deepEqual(compiled.recipe.commands.find((item) => item.id === "firmware").dependsOn, ["electronics"]);
  assert.match(await fsp.readFile(path.join(project, ".sindri", "inputs", "firmware.yaml"), "utf8"), /source_dir: firmware-src/);
  assert.equal(await fsp.readFile(path.join(project, ".sindri", "inputs", "firmware-src", "main.ino"), "utf8"), "void setup(){}\nvoid loop(){}\n");
  assert.ok(compiled.recipe.artifacts.some((item) => item.type === "manifest.firmware"));
});

test("schema v2 remains compatible but cannot declare firmware", async (context) => {
  const { root, project } = await fixture(); context.after(() => fsp.rm(root, { recursive: true, force: true }));
  const compiled = await compileProduct({ root, slug: "linked-product" }); assert.equal(compiled.document.schemaVersion, 2);
  await fsp.writeFile(path.join(project, "product.sindri.yaml"), (await fsp.readFile(path.join(project, "product.sindri.yaml"), "utf8")).replace("  printing:", "  firmware: {spec: {source_dir: firmware}}\n  printing:"));
  await assert.rejects(compileProduct({ root, slug: "linked-product" }), /require product schemaVersion 3/);
});

test("a failed build leaves the Viewer index intact and retries changes against the last successful build", async (context) => {
  const { root, project } = await fixture();
  context.after(() => fsp.rm(root, { recursive: true, force: true }));
  const modules = ["structure-planning", "electronics-planning", "cad", "3d-printing"];
  for (const file of ["schemas/module.schema.json", ...modules.map((name) => `modules/${name}/sindri.module.json`)]) {
    const destination = path.join(root, file);
    await fsp.mkdir(path.dirname(destination), { recursive: true });
    await fsp.copyFile(new URL(`../${file}`, import.meta.url), destination);
  }
  const viewerFile = path.join(project, "project.json");
  const failed = [];
  await assert.rejects(buildProduct({
    root,
    slug: "linked-product",
    runToolImpl: async () => ({ code: 1 }),
    onStep: (event) => failed.push(event.status),
  }), /engineering.structure-planning.optimize-assembly exited 1/);
  assert.deepEqual(failed, ["running", "failed"]);
  await assert.rejects(fsp.access(viewerFile), { code: "ENOENT" });

  const generateArtifacts = async ({ moduleId }) => {
    const recipe = JSON.parse(await fsp.readFile(path.join(project, ".sindri/generate.json"), "utf8"));
    for (const artifact of recipe.artifacts.filter((item) => item.module === moduleId)) {
      const file = path.join(root, artifact.path);
      await fsp.mkdir(path.dirname(file), { recursive: true });
      await fsp.writeFile(file, "generated");
    }
    return { code: 0 };
  };
  const first = await buildProduct({ root, slug: "linked-product", runToolImpl: generateArtifacts });
  assert.deepEqual(first.productGraph.changedSystems, ["structure", "electronics", "printing"]);
  const previousViewer = await fsp.readFile(viewerFile, "utf8");
  await fsp.writeFile(path.join(project, "inputs", "electronics.json"), '{"note":"changed"}');
  await assert.rejects(buildProduct({ root, slug: "linked-product", runToolImpl: async () => ({ code: 1 }) }), /exited 1/);
  assert.equal(await fsp.readFile(viewerFile, "utf8"), previousViewer);
  const retry = await buildProduct({ root, slug: "linked-product", runToolImpl: generateArtifacts });
  assert.deepEqual(retry.productGraph.changedSystems, ["electronics"]);
});
