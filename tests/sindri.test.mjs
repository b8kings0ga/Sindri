import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { loadModules } from "../scripts/lib/modules.mjs";
import { listViewerProjects, selectViewerProject } from "../scripts/lib/open-viewer.mjs";
import { generateProject, main, planProject, runToolCommand } from "../scripts/sindri.mjs";

const repositoryRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const moduleSchema = await fs.readFile(path.join(repositoryRoot, "schemas", "module.schema.json"), "utf8");

function manifest({ id = "test.module", physical = true } = {}) {
  return {
    $schema: "../../schemas/module.schema.json",
    id,
    name: id,
    version: "0.1.0",
    description: "Test module",
    inputs: ["product.prompt"],
    artifacts: ["report.test"],
    commands: {
      succeed: { argv: [process.execPath, "-e", "process.exit(0)"], cwd: ".", effect: "read" },
      generate: { argv: [process.execPath, "-e", "process.exit(0)"], cwd: ".", effect: "artifacts" },
      "generate-file": { argv: [process.execPath, "-e", "require('node:fs').writeFileSync('artifact.txt','generated\\n')"], cwd: ".", effect: "artifacts" },
      ...(physical ? { launch: { argv: [process.execPath, "-e", "process.exit(0)"], cwd: ".", effect: "physical" } } : {}),
    },
    safety: {
      physicalSideEffect: physical,
      humanApprovalRequired: physical,
      approvalBinding: physical ? ["human_confirmation"] : [],
    },
  };
}

async function fixture(moduleManifests = [manifest()]) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "sindri-test-"));
  await fs.mkdir(path.join(root, "schemas"), { recursive: true });
  await fs.writeFile(path.join(root, "schemas", "module.schema.json"), moduleSchema);
  for (const [index, value] of moduleManifests.entries()) {
    const directory = path.join(root, "modules", `module-${index + 1}`);
    await fs.mkdir(directory, { recursive: true });
    await fs.writeFile(path.join(directory, "sindri.module.json"), `${JSON.stringify(value, null, 2)}\n`);
  }
  return root;
}

async function writeViewerProject(root, id, updatedAt) {
  const directory = path.join(root, "projects", id);
  await fs.mkdir(directory, { recursive: true });
  await fs.writeFile(path.join(directory, "project.json"), `${JSON.stringify({ id, title: id, updatedAt })}\n`);
}

test("repository manifests expose the current tool surface", async () => {
  const modules = await loadModules({ root: repositoryRoot });
  assert.deepEqual(modules.map(({ manifest: value }) => value.id), [
    "engineering.cad", "engineering.component-assets", "engineering.electronics-planning", "engineering.fem", "engineering.firmware", "engineering.space-reconstruction", "engineering.structure-planning", "manufacturing.3d-printing",
  ]);
});

test("module validation rejects duplicate ids, invalid effects and cwd escapes", async (context) => {
  const duplicateRoot = await fixture([manifest({ id: "duplicate.module" }), manifest({ id: "duplicate.module" })]);
  context.after(() => fs.rm(duplicateRoot, { recursive: true, force: true }));
  await assert.rejects(loadModules({ root: duplicateRoot }), /duplicate module id/);

  const invalid = manifest();
  invalid.commands.succeed.effect = "network";
  const invalidRoot = await fixture([invalid]);
  context.after(() => fs.rm(invalidRoot, { recursive: true, force: true }));
  await assert.rejects(loadModules({ root: invalidRoot }), /manifest schema failed/);

  const escape = manifest();
  escape.commands.succeed.cwd = "..";
  const escapeRoot = await fixture([escape]);
  context.after(() => fs.rm(escapeRoot, { recursive: true, force: true }));
  await assert.rejects(loadModules({ root: escapeRoot }), /cwd escapes the module/);
});

test("tool run executes declared safe commands and refuses physical effects", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const result = await runToolCommand({ root, moduleId: "test.module", commandName: "succeed", stdio: "ignore" });
  assert.equal(result.code, 0);
  assert.equal(result.effect, "read");
  await assert.rejects(
    runToolCommand({ root, moduleId: "test.module", commandName: "launch", stdio: "ignore" }),
    /PHYSICAL_COMMAND_REQUIRES_MODULE_STATE_MACHINE/,
  );
  await assert.rejects(runToolCommand({ root, moduleId: "test.module", commandName: "missing" }), /unknown command/);
});

test("open selects an explicit project or the most recently updated Viewer document", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await writeViewerProject(root, "older-project", "2026-07-17T00:00:00.000Z");
  await writeViewerProject(root, "newer-project", "2026-07-18T00:00:00.000Z");
  assert.deepEqual((await listViewerProjects({ root })).map((project) => project.id), ["newer-project", "older-project"]);
  assert.equal((await selectViewerProject({ root })).id, "newer-project");
  assert.equal((await selectViewerProject({ root, requested: "older-project" })).id, "older-project");
  await assert.rejects(selectViewerProject({ root, requested: "../escape" }), /kebab-case/);
  await assert.rejects(selectViewerProject({ root, requested: "missing-project" }), /unknown Viewer project/);
});

test("CLI exposes Viewer, planning, generation, module and tool surfaces", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await writeViewerProject(root, "desk", "2026-07-18T00:00:00.000Z");
  let output = "";
  const io = { stdout: { write: (chunk) => { output += chunk; } }, stderr: { write: () => {} } };
  const calls = [];
  const openViewerImpl = async (options) => {
    calls.push(options);
    return { project: { id: options.requested }, url: `http://localhost:3000/?project=${options.requested}`, started: false };
  };
  assert.equal(await main(["open", "desk", "--no-browser"], { root, io, openViewerImpl }), 0);
  assert.equal(calls[0].requested, "desk");
  assert.equal(calls[0].noBrowser, true);
  await assert.rejects(main(["project", "create", "legacy"], { root, io }), /unknown command/);
  await assert.rejects(main(["task", "execute", "legacy"], { root, io }), /unknown command/);
  await assert.rejects(main(["artifact", "add", "legacy"], { root, io }), /unknown command/);
});

test("asset and preset shortcuts always route through the dedicated component asset tool", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  let output = "";
  const calls = [];
  const io = { stdout: { write: (chunk) => { output += chunk; } }, stderr: { write: () => {} } };
  const runToolImpl = async (options) => { calls.push(options); return { code: 0, command: options.commandName }; };
  assert.equal(await main(["asset", "list"], { root, io, runToolImpl }), 0);
  assert.equal(await main(["asset", "show", "st.stm32g474ret6@1.0.0"], { root, io, runToolImpl }), 0);
  await fs.writeFile(path.join(root, "source.json"), "{}\n");
  await fs.writeFile(path.join(root, "assembly.yaml"), "kind: explicit-asset-assembly\n");
  assert.equal(await main(["asset", "acquire", "source.json"], { root, io, runToolImpl }), 0);
  assert.equal(await main(["asset", "coverage", "assembly.yaml"], { root, io, runToolImpl }), 0);
  assert.equal(await main(["asset", "compare", "a.part@1.0.0", "b.part@1.0.0", "--domain", "mechanical"], { root, io, runToolImpl }), 0);
  assert.equal(await main(["preset", "list"], { root, io, runToolImpl }), 0);
  assert.equal(await main(["preset", "show", "sindri.test@1.0.0"], { root, io, runToolImpl }), 0);
  assert.deepEqual(calls.map((call) => [call.moduleId, call.commandName, call.args]), [
    ["engineering.component-assets", "search", ["{}"]],
    ["engineering.component-assets", "show", ["st.stm32g474ret6@1.0.0"]],
    ["engineering.component-assets", "acquire", [path.join(root, "source.json")]],
    ["engineering.component-assets", "coverage", [path.join(root, "assembly.yaml")]],
    ["engineering.component-assets", "compare", ["a.part@1.0.0", "b.part@1.0.0", "--domain", "mechanical"]],
    ["engineering.component-assets", "preset-search", ["{}"]],
    ["engineering.component-assets", "preset-show", ["sindri.test@1.0.0"]],
  ]);
});

test("generate runs every safe recipe command and atomically refreshes Viewer artifacts", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const projectDir = path.join(root, "projects", "generated-product");
  await fs.mkdir(projectDir, { recursive: true });
  await fs.writeFile(path.join(projectDir, "project.json"), `${JSON.stringify({ id: "generated-product", artifacts: [], updatedAt: "old" })}\n`);
  await fs.writeFile(path.join(projectDir, "generate.json"), `${JSON.stringify({
    schemaVersion: 2,
    commands: [{ id: "write-report", module: "test.module", command: "generate-file" }],
    artifacts: [{ module: "test.module", type: "report.test", path: "modules/module-1/artifact.txt" }],
  })}\n`);
  const events = [];
  const result = await generateProject({ root, slug: "generated-product", onStep: (event) => events.push(event) });
  assert.equal(result.status, "generated");
  assert.equal(result.artifacts.length, 1);
  assert.equal(result.artifacts[0].bytes, 10);
  assert.deepEqual(events.map(({ id, status }) => [id, status]), [["write-report", "running"], ["write-report", "completed"]]);
  assert.equal(events[1].elapsedMs, result.executions[0].elapsedMs);
  assert.ok(result.timings.generationMs >= result.executions[0].elapsedMs);
  const stored = JSON.parse(await fs.readFile(path.join(projectDir, "project.json"), "utf8"));
  assert.equal(stored.generation.status, "generated");
  assert.equal(stored.generation.steps[0].id, "write-report");
  assert.equal(stored.artifacts[0].sha256.length, 64);
});

test("planning validates dependency graphs and refuses physical recipes before spawn", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  const projectDir = path.join(root, "projects", "planned-product");
  await fs.mkdir(projectDir, { recursive: true });
  await fs.writeFile(path.join(projectDir, "project.json"), `${JSON.stringify({ id: "planned-product", artifacts: [] })}\n`);
  const writeRecipe = (commands) => fs.writeFile(path.join(projectDir, "generate.json"), `${JSON.stringify({ schemaVersion: 2, commands, artifacts: [] })}\n`);
  await writeRecipe([
    { id: "first", module: "test.module", command: "generate" },
    { id: "second", module: "test.module", command: "generate", dependsOn: ["first"] },
  ]);
  assert.deepEqual((await planProject({ root, slug: "planned-product" })).steps.map((step) => step.id), ["first", "second"]);
  await writeRecipe([
    { id: "first", module: "test.module", command: "generate", dependsOn: ["second"] },
    { id: "second", module: "test.module", command: "generate", dependsOn: ["first"] },
  ]);
  await assert.rejects(planProject({ root, slug: "planned-product" }), /dependency cycle/);
  await writeRecipe([{ id: "unsafe", module: "test.module", command: "launch" }]);
  await assert.rejects(planProject({ root, slug: "planned-product" }), /cannot include physical command/);
});
