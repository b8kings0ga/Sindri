import crypto from "node:crypto";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { spawn as nodeSpawn } from "node:child_process";
import { commandWorkingDirectory, findModule, loadModules } from "./modules.mjs";

const slugPattern = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const terminalStatuses = new Set(["completed", "blocked", "failed"]);

function assertSlug(value) {
  if (!slugPattern.test(value || "")) throw new Error("product slug must use lowercase kebab-case");
}

function isWithin(parent, child) {
  const relative = path.relative(parent, child);
  return relative === "" || (!relative.startsWith(`..${path.sep}`) && relative !== ".." && !path.isAbsolute(relative));
}

async function atomicWriteJson(file, value) {
  await fsp.mkdir(path.dirname(file), { recursive: true });
  const temporary = `${file}.tmp-${process.pid}-${crypto.randomUUID()}`;
  try {
    await fsp.writeFile(temporary, `${JSON.stringify(value, null, 2)}\n`, { flag: "wx" });
    await fsp.rename(temporary, file);
  } finally {
    await fsp.rm(temporary, { force: true }).catch(() => {});
  }
}

async function readJson(file, label) {
  try {
    return JSON.parse(await fsp.readFile(file, "utf8"));
  } catch (error) {
    throw new Error(`${label} is missing or invalid: ${error.message}`);
  }
}

function productPaths(root, slug) {
  assertSlug(slug);
  const directory = path.join(root, "products", slug);
  return { directory, product: path.join(directory, "product.json"), runs: path.join(directory, "runs") };
}

function runPath(root, slug, runId) {
  if (!/^[0-9TZ-]+-[a-f0-9]{8}$/.test(runId || "")) throw new Error("invalid run id");
  return path.join(productPaths(root, slug).runs, `${runId}.json`);
}

function isoNow(clock) {
  return new Date(clock()).toISOString();
}

function createRunId(clock, randomBytes) {
  const timestamp = isoNow(clock).replace(/[-:.]/g, "");
  return `${timestamp}-${randomBytes(4).toString("hex")}`;
}

async function loadActiveRun(root, slug, runId) {
  const file = runPath(root, slug, runId);
  const run = await readJson(file, `run ${runId}`);
  if (run.product !== slug || run.id !== runId) throw new Error(`run ${runId} identity does not match its path`);
  if (run.status !== "active") throw new Error(`run ${runId} is ${run.status}, not active`);
  return { file, run };
}

export async function createProduct({ root, slug, prompt, clock = Date.now }) {
  assertSlug(slug);
  if (!String(prompt || "").trim()) throw new Error("product prompt is required");
  const paths = productPaths(root, slug);
  await fsp.mkdir(path.join(root, "products"), { recursive: true });
  try {
    await fsp.mkdir(paths.directory, { recursive: false });
  } catch (error) {
    if (error.code === "EEXIST") throw new Error(`product already exists: ${slug}`);
    throw error;
  }
  await fsp.mkdir(paths.runs);
  const product = { schemaVersion: 1, slug, prompt: String(prompt).trim(), constraints: {}, createdAt: isoNow(clock) };
  await atomicWriteJson(paths.product, product);
  return product;
}

export async function createRun({ root, slug, clock = Date.now, randomBytes = crypto.randomBytes }) {
  const paths = productPaths(root, slug);
  await readJson(paths.product, `product ${slug}`);
  const id = createRunId(clock, randomBytes);
  const run = {
    schemaVersion: 1,
    id,
    product: slug,
    status: "active",
    createdAt: isoNow(clock),
    closedAt: null,
    steps: [],
    artifacts: [],
  };
  await atomicWriteJson(runPath(root, slug, id), run);
  return run;
}

function spawnCommand(argv, options, spawnImpl = nodeSpawn) {
  return new Promise((resolve, reject) => {
    const child = spawnImpl(argv[0], argv.slice(1), { ...options, shell: false });
    child.once("error", reject);
    child.once("exit", (code, signal) => resolve({ code, signal }));
  });
}

export async function executeRunCommand({
  root,
  slug,
  runId,
  moduleId,
  commandName,
  args = [],
  clock = Date.now,
  spawnImpl = nodeSpawn,
  stdio = "inherit",
}) {
  const module = await findModule(moduleId, { root });
  const command = module.manifest.commands[commandName];
  if (!command) throw new Error(`unknown command ${commandName} for module ${moduleId}`);
  if (command.effect === "physical") {
    throw new Error(`PHYSICAL_COMMAND_REQUIRES_MODULE_STATE_MACHINE: ${moduleId}.${commandName}`);
  }
  const { file, run } = await loadActiveRun(root, slug, runId);
  const step = {
    id: `step-${String(run.steps.length + 1).padStart(4, "0")}`,
    module: moduleId,
    command: commandName,
    argv: [...command.argv, ...args],
    effect: command.effect,
    status: "running",
    startedAt: isoNow(clock),
    finishedAt: null,
    exitCode: null,
  };
  run.steps.push(step);
  await atomicWriteJson(file, run);

  try {
    const result = await spawnCommand(step.argv, { cwd: commandWorkingDirectory(module, command), stdio }, spawnImpl);
    step.status = result.code === 0 ? "succeeded" : "failed";
    step.exitCode = result.code;
    if (result.signal) step.signal = result.signal;
    step.finishedAt = isoNow(clock);
    await atomicWriteJson(file, run);
    return { step, exitCode: result.code ?? 1 };
  } catch (error) {
    step.status = "failed";
    step.error = error.message;
    step.finishedAt = isoNow(clock);
    await atomicWriteJson(file, run);
    return { step, exitCode: 1 };
  }
}

async function hashFile(file) {
  const hash = crypto.createHash("sha256");
  for await (const chunk of fs.createReadStream(file)) hash.update(chunk);
  return hash.digest("hex");
}

export async function addRunArtifact({ root, slug, runId, moduleId, type, artifactPath, clock = Date.now }) {
  if (!type) throw new Error("artifact type is required");
  if (!artifactPath || path.isAbsolute(artifactPath)) throw new Error("artifact path must be repository-relative");
  const module = await findModule(moduleId, { root });
  if (!module.manifest.artifacts.includes(type)) throw new Error(`module ${moduleId} does not declare artifact ${type}`);
  const canonicalRoot = await fsp.realpath(root);
  const resolved = await fsp.realpath(path.resolve(canonicalRoot, artifactPath)).catch(() => null);
  if (!resolved || !isWithin(canonicalRoot, resolved)) throw new Error("artifact must be an existing file inside the repository");
  const stat = await fsp.stat(resolved);
  if (!stat.isFile()) throw new Error("artifact must be a regular file");
  const { file, run } = await loadActiveRun(root, slug, runId);
  const artifact = {
    id: `artifact-${String(run.artifacts.length + 1).padStart(4, "0")}`,
    type,
    path: path.relative(canonicalRoot, resolved).split(path.sep).join("/"),
    module: moduleId,
    bytes: stat.size,
    sha256: await hashFile(resolved),
    recordedAt: isoNow(clock),
  };
  run.artifacts.push(artifact);
  await atomicWriteJson(file, run);
  return artifact;
}

export async function closeRun({ root, slug, runId, status, clock = Date.now }) {
  if (!terminalStatuses.has(status)) throw new Error("run status must be completed, blocked or failed");
  const { file, run } = await loadActiveRun(root, slug, runId);
  run.status = status;
  run.closedAt = isoNow(clock);
  await atomicWriteJson(file, run);
  return run;
}

export async function listModuleSummaries({ root }) {
  return (await loadModules({ root })).map(({ manifest }) => ({
    id: manifest.id,
    name: manifest.name,
    version: manifest.version,
    description: manifest.description,
  }));
}
