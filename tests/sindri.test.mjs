import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { loadModules } from "../scripts/lib/modules.mjs";
import {
  addRunArtifact,
  closeRun,
  createProduct,
  createRun,
  executeRunCommand,
} from "../scripts/lib/pipeline.mjs";
import { main } from "../scripts/sindri.mjs";

const repositoryRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const schema = await fs.readFile(path.join(repositoryRoot, "schemas", "module.schema.json"), "utf8");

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
      fail: { argv: [process.execPath, "-e", "process.exit(7)"], cwd: ".", effect: "artifacts" },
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
  await fs.writeFile(path.join(root, "schemas", "module.schema.json"), schema);
  for (const [index, value] of moduleManifests.entries()) {
    const directory = path.join(root, "modules", `module-${index + 1}`);
    await fs.mkdir(directory, { recursive: true });
    await fs.writeFile(path.join(directory, "sindri.module.json"), `${JSON.stringify(value, null, 2)}\n`);
  }
  return root;
}

async function readRun(root, slug, runId) {
  return JSON.parse(await fs.readFile(path.join(root, "products", slug, "runs", `${runId}.json`), "utf8"));
}

function deterministicRunOptions(root, slug) {
  return { root, slug, clock: () => Date.UTC(2026, 6, 16, 12), randomBytes: () => Buffer.from("01020304", "hex") };
}

test("the repository exposes valid 3D printing and FEM manifests", async () => {
  const modules = await loadModules({ root: repositoryRoot });
  assert.deepEqual(modules.map(({ manifest: value }) => value.id), ["manufacturing.3d-printing", "engineering.fem"].sort());
});

test("module validation rejects duplicate ids", async (context) => {
  const root = await fixture([manifest({ id: "duplicate.module" }), manifest({ id: "duplicate.module" })]);
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await assert.rejects(loadModules({ root }), /duplicate module id/);
});

test("module validation rejects invalid effects", async (context) => {
  const value = manifest();
  value.commands.succeed.effect = "network";
  const root = await fixture([value]);
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await assert.rejects(loadModules({ root }), /manifest schema failed/);
});

test("module validation rejects command cwd escapes", async (context) => {
  const value = manifest();
  value.commands.succeed.cwd = "..";
  const root = await fixture([value]);
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await assert.rejects(loadModules({ root }), /cwd escapes the module/);
});

test("module validation rejects physical commands without safety gates", async (context) => {
  const value = manifest();
  value.safety.physicalSideEffect = false;
  value.safety.humanApprovalRequired = false;
  const root = await fixture([value]);
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await assert.rejects(loadModules({ root }), /physical commands require/);
});

test("module validation rejects physical modules without a physical command", async (context) => {
  const value = manifest();
  delete value.commands.launch;
  const root = await fixture([value]);
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await assert.rejects(loadModules({ root }), /requires at least one physical command/);
});

test("product and run creation reject unsafe or duplicate slugs", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await assert.rejects(createProduct({ root, slug: "../escape", prompt: "bad" }), /kebab-case/);
  const product = await createProduct({ root, slug: "desk-bracket", prompt: "Make a desk bracket" });
  assert.equal(product.constraints.constructor, Object);
  await assert.rejects(createProduct({ root, slug: "desk-bracket", prompt: "duplicate" }), /already exists/);
  const run = await createRun(deterministicRunOptions(root, "desk-bracket"));
  assert.equal(run.id, "20260716T120000000Z-01020304");
  assert.equal(run.status, "active");
});

test("safe commands record successful and failed steps", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await createProduct({ root, slug: "command-test", prompt: "Exercise commands" });
  const run = await createRun(deterministicRunOptions(root, "command-test"));
  const succeeded = await executeRunCommand({ root, slug: "command-test", runId: run.id, moduleId: "test.module", commandName: "succeed", stdio: "ignore" });
  const failed = await executeRunCommand({ root, slug: "command-test", runId: run.id, moduleId: "test.module", commandName: "fail", stdio: "ignore" });
  assert.equal(succeeded.exitCode, 0);
  assert.equal(failed.exitCode, 7);
  const stored = await readRun(root, "command-test", run.id);
  assert.deepEqual(stored.steps.map((step) => [step.status, step.exitCode]), [["succeeded", 0], ["failed", 7]]);
});

test("physical commands are rejected before spawning", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await createProduct({ root, slug: "physical-test", prompt: "Never launch hardware" });
  const run = await createRun(deterministicRunOptions(root, "physical-test"));
  let spawned = false;
  const spawnImpl = () => { spawned = true; throw new Error("must not spawn"); };
  await assert.rejects(
    executeRunCommand({ root, slug: "physical-test", runId: run.id, moduleId: "test.module", commandName: "launch", spawnImpl }),
    /PHYSICAL_COMMAND_REQUIRES_MODULE_STATE_MACHINE/,
  );
  assert.equal(spawned, false);
  assert.equal((await readRun(root, "physical-test", run.id)).steps.length, 0);
});

test("artifacts are repository-local, declared and content-addressed", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await createProduct({ root, slug: "artifact-test", prompt: "Record output" });
  const run = await createRun(deterministicRunOptions(root, "artifact-test"));
  const artifactFile = path.join(root, "modules", "module-1", "artifact.txt");
  await fs.writeFile(artifactFile, "sindri\n");
  const artifact = await addRunArtifact({
    root,
    slug: "artifact-test",
    runId: run.id,
    moduleId: "test.module",
    type: "report.test",
    artifactPath: "modules/module-1/artifact.txt",
  });
  assert.equal(artifact.bytes, 7);
  assert.equal(artifact.sha256, crypto.createHash("sha256").update("sindri\n").digest("hex"));
  await assert.rejects(addRunArtifact({ root, slug: "artifact-test", runId: run.id, moduleId: "test.module", type: "unknown", artifactPath: "modules/module-1/artifact.txt" }), /does not declare/);
  await assert.rejects(addRunArtifact({ root, slug: "artifact-test", runId: run.id, moduleId: "test.module", type: "report.test", artifactPath: path.join(os.tmpdir(), "outside") }), /repository-relative/);
  const outsideName = `${path.basename(root)}-outside.txt`;
  await fs.writeFile(path.join(path.dirname(root), outsideName), "outside\n");
  context.after(() => fs.rm(path.join(path.dirname(root), outsideName), { force: true }));
  await assert.rejects(addRunArtifact({ root, slug: "artifact-test", runId: run.id, moduleId: "test.module", type: "report.test", artifactPath: `../${outsideName}` }), /inside the repository/);
});

test("closing a run is terminal", async (context) => {
  const root = await fixture();
  context.after(() => fs.rm(root, { recursive: true, force: true }));
  await createProduct({ root, slug: "close-test", prompt: "Close the run" });
  const run = await createRun(deterministicRunOptions(root, "close-test"));
  const closed = await closeRun({ root, slug: "close-test", runId: run.id, status: "completed" });
  assert.equal(closed.status, "completed");
  assert.ok(closed.closedAt);
  await assert.rejects(closeRun({ root, slug: "close-test", runId: run.id, status: "failed" }), /not active/);
});

test("CLI lists modules in machine-readable form", async () => {
  let output = "";
  const io = { stdout: { write: (chunk) => { output += chunk; } }, stderr: { write: () => {} } };
  assert.equal(await main(["module", "list", "--json"], { root: repositoryRoot, io }), 0);
  const modules = JSON.parse(output);
  assert.deepEqual(modules.map((module) => module.id), ["manufacturing.3d-printing", "engineering.fem"].sort());
});
